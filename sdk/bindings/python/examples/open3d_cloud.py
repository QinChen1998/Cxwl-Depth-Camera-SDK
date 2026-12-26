"""Open a frame of board XYZ in Open3D, or save it to a PLY file."""
import open3d as o3d
from cxwl_depth import DepthFrame
from options import arguments, events, open_camera


def main():
    parser = arguments(__doc__)
    parser.add_argument("--save", help="Save a PLY file and exit")
    args = parser.parse_args()
    with open_camera(args, color=False) as camera:
        frame = next(f for f in events(camera) if isinstance(f, DepthFrame) and f.valid.any())
    points = frame.points()
    if not len(points):
        raise ValueError("No valid XYZ points")
    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(points.astype("float64"))
    if args.save:
        if not o3d.io.write_point_cloud(args.save, cloud):
            raise OSError(f"Cannot save {args.save}")
    else:
        o3d.visualization.draw_geometries([cloud])


if __name__ == "__main__":
    main()
