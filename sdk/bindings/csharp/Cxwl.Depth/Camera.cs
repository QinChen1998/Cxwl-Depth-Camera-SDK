using System.Runtime.ExceptionServices;
using System.Runtime.InteropServices;
using System.Text.Json;
using static Cxwl.Depth.Native;

namespace Cxwl.Depth;

/// <summary>Open, read and dispose on the same thread. Events own their arrays.</summary>
public sealed unsafe class Camera : IDisposable
{
    // The SDK can continue dispatching callbacks during Close. Keep delegates alive until OK.
    private static Camera? active;
    private readonly Thread owner = Thread.CurrentThread;
    private readonly FrameCallback frame;
    private readonly EventCallback notify;
    private readonly ImuCallback motion;
    private readonly Queue<CameraEvent> pending = new();
    private readonly int limit;
    private readonly bool copyColor;
    private readonly bool useImu;
    private int currentMode;
    private ExceptionDispatchInfo? failure;
    private nint manager, session;
    private bool closing;
    public DeviceCapabilities Device { get; }
    public long DroppedEvents { get; private set; }

    private readonly bool sync;
    private readonly uint syncProfile;
    private readonly uint outputHz;

    public Camera(string runtime, string identifier, int mode = 1, bool imu = false, bool bySerial = false,
                  string? registry = null, bool color = true, int queueSize = 16)
        : this(runtime, identifier, false, 1000, mode, imu, bySerial, registry, color, queueSize) { }

    public Camera(string runtime, string identifier, bool synchronized, int imuMaxHz = 1000,
                  int mode = 1, bool imu = false, bool bySerial = false, string? registry = null,
                  bool color = true, int queueSize = 16, int? rgbHz = null)
    {
        if (rgbHz.HasValue && (!synchronized || rgbHz is not (15 or 30)))
            throw new ArgumentOutOfRangeException(nameof(rgbHz));
        syncProfile = rgbHz == 30 ? 3u : 2u;
        if (imuMaxHz is < 0 or > 1000 || (!synchronized && imuMaxHz != 1000))
            throw new ArgumentOutOfRangeException(nameof(imuMaxHz));
        sync = synchronized;
        outputHz = (uint)imuMaxHz;
        imu |= sync;
        ValidateString(identifier);
        if (mode is < 1 or > 6) throw new ArgumentOutOfRangeException(nameof(mode));
        if (queueSize <= 0) throw new ArgumentOutOfRangeException(nameof(queueSize));
        frame = OnFrame;
        notify = OnEvent;
        motion = OnImu;
        limit = queueSize;
        copyColor = color;
        useImu = imu;
        if (Interlocked.CompareExchange(ref active, this, null) != null)
            throw new InvalidOperationException("A camera is already open");
        try
        {
            manager = OpenManager(runtime, registry);
            string? token = bySerial ? Snapshot(manager, true).GetProperty("scan_id").GetString() : null;
            if (bySerial && string.IsNullOrEmpty(token)) throw new InvalidDataException("Missing scan ID");
            Check(CxwlDepth_OpenSelectedDevice(manager, identifier, token, out session), "OpenSelectedDevice");
            var caps = new Capabilities { Size = (uint)sizeof(Capabilities) };
            Check(CxwlDepth_GetDeviceCapabilities(session, ref caps), "GetDeviceCapabilities");
            Device = new(caps.Platform, caps.RgbCount, caps.TofCount, caps.ImuCount,
                         caps.DepthModes, caps.ImuModes, caps.TofMountDegrees, caps.MountSource);
            ValidateMode(mode);
            Check(CxwlDepth_SubscribeEx(session, frame, notify, 0), "SubscribeEx");
            if (imu) Check(CxwlDepth_SubscribeImu(session, motion, 0), "SubscribeImu");
            Start(mode);
        }
        catch
        {
            Dispose();
            throw;
        }
    }

    private void ValidateMode(int mode)
    {
        if (!Device.Supports(mode, useImu)) throw new SdkException("Requested streams", Unavailable);
    }

    private void Start(int mode)
    {
        var settings = new Streams { Size = (uint)sizeof(Streams) - (sync ? 0u : sizeof(uint)), Mode = (uint)mode,
                                    MotionProfile = sync ? syncProfile : useImu ? 1u : 0u,
                                    QueueBatches = useImu ? 256u : 0u, ImuMaxHz = outputHz };
        Check(CxwlDepth_ConfigureStreams(session, in settings), "ConfigureStreams");
        Check(CxwlDepth_Start(session), "Start");
        currentMode = mode;
    }

    private Status CheckedStatus()
    {
        var status = new Status { Size = (uint)sizeof(Status) };
        Check(CxwlDepth_GetSessionStatus(session, ref status), "GetSessionStatus");
        if (status.State == 5 || status.BoardFilesRequired != 0)
            throw new InvalidOperationException($"Capture failed, category {status.ErrorCategory}, stage {status.ConnectionStage}");
        return status;
    }

