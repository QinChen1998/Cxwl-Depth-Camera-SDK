// Without arguments these checks require neither a native SDK nor a device.
using Cxwl.Depth;
using System.Runtime.InteropServices;
using System.Text.Json;

static void Require(bool condition, string message)
{
    if (!condition) throw new InvalidDataException(message);
}

static void Expect<T>(Action action) where T : Exception
{
    try { action(); }
    catch (T) { return; }
    throw new InvalidOperationException($"Missing exception {typeof(T)}");
}

var info = new FrameInfo(1, "a", "b", 1, 2, 2, 1, 2, 2, "{}");
var preview = new ColorFrame(info, []);
Require(!preview.HasSyncedTof, "Independent color");
Require(!(preview with { Info = info with { MetadataJson = "{\"sync_role\":\"intermediate\"}" } }).HasSyncedTof,
        "Intermediate color");
Require((preview with { Info = info with { MetadataJson = "{\"sync\":{\"tof_sequence\":42}}" } }).SyncedTofSequence == 42,
        "Paired color");
Expect<ArgumentOutOfRangeException>(() => new Camera("", "", synchronized: true, rgbHz: 25));
Expect<ArgumentOutOfRangeException>(() => new Camera("", "", synchronized: false, rgbHz: 30));
var frame = new DepthFrame(info, [5, 0, 5, 0], [3, 0, 4, 0, 0, 0, -4, 0, 3, 0, 0, 0],
                           [99, 0, 60, 0], [1, 1, 0, 0]);
Require(frame.Depth(DepthType.Z).SequenceEqual(new float[] {4, 0, 3, 0}), "Z plane");
Require(frame.Depth().SequenceEqual(new float[] {5, 0, 5, 0}), "Radial plane");
Require(frame.IsValid(0) && !frame.IsValid(1) && !frame.IsValid(2), "Validity");
Expect<SdkException>(() => (frame with { XyzM = null }).Depth(DepthType.Z));
Expect<ArgumentOutOfRangeException>(() => frame.Depth((DepthType)9));
Require(Marshal.SizeOf<ImuSample>() == 80 && new ImuSample { Flags = 1 }.TimeValid, "IMU layout");
var readings = new ImuBatch(1, "A", 1, 0, 1, 0, 0, [
    new ImuSample(), new ImuSample { Flags = 1, TimestampNs = 100 },
    new ImuSample { Flags = 1, TimestampNs = 1000099 },
    new ImuSample { Flags = 1, TimestampNs = 1000100 }]);
var rate = new ImuRateLimiter(1000);
var native = readings with { Samples = Enumerable.Range(0, 1713).Select(i => new ImuSample {
    Flags = 1, TimestampNs = ulong.MaxValue - 1000000000UL + (ulong)i * 1000000000UL / 1713 }).ToArray() };
foreach (var hz in new[] { 1, 333, 500, 1000 })
    Require(new ImuRateLimiter(hz).Select(native).Length == hz, "Fractional rate");
Require(new ImuRateLimiter().Select(readings).Length == 3, "Uncapped valid samples");
Require(rate.Select(readings).Select(s => s.TimestampNs).SequenceEqual(new ulong[] { 100, 1000100 }),
        "One millisecond minimum");
Require(rate.Select(readings).Length == 0, "Cross-batch limit");
Require(rate.Select(readings with { Discontinuity = 4 }).Length == 2, "Gap resets limiter");
Require(rate.Select(readings with { ImuEpoch = 2 }).Length == 2, "IMU epoch");
Require(rate.Select(readings with { ImuEpoch = 2, CaptureGeneration = "B" }).Length == 2, "New generation");
rate.Reset();
Require(rate.Select(readings).Length == 2, "Explicit reset");
Expect<ArgumentOutOfRangeException>(() => new ImuRateLimiter(-1));
Expect<ArgumentOutOfRangeException>(() => new ImuRateLimiter(1001));
var capabilities = new DeviceCapabilities(1, 1, 1, 1, 63, 4, 90, 1);
Require(Enumerable.Range(1, 6).All(i => capabilities.Supports(i)), "Six modes");
Require(capabilities.Supports(3, true) && !capabilities.Supports(1, true), "IMU mask");
Expect<ArgumentException>(() => new Camera("", "bad\0id"));
Expect<ArgumentOutOfRangeException>(() => new Camera("", "id", mode: 7));
Expect<ArgumentOutOfRangeException>(() => new Camera("", "id", synchronized: true, imuMaxHz: 1001));
Expect<ArgumentOutOfRangeException>(() => new Camera("", "id", synchronized: true, imuMaxHz: -1));
if (args.Length == 0)
{
    Console.WriteLine("Managed offline checks passed");
    return;
}
if (args.Length is not (3 or 4) || (args.Length == 4 && args[3] != "--imu"))
    throw new ArgumentException("ManagedChecks RUNTIME REGISTRY_OR_DASH ID [--imu]");

