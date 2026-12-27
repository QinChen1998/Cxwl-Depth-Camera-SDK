"""Read independent streams or request synchronized RGB, depth and IMU."""
from cxwl_depth import ColorFrame, DepthFrame, ImuBatch, ImuRateLimiter
from options import arguments, events, open_camera


def main():
    parser = arguments(__doc__)
    parser.add_argument("--sync", action="store_true", help="Require board synchronization")
    parser.add_argument("--rgb-hz", type=int, choices=(15, 30), help="Synchronized color rate (default 15)")
    parser.add_argument("--imu-max-hz", type=int, default=1000, help="Average output in Hz, 0 for full rate")
    args = parser.parse_args()
    if args.rgb_hz is not None and not args.sync:
        parser.error("--rgb-hz requires --sync")
    if not 0 <= args.imu_max_hz <= 1000:
        parser.error("--imu-max-hz must be 0..1000")
    rate = ImuRateLimiter(0 if args.sync else args.imu_max_hz)
    generation = None
    with open_camera(args, imu=True, synchronized=args.sync, rgb_hz=args.rgb_hz,
                     imu_max_hz=args.imu_max_hz if args.sync else None) as camera:
        for event in events(camera):
            key = (event.session_epoch, event.capture_generation)
            if generation != key:
                generation, rgb, depth, count = key, 0, 0, 0
            if isinstance(event, ColorFrame):
                rgb += 1
                if args.sync and rgb <= 2:
                    print("RGB", event.sequence, "ToF", event.sync["tof_sequence"] if event.has_synced_tof else None)
            elif isinstance(event, DepthFrame):
                if args.sync and not depth:
                    match = event.sync
                    print("Matched IMU sequence", match["imu_sequence"], "span (ns)", match["span_ns"])
                depth += 1
            elif isinstance(event, ImuBatch):
                if event.discontinuity or event.known_missing_before:
                    print(f"IMU gap {event.discontinuity}, missing {event.known_missing_before}")
                    count = 0
                timed = rate.select(event)
                count += len(timed)
                if rgb >= (2 if args.rgb_hz == 30 else 1) and depth and len(timed):
                    print(f"RGB {rgb}, depth {depth}, IMU {count}, dropped events {camera.dropped_events}")
                    print("Time (ns)", timed[-1]["timestamp_ns"])
                    print("Angular velocity (rad/s)", timed[-1]["gyro_rad_s"])
                    print("Specific force (m/s^2)", timed[-1]["specific_force_m_s2"])
                    return


if __name__ == "__main__":
    main()
