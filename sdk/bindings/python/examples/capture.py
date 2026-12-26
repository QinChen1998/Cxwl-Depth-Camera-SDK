"""Read R and Z from one depth frame and save an optional point cloud."""
from pathlib import Path

import numpy as np
from cxwl_depth import ColorFrame, DepthFrame
from options import arguments, events, open_camera


def main():
    parser = arguments(__doc__)
    parser.add_argument("--depth-type", choices=("radial", "z"), default="radial")
    parser.add_argument("--ply", type=Path)
    args = parser.parse_args()
    color = depth = generation = None
    with open_camera(args) as camera:
        for frame in events(camera):
            key = (frame.session_epoch, frame.capture_generation)
            if generation != key:
                generation, color, depth = key, None, None
            if isinstance(frame, ColorFrame):
                color = frame
            elif isinstance(frame, DepthFrame):
                depth = frame
            if color is not None and depth is not None:
                break

    print(f"RGB {color.rgb.shape}, depth {depth.radial_m.shape}, mode {depth.mode}")
    print(f"Valid {depth.valid.sum()}/{depth.valid.size}")
    if depth.snr is not None:
        print(f"SNR {depth.snr.min()}..{depth.snr.max()}")
    image = depth.depth(depth_type=args.depth_type)
    good = np.argwhere(depth.valid)
    if len(good):
        y, x = good[len(good) // 2]
        print(f"[{y},{x}] {args.depth_type}={image[y, x]:.6f} m")
        if depth.xyz_m is not None:
            print(f"R={depth.depth()[y, x]:.6f} m, Z={depth.depth('z')[y, x]:.6f} m")
    if args.ply:
        depth.save_ply(args.ply)


if __name__ == "__main__":
    main()
