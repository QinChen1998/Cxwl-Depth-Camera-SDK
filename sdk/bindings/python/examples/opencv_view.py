"""Display RGB with OpenCV, or save one image without a window."""
import cv2
from cxwl_depth import ColorFrame
from options import arguments, events, open_camera


def main():
    parser = arguments(__doc__)
    parser.add_argument("--save", help="Save the first color frame and exit")
    args = parser.parse_args()
    try:
        with open_camera(args, points=False, quality=False) as camera:
            while True:
                frame = next(f for f in events(camera) if isinstance(f, ColorFrame))
                bgr = cv2.cvtColor(frame.rgb, cv2.COLOR_RGB2BGR)
                if args.save:
                    if not cv2.imwrite(args.save, bgr):
                        raise OSError(f"Cannot save {args.save}")
                    return
                cv2.imshow("RGB", cv2.resize(bgr, None, fx=0.5, fy=0.5))
                if cv2.waitKey(1) & 0xff in (27, ord("q")):
                    return
    finally:
        if not args.save:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
