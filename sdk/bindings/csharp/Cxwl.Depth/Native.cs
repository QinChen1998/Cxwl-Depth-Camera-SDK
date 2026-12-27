using System.Runtime.InteropServices;

namespace Cxwl.Depth;

internal static unsafe class Native
{
    private const string Sdk = "CxwlDepthSdk";
    private const CallingConvention Cdecl = CallingConvention.Cdecl;
    internal const int Busy = 2;
    internal const int Unavailable = 6;
    private static readonly object Gate = new();
    private static string? loadedPath;

    internal static void Load(string runtime)
    {
        if (!Environment.Is64BitProcess || !BitConverter.IsLittleEndian ||
            sizeof(Options) != 24 || sizeof(Image) != 32 || sizeof(Frame) != 104 ||
            sizeof(FrameEx) != 176 || sizeof(Streams) != 24 || sizeof(Capabilities) != 36 ||
            Marshal.OffsetOf<Streams>(nameof(Streams.ImuMaxHz)).ToInt32() != 20 ||
            sizeof(Status) != 320 || sizeof(Batch) != 64 || sizeof(ImuSample) != 80 ||
            Marshal.OffsetOf<ImuSample>(nameof(ImuSample.AngularVelocity)).ToInt32() != 52)
            throw new PlatformNotSupportedException("Expected a 64-bit SDK ABI v3 layout");
        string path = Path.GetFullPath(Path.Combine(runtime,
            OperatingSystem.IsWindows() ? "CxwlDepthSdk.dll" : "libCxwlDepthSdk.so"));
        lock (Gate)
        {
            if (loadedPath == null)
            {
                var assembly = typeof(Native).Assembly;
                const DllImportSearchPath search = DllImportSearchPath.UseDllDirectoryForDependencies |
                                                   DllImportSearchPath.System32;
                if (OperatingSystem.IsWindows())
                {
                    foreach (var codec in new[] { "avutil-59.dll", "swresample-5.dll", "avcodec-61.dll",
                                                  "avformat-61.dll", "swscale-8.dll" })
                        NativeLibrary.Load(Path.GetFullPath(Path.Combine(runtime, codec)), assembly, search);
                }
                nint module = NativeLibrary.Load(path, assembly, search);
                NativeLibrary.SetDllImportResolver(assembly, (name, _, _) => name == Sdk ? module : 0);
                loadedPath = path;
            }
            var comparison = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
            if (!string.Equals(loadedPath, path, comparison))
                throw new InvalidOperationException("Use one SDK runtime per process");
            if (CxwlDepth_AbiVersion() != 3)
                throw new PlatformNotSupportedException("Expected SDK ABI v3");
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Options
    {
        public uint Size, Abi;
        public nint Runtime, Registry;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Capabilities
    {
        public uint Size, Platform, RgbCount, TofCount, ImuCount, DepthModes, ImuModes;
        public int TofMountDegrees;
        public uint MountSource;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Streams
    {
        public uint Size, Mode, TofIndex, MotionProfile, QueueBatches, ImuMaxHz;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Status
    {
        public uint Size, State, ErrorCategory, Mode, ConnectionStage, Busy;
        public uint VideoAvailable, DepthAvailable, RetainingDisplay, SwitchActive, SwitchEstimatedMs, BoardFilesRequired;
        public ulong SessionEpoch;
        public double VideoFps;
        public fixed byte DeviceId[128];
        public fixed byte BoardFilesDeviceId[128];
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Image
    {
        public byte* Data;
        public ulong ByteCount;
        public uint Width, Height, Stride, Format;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Frame
    {
        public uint Size, Stream, Mode, Coordinate;
        public ulong SessionEpoch, Sequence, TimestampNs;
        public uint ClockDomain;
        public nint DeviceId, Generation;
        public Image Image;
        public nint Metadata;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct FrameEx
    {
        public uint Size;
        public Frame Frame;
        public Image Snr, ValidMask;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct Batch
    {
        public uint Size, Count;
        public ulong SessionEpoch;
        public nint Generation;
        public uint ImuEpoch, Discontinuity;
        public ulong FirstSequence, KnownMissingBefore, FifoDoneNs;
        public ImuSample* Samples;
    }

    [UnmanagedFunctionPointer(Cdecl)]
    internal delegate void FrameCallback(nint user, FrameEx* packet);
    [UnmanagedFunctionPointer(Cdecl)]
    internal delegate void EventCallback(nint user, uint code);
    [UnmanagedFunctionPointer(Cdecl)]
    internal delegate void ImuCallback(nint user, Batch* batch);

    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern uint CxwlDepth_AbiVersion();
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_OpenDeviceManager(Options* options, nint callback, nint user, out nint manager);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_CloseDeviceManager(nint manager);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_ListSavedDevicesAlloc(nint manager, out nint json, out uint size);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_ListAttachedDevicesAlloc(nint manager, out nint json, out uint size);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_FreeJson(nint json);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_OpenSelectedDevice(nint manager,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string identifier,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string? scanId, out nint session);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_GetDeviceCapabilities(nint session, ref Capabilities caps);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_ConfigureStreams(nint session, in Streams options);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_SubscribeEx(nint session, FrameCallback frame, EventCallback notify, nint user);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_SubscribeImu(nint session, ImuCallback callback, nint user);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_GetFramePointCloud(Frame* frame, ref Frame cloud);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_Start(nint session);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_Stop(nint session);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_GetSessionStatus(nint session, ref Status status);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_WaitForEvent(nint session, uint timeout, out uint dispatched);
    [DllImport(Sdk, CallingConvention = Cdecl)]
    internal static extern int CxwlDepth_Close(nint session);
}