    /// <summary>Wait for stop acknowledgement before applying a different supported mode.</summary>
    public void SetMode(int mode, int timeoutMs = 30000)
    {
        RequireOwner();
        ObjectDisposedException.ThrowIf(closing, this);
        if (mode is < 1 or > 6) throw new ArgumentOutOfRangeException(nameof(mode));
        if (timeoutMs < 0) throw new ArgumentOutOfRangeException(nameof(timeoutMs));
        failure?.Throw();
        ValidateMode(mode);
        if (mode == currentMode) return;
        if (currentMode == 0) throw new InvalidOperationException("Close the stopped camera before retrying");
        long deadline = Environment.TickCount64 + timeoutMs;
        Check(CxwlDepth_Stop(session), "Stop");
        currentMode = 0;
        pending.Clear();
        while (true)
        {
            var status = CheckedStatus();
            if (status.State == 0 && status.Busy == 0) break;
            long remaining = deadline - Environment.TickCount64;
            if (remaining <= 0) throw new TimeoutException("Waiting for stop acknowledgement. Close the camera");
            Check(CxwlDepth_WaitForEvent(session, (uint)Math.Min(50, remaining), out _), "WaitForEvent");
        }
        Start(mode);
    }

    private static void ValidateString(string value)
    {
        if (string.IsNullOrWhiteSpace(value) || value.Contains('\0'))
            throw new ArgumentException("Expected a nonempty string without NUL");
    }

    private static nint OpenManager(string runtime, string? registry)
    {
        ValidateString(runtime);
        if (registry != null) ValidateString(registry);
        runtime = Path.GetFullPath(runtime);
        Load(runtime);
        if (registry == null)
        {
            Check(CxwlDepth_OpenDeviceManager(null, 0, 0, out var handle), "OpenDeviceManager");
            return handle;
        }
        var options = new Options { Size = (uint)sizeof(Options), Abi = 3 };
        try
        {
            options.Runtime = Marshal.StringToCoTaskMemUTF8(runtime);
            options.Registry = Marshal.StringToCoTaskMemUTF8(Path.GetFullPath(registry));
            Check(CxwlDepth_OpenDeviceManager(&options, 0, 0, out var handle), "OpenDeviceManager");
            return handle;
        }
        finally
        {
            Marshal.FreeCoTaskMem(options.Registry);
            Marshal.FreeCoTaskMem(options.Runtime);
        }
    }

    public static JsonElement ListDevices(string runtime, string? registry = null, bool attached = false)
    {
        var handle = OpenManager(runtime, registry);
        try { return Snapshot(handle, attached); }
        finally { Check(CxwlDepth_CloseDeviceManager(handle), "CloseDeviceManager"); }
    }

    private static JsonElement Snapshot(nint handle, bool attached)
    {
        int result = attached ? CxwlDepth_ListAttachedDevicesAlloc(handle, out var json, out var bytes)
                              : CxwlDepth_ListSavedDevicesAlloc(handle, out json, out bytes);
        Check(result, "ListDevices");
        try
        {
            if (json == 0 || bytes < 2) throw new InvalidDataException("Empty device snapshot");
            return JsonSerializer.Deserialize<JsonElement>(new ReadOnlySpan<byte>((void*)json, checked((int)bytes - 1)));
        }
        finally { Check(CxwlDepth_FreeJson(json), "FreeJson"); }
    }

    private static void Check(int code, string operation)
    {
        if (code != 0) throw new SdkException(operation, code);
    }

    private static string Utf8(nint value) => Marshal.PtrToStringUTF8(value) ?? "";

    private static T[] Copy<T>(Image image, FrameInfo info, uint format, int channels) where T : unmanaged
    {
        int row = checked(info.Width * channels);
        int bytes = checked(row * sizeof(T));
        if (image.Data == null || image.Format != format || image.Width != info.Width ||
            image.Height != info.Height || row <= 0 || info.Height <= 0 || image.Stride < bytes ||
            (ulong)image.Stride * (image.Height - 1) + (uint)bytes > image.ByteCount)
            throw new InvalidDataException("Inconsistent image shape, format or stride");
        var result = new T[checked(row * info.Height)];
        for (int i = 0; i < info.Height; ++i)
            new ReadOnlySpan<T>(image.Data + i * (long)image.Stride, row).CopyTo(result.AsSpan(i * row, row));
        return result;
    }

