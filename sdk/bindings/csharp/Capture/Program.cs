using Cxwl.Depth;

static int Usage()
{
    Console.Error.WriteLine("Capture RUNTIME (--id ID | --sn SN | --list | --attached) " +
        "[--registry PATH] [--mode 1..6] [--depth-type radial|z] [--imu]");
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
    bool imu = false;
    DepthType type = DepthType.Radial;
    for (int i = list ? 2 : 3; i < args.Length; ++i)
    {
        switch (args[i])
        {
            case "--registry" when i + 1 < args.Length: registry = args[++i]; break;
            case "--mode" when i + 1 < args.Length: mode = int.Parse(args[++i]); break;
            case "--imu": imu = true; break;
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
    if (list)
    {
        Console.WriteLine(Camera.ListDevices(runtime, registry, selection == "--attached"));
        return 0;
    }
    using var camera = new Camera(runtime, args[2], mode, imu, selection == "--sn", registry);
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
        }
        else if (item is DepthFrame frame)
        {
            var image = frame.Depth(type);
            if (depth++ == 0)
            {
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
            foreach (var sample in batch.Samples)
            {
                if (sample.TimeValid && timed++ == 0)
                    Console.WriteLine($"IMU {sample.TimestampNs} ns, {sample.AngularVelocity} rad/s, " +
                                      $"{sample.SpecificForce} m/s²");
            }
        }
        if (rgb > 0 && depth > 0 && (!imu || timed > 0))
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
