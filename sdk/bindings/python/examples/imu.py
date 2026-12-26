"""Read independent RGB, depth and IMU events during one capture."""
from cxwl_depth import ColorFrame, DepthFrame, ImuBatch, TIME_VALID
from options import arguments, events, open_camera


def main():
    args = arguments(__doc__).parse_args()
    generation = None
    with open_camera(args, imu=True) as camera:
        for event in events(camera):
            key = (event.session_epoch, event.capture_generation)
            if generation != key:
                generation, rgb, depth, count = key, 0, 0, 0
            if isinstance(event, ColorFrame):
                rgb += 1
            elif isinstance(event, DepthFrame):
                depth += 1
            elif isinstance(event, ImuBatch):
                if event.discontinuity or event.known_missing_before:
                    print(f"IMU gap {event.discontinuity}, missing {event.known_missing_before}")
                    count = 0
                count += len(event.samples)
                timed = event.samples[(event.samples["flags"] & TIME_VALID) != 0]
                if rgb and depth and len(timed):
                    print(f"RGB {rgb}, depth {depth}, IMU {count}, dropped events {camera.dropped_events}")
                    print("Time (ns)", timed[-1]["timestamp_ns"])
                    print("Angular velocity (rad/s)", timed[-1]["gyro_rad_s"])
                    print("Specific force (m/s^2)", timed[-1]["specific_force_m_s2"])
                    return


if __name__ == "__main__":
    main()