    private void OnFrame(nint user, FrameEx* packet)
    {
        if (closing || currentMode == 0 || failure != null) return;
        try
        {
            if (packet == null || packet->Size < sizeof(FrameEx) || packet->Frame.Size < sizeof(Frame))
                throw new InvalidDataException("Truncated frame");
            Frame* f = &packet->Frame;
            if (f->Stream == 1 && !copyColor) return;
            var info = new FrameInfo(f->SessionEpoch, Utf8(f->Generation), Utf8(f->DeviceId),
                                     f->Sequence, f->TimestampNs, f->ClockDomain, f->Mode,
                                     checked((int)f->Image.Width), checked((int)f->Image.Height), Utf8(f->Metadata));
            if (f->Stream == 1)
            {
                Push(new ColorFrame(info, Copy<byte>(f->Image, info, 1, 3)));
                return;
            }
            if (f->Stream != 2 || f->Coordinate != 1) throw new InvalidDataException("Expected radial depth");
            var cloud = new Frame { Size = (uint)sizeof(Frame) };
            int result = CxwlDepth_GetFramePointCloud(f, ref cloud);
            float[]? xyz = null;
            if (result != Unavailable)
            {
                Check(result, "GetFramePointCloud");
                if (cloud.Stream != 3 || cloud.Coordinate != 2 || cloud.Sequence != f->Sequence ||
                    cloud.TimestampNs != f->TimestampNs || cloud.SessionEpoch != f->SessionEpoch ||
                    Utf8(cloud.Generation) != info.CaptureGeneration || cloud.Mode != f->Mode ||
                    cloud.ClockDomain != f->ClockDomain)
                    throw new InvalidDataException("Point cloud does not match depth");
                xyz = Copy<float>(cloud.Image, info, 4, 3);
            }
            Push(new DepthFrame(info, Copy<float>(f->Image, info, 2, 1), xyz,
                packet->Snr.Data == null ? null : Copy<byte>(packet->Snr, info, 3, 1),
                packet->ValidMask.Data == null ? null : Copy<byte>(packet->ValidMask, info, 3, 1)));
        }
        catch (Exception e) { failure = ExceptionDispatchInfo.Capture(e); }
    }

    private void OnImu(nint user, Batch* batch)
    {
        if (closing || currentMode == 0 || failure != null) return;
        try
        {
            if (batch == null || batch->Size < sizeof(Batch) || batch->Count == 0 || batch->Samples == null)
                throw new InvalidDataException("Invalid IMU batch");
            Push(new ImuBatch(batch->SessionEpoch, Utf8(batch->Generation), batch->ImuEpoch,
                batch->Discontinuity, batch->FirstSequence, batch->KnownMissingBefore, batch->FifoDoneNs,
                new ReadOnlySpan<ImuSample>(batch->Samples, checked((int)batch->Count)).ToArray()));
        }
        catch (Exception e) { failure = ExceptionDispatchInfo.Capture(e); }
    }

    private void OnEvent(nint user, uint code)
    {
        if (code is 2 or 3) pending.Clear();
    }

    private void Push(CameraEvent item)
    {
        if (pending.TryPeek(out var first) && (first.SessionEpoch != item.SessionEpoch ||
            first.CaptureGeneration != item.CaptureGeneration)) pending.Clear();
        if (pending.Count == limit)
        {
            pending.Dequeue();
            ++DroppedEvents;
        }
        pending.Enqueue(item);
    }

    private void RequireOwner()
    {
        if (Thread.CurrentThread != owner)
            throw new InvalidOperationException("Use the thread that opened the camera");
    }

    public CameraEvent? Read(int timeoutMs = 10000)
    {
        RequireOwner();
        ObjectDisposedException.ThrowIf(closing, this);
        if (currentMode == 0) throw new InvalidOperationException("Camera is stopped");
        if (timeoutMs < 0) throw new ArgumentOutOfRangeException(nameof(timeoutMs));
        long deadline = Environment.TickCount64 + timeoutMs;
        while (true)
        {
            failure?.Throw();
            if (pending.TryDequeue(out var item)) return item;
            uint wait = (uint)Math.Clamp(deadline - Environment.TickCount64, 0, 100);
            Check(CxwlDepth_WaitForEvent(session, wait, out _), "WaitForEvent");
            if (failure == null && pending.Count == 0)
            {
                CheckedStatus();
                if (Environment.TickCount64 >= deadline) return null;
            }
        }
    }

    public void Dispose()
    {
        RequireOwner();
        closing = true;
        pending.Clear();
        while (session != 0)
        {
            int result = CxwlDepth_Close(session);
            if (result == Busy)
            {
                Check(CxwlDepth_WaitForEvent(session, 50, out _), "WaitForEvent");
                continue;
            }
            Check(result, "Close");
            session = 0;
        }
        if (manager != 0)
        {
            Check(CxwlDepth_CloseDeviceManager(manager), "CloseDeviceManager");
            manager = 0;
        }
        Interlocked.CompareExchange(ref active, null, this);
    }
}
