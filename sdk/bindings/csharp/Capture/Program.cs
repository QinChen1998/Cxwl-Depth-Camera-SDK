using Cxwl.Depth;

static int Usage()
{
    Console.Error.WriteLine("Capture RUNTIME (--id ID | --sn SN | --list | --attached) " +
        "[--registry PATH] [--mode 1..6] [--depth-type radial|z] [--imu | --sync [--rgb-hz 15|30]] [--imu-max-hz 0..1000]");
    return 2;
}

if (args.Length < 2) return Usage();
try
{
    var runtime = args[0];
    var selection = args[1];
    if (selection is not ("--id" or "--sn" or "--list" or "--attached")) return Usage();
    bool list = selection is "--list" or "--attached";
    if (!list && args.Length < 3) return Usage();
    string? registry = null;
    int mode = 1;
    bool imu = false, sync = false;
    int? imuMaxHz = null;
    int? rgbHz = null;
    DepthType type = DepthType.Radial;
    for (int i = list ? 2 : 3; i < args.Length; ++i)
    {
        switch (args[i])
        {
            case "--registry" when i + 1 < args.Length: registry = args[++i]; break;
            case "--mode" when i + 1 < args.Length: mode = int.Parse(args[++i]); break;
            case "--imu": imu = true; break;
            case "--sync": sync = imu = true; break;
            case "--rgb-hz" when i + 1 < args.Length: rgbHz = int.Parse(args[++i]); break;
            case "--imu-max-hz" when i + 1 < args.Length: imuMaxHz = int.Parse(args[++i]); break;
            case "--depth-type" when i + 1 < args.Length:
                type = args[++i] switch
                {
                    "radial" => DepthType.Radial,
                    "z" => DepthType.Z,
                    _ => throw new ArgumentException("Choose radial or z")
                };
                break;
            default: return Usage();
        }
    }
    if (imuMaxHz.HasValue && (!imu || list || imuMaxHz is < 0 or > 1000)) return Usage();
    if (list && sync) return Usage();
    if (rgbHz.HasValue && (!sync || rgbHz is not (15 or 30))) return Usage();
    var rate = new ImuRateLimiter(sync ? 0 : (imuMaxHz ?? 1000));
    if (list)
    {
        Console.WriteLine(Camera.ListDevices(runtime, registry, selection == "--attached"));
        return 0;
    }
    using var camera = new Camera(runtime, args[2], sync, sync ? (imuMaxHz ?? 1000) : 1000,
                                  mode, imu, selection == "--sn", registry, rgbHz: rgbHz);
    var deadline = Environment.TickCount64 + 60000;
    (ulong, string)? generation = null;
    int rgb = 0, depth = 0, samples = 0, timed = 0;
    while (Environment.TickCount64 < deadline)
    {
        var item = camera.Read(500);
        if (item == null) continue;
        var key = (item.SessionEpoch, item.CaptureGeneration);
        if (generation != key)
        {
            generation = key;
            rgb = depth = samples = timed = 0;
        }
        if (item is ColorFrame color)
        {
            if (rgb++ == 0) Console.WriteLine($"RGB {color.Info.Width}x{color.Info.Height}");
            if (sync && rgb <= 2) Console.WriteLine($"RGB {color.Info.Sequence}, ToF {color.SyncedTofSequence?.ToString() ?? "none"}");
        }
        else if (item is DepthFrame frame)
        {
            var image = frame.Depth(type);
            if (depth++ == 0)
            {
                if (sync)
                {
                    using var metadata = System.Text.Json.JsonDocument.Parse(frame.Info.MetadataJson);
                    var match = metadata.RootElement.GetProperty("sync");
                    Console.WriteLine($"Matched IMU sequence {match.GetProperty("imu_sequence")}, span {match.GetProperty("span_ns")} ns");
                }
                int i = Array.FindIndex(image, value => value > 0 && float.IsFinite(value));
                Console.WriteLine($"Depth {frame.Info.Width}x{frame.Info.Height} {type} (m)");
                if (i >= 0 && frame.IsValid(i))
                    Console.WriteLine($"[{i}] {image[i]:F6} m, SNR {frame.Snr?[i]}, XYZ {frame.XyzM?.Length / 3}");
            }
        }
        else if (item is ImuBatch batch)
        {
            if (batch.Discontinuity != 0 || batch.KnownMissingBefore != 0)
            {
                Console.WriteLine($"IMU gap {batch.Discontinuity}, missing {batch.KnownMissingBefore}");
                samples = timed = 0;
            }
            samples += batch.Samples.Length;
            foreach (var sample in rate.Select(batch))
            {
                if (timed++ == 0)
                    Console.WriteLine($"IMU {sample.TimestampNs} ns, {sample.AngularVelocity} rad/s, " +
                                      $"{sample.SpecificForce} m/s²");
            }
        }
        if (rgb >= (rgbHz == 30 ? 2 : 1) && depth > 0 && (!imu || timed > 0))
        {
            Console.WriteLine($"RGB {rgb}, depth {depth}, IMU {samples}, dropped events {camera.DroppedEvents}");
            return 0;
        }
    }
    throw new TimeoutException("Waiting for camera data");
}
catch (Exception error)
{
    Console.Error.WriteLine(error.Message);
    return 1;
}
