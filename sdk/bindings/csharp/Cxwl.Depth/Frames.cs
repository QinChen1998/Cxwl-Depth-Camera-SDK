using System.Numerics;
using System.Runtime.InteropServices;

namespace Cxwl.Depth;

public enum DepthType { Radial, Z }

public sealed record DeviceCapabilities(uint Platform, uint RgbCount, uint TofCount, uint ImuCount,
    uint DepthModes, uint ImuModes, int TofMountDegrees, uint MountSource)
{
    public bool Supports(int mode, bool imu = false) =>
        mode is >= 1 and <= 6 && (DepthModes & (1u << (mode - 1))) != 0 &&
        (!imu || (ImuModes & (1u << (mode - 1))) != 0);
}

public abstract record CameraEvent(ulong SessionEpoch, string CaptureGeneration);

public sealed record FrameInfo(ulong SessionEpoch, string CaptureGeneration, string DeviceId,
    ulong Sequence, ulong TimestampNs, uint ClockDomain, uint Mode, int Width, int Height, string MetadataJson);

public sealed record ColorFrame(FrameInfo Info, byte[] Rgb)
    : CameraEvent(Info.SessionEpoch, Info.CaptureGeneration);

public sealed record DepthFrame(FrameInfo Info, float[] RadialM, float[]? XyzM, byte[]? Snr, byte[]? ValidMask)
    : CameraEvent(Info.SessionEpoch, Info.CaptureGeneration)
{
    // Rows are contiguous. XYZ is interleaved, with three floats per depth pixel.
    public bool IsValid(int index) => float.IsFinite(RadialM[index]) && RadialM[index] > 0 &&
                                      (ValidMask == null || ValidMask[index] != 0);

    public float[] Depth(DepthType type = DepthType.Radial)
    {
        if (type == DepthType.Radial) return RadialM;
        if (type != DepthType.Z) throw new ArgumentOutOfRangeException(nameof(type));
        if (XyzM == null) throw new SdkException("Board XYZ unavailable", Native.Unavailable);
        var result = new float[RadialM.Length];
        for (int i = 0; i < result.Length; ++i) result[i] = XyzM[3 * i + 2];
        return result;
    }
}

[StructLayout(LayoutKind.Sequential)]
public struct ImuSample
{
    public ulong Sequence, TimestampNs, EarliestNs, LatestNs;
    public uint Tick24, Flags;
    public short GyroX, GyroY, GyroZ, AccelX, AccelY, AccelZ;
    public Vector3 AngularVelocity;  // rad/s
    public Vector3 SpecificForce;    // m/s²
    private uint reserved;
    public readonly bool TimeValid => (Flags & 1) != 0;
    public readonly bool IntervalValid => (Flags & 2) != 0;
}

public sealed record ImuBatch(ulong SessionEpoch, string CaptureGeneration, uint ImuEpoch,
    uint Discontinuity, ulong FirstSequence, ulong KnownMissingBefore, ulong FifoDoneNs, ImuSample[] Samples)
    : CameraEvent(SessionEpoch, CaptureGeneration);

public sealed class SdkException(string operation, int code) : Exception($"{operation} returned SDK result {code}")
{
    public int Code { get; } = code;
}
