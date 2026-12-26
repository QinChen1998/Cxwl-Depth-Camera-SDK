"""Live integration checks for an installed cxwl-depth wheel on a registered camera."""
import argparse
import json
from pathlib import Path
import time

import numpy as np
from cxwl_depth import Camera, ColorFrame, DepthFrame, ImuBatch, TIME_VALID, list_devices


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def capture(camera, mode, imu, output):
    width, height = [(48, 32), (8, 8), (16, 16)][(mode - 1) // 2]
    generation = None
    rgb = depth = timed = samples = gaps = 0
    sequence_gaps = discontinuity_flags = known_missing = 0
    first = None
    last_sample = None
    max_error = 0
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        item = camera.read(1000)
        if item is None:
            continue
        key = (item.session_epoch, item.capture_generation)
        if generation is None:
            generation = key
        require(generation == key, "Unexpected capture generation change")
        if isinstance(item, ImuBatch):
            require(imu and len(item.samples), "Unexpected IMU batch")
            if last_sample is not None:
                mismatch = int(item.first_sequence != last_sample + 1)
                sequence_gaps += mismatch
                gaps += mismatch
            last_sample = int(item.samples["sequence"][-1])
            discontinuity_flags |= int(item.discontinuity)
            known_missing += int(item.known_missing_before)
            gaps += int(bool(item.discontinuity or item.known_missing_before))
            samples += len(item.samples)
            timed += int(np.count_nonzero(item.samples["flags"] & TIME_VALID))
            for field in ("gyro_rad_s", "specific_force_m_s2"):
                require(np.isfinite(item.samples[field]).all(), field)
        elif isinstance(item, ColorFrame):
            require(item.mode == mode and item.rgb.shape == (1296, 2304, 3), "RGB layout")
            rgb += 1
        elif isinstance(item, DepthFrame):
            require(item.mode == mode and item.radial_m.shape == (height, width), "Wrong depth mode")
            require(item.xyz_m is not None and item.snr is not None and item.valid_mask is not None,
                    "Expected board XYZ and quality planes")
            radial, z = item.depth(), item.depth("z")
            np.testing.assert_array_equal(item.depth("radial"), radial)
            np.testing.assert_array_equal(item.xyz_m[..., 2], z)
            np.testing.assert_array_equal(z == 0, radial == 0)
            np.testing.assert_array_equal(item.valid, (radial > 0) & (item.valid_mask != 0))
            error = np.abs(np.linalg.norm(item.xyz_m.astype("f8"), axis=-1) - radial)
            require(error.max() < 1e-5, "Board XYZ magnitude differs from R")
            max_error = max(max_error, float(error.max()))
            depth += 1
            if first is None:
                first = (item, radial.copy(), z.copy())
        if rgb >= 3 and depth >= 5 and (not imu or timed >= 96):
            break
    else:
        raise TimeoutError(f"Mode {mode}, RGB {rgb}, depth {depth}, timed IMU {timed}")
    frame, saved_r, saved_z = first
    np.testing.assert_array_equal(saved_z, frame.depth("z"))
    np.testing.assert_array_equal(saved_r, frame.depth())
    path = output / f"mode{mode}.ply"
    frame.save_ply(path)
    body = path.read_bytes().split(b"end_header\n", 1)[1]
    np.testing.assert_array_equal(np.frombuffer(body, "<f4").reshape(-1, 3), frame.points())
    result = dict(mode=mode, epoch=generation[0], rgb=rgb, depth=depth, imu_samples=samples,
                  timed=timed, gaps=gaps, max_norm_error_m=max_error,
                  dropped=camera.dropped_events, sequence_gaps=sequence_gaps,
                  discontinuity_flags=discontinuity_flags, known_missing=known_missing)
    print(json.dumps(result), flush=True)
    require(gaps == 0 and camera.dropped_events == 0, "IMU discontinuity or event queue overflow")
    return result, generation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--registry", type=Path, help="Override the current user's saved device file")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--imu", action="store_true")
    parser.add_argument("--modes", type=int, nargs="+", choices=range(1, 7), default=list(range(1, 7)))
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    options = dict(registry=args.registry, runtime=args.runtime)
    selected, = [x for x in list_devices(**options) if x["selected"] and x["ready"]]
    results = []
    previous = None
    with Camera(device_id=selected["id"], mode=args.modes[0], imu=args.imu, queue_size=128,
                **options) as camera:
        for mode in args.modes:
            camera.set_mode(mode)
            report, generation = capture(camera, mode, args.imu, args.output)
            if previous is not None:
                if mode == results[-1]["mode"]:
                    require(previous == generation, "Same mode unexpectedly restarted capture")
                else:
                    require(previous != generation, "Mode change retained old generation")
            previous = generation
            results.append(report)
    (args.output / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