bool imu = args.Length == 4;
string? registry = args[1] == "-" ? null : args[1];
var camera = new Camera(args[0], args[2], registry: registry, imu: imu, queueSize: 128);
using (camera)
{
    Expect<InvalidOperationException>(() => new Camera(args[0], args[2], registry: registry));
    Expect<ArgumentOutOfRangeException>(() => camera.SetMode(7));
    var other = new Thread(() => Expect<InvalidOperationException>(() => camera.Read(0)));
    other.Start();
    other.Join();
    (ulong, string)? previous = null;
    for (int mode = 1; mode <= 6; ++mode)
    {
        camera.SetMode(mode, 60000);
        long limit = Environment.TickCount64 + 90000;
        (ulong, string)? current = null;
        int rgb = 0, depth = 0, valid = 0, samples = 0, timed = 0;
        ulong? last = null;
        DepthFrame? saved = null;
        float[]? z = null;
        while (Environment.TickCount64 < limit)
        {
            var ev = camera.Read(500);
            if (ev == null) continue;
            var epoch = (ev.SessionEpoch, ev.CaptureGeneration);
            current ??= epoch;
            Require(epoch == current && current != previous, "Capture generation mismatch");
            if (ev is ColorFrame color)
            {
                Require(color.Info.Mode == mode && color.Rgb.Length == 2304 * 1296 * 3, "Color frame");
                ++rgb;
            }
            if (ev is DepthFrame d)
            {
                var (w, h) = mode <= 2 ? (48, 32) : mode <= 4 ? (8, 8) : (16, 16);
                Require(d.Info.Mode == mode && d.Info.Width == w && d.Info.Height == h &&
                        d.ValidMask?.Length == w*h && d.Snr?.Length == w*h, "Depth and quality dimensions");
                var values = d.Depth(DepthType.Z);
                var radial = d.Depth();
                for (int j = 0; j < w*h; ++j)
                {
                    var points = d.XyzM!;
                    Require(values[j] == points[j * 3 + 2], "Z differs from same-frame XYZ");
                    if (!d.IsValid(j)) continue;
                    float x = points[j*3], y = points[j*3+1];
                    Require(Math.Abs(Math.Sqrt(x*x+y*y+values[j]*values[j]) - radial[j]) < 0.00001, "Radial norm");
                    ++valid;
                }
                if (saved == null) { saved = d; z = values; }
                ++depth;
            }
            if (ev is ImuBatch batch)
            {
                Require(imu && batch.Discontinuity == 0 && batch.KnownMissingBefore == 0, "Unexpected IMU gap");
                foreach (var sample in batch.Samples)
                {
                    Require(!last.HasValue || sample.Sequence == last.Value + 1, "IMU sequence");
                    last = sample.Sequence;
                    ++samples;
                    if (sample.TimeValid) ++timed;
                }
            }
            if (depth >= 10 && valid > 0 && rgb >= 2 && (!imu || timed > 50)) break;
        }
        Require(depth >= 10 && valid > 0 && rgb >= 2 && (!imu || timed > 50), "Streams incomplete");
        Require(camera.DroppedEvents == 0 && saved!.Depth(DepthType.Z).SequenceEqual(z!), "Owned frames or queue");
        Console.WriteLine(JsonSerializer.Serialize(new { mode, rgb, depth, valid, samples, timed, camera.DroppedEvents }));
        previous = current;
    }
}
camera.Dispose();
Expect<ObjectDisposedException>(() => camera.Read(0));
