"""Run with ROS 2 sourced and the matching native SDK on the library path.

Uses an isolated ROS domain selected by the caller. No enrollment or camera settings are changed.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess
import time

import numpy as np
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from rclpy.serialization import deserialize_message, serialize_message
from sensor_msgs.msg import CameraInfo, Image, Imu, PointCloud2
from std_msgs.msg import UInt64MultiArray

TOPICS = {
    "depth/image": Image, "tof/radial_m": Image, "tof/snr": Image, "tof/valid_mask": Image,
    "tof/points": PointCloud2, "depth/camera_info": CameraInfo, "tof/timing": UInt64MultiArray,
    "color/image_raw": Image, "color/camera_info": CameraInfo, "color/timing": UInt64MultiArray,
    "imu/data_raw": Imu, "imu/timing": UInt64MultiArray,
    "sync/imu": Imu, "sync/timing": UInt64MultiArray,
}


def require(value, what):
    if not value:
        raise RuntimeError(what)


def check_geometry(items, output):
    p = items["tof/points"]
    shape = (p.height, p.width)
    require(p.point_step == 12 and p.row_step == 12 * p.width and not p.is_dense, "Point layout")
    require([(f.name, f.offset, f.datatype, f.count) for f in p.fields] ==
            [("x", 0, 7, 1), ("y", 4, 7, 1), ("z", 8, 7, 1)], "Point fields")
    pts = np.frombuffer(p.data, "<f4").reshape(*shape, 3)
    good = np.isfinite(pts).all(axis=-1)
    require(np.isnan(pts[~good]).all(), "All missing coordinates must be NaN")
    require(np.all(pts[good, 2] > 0), "Nonpositive Z")
    mask = np.frombuffer(items["tof/valid_mask"].data, "u1").reshape(shape)
    require(np.all((mask == 0) | (mask == 1)), "Raw validity mask")
    if output != "z":
        radial = np.frombuffer(items["tof/radial_m"].data, "<f4").reshape(shape)
        require(np.isfinite(radial).all() and (radial >= 0).all(), "Radial missing values")
        np.testing.assert_array_equal(good, (radial > 0) & (mask == 1))
        np.testing.assert_allclose(radial[good], np.linalg.norm(pts[good], axis=1), atol=1e-5)
    if output != "radial":
        z = np.frombuffer(items["depth/image"].data, "<f4").reshape(shape)
        np.testing.assert_array_equal(z, pts[..., 2])
    return int(good.sum())


def bag_round_trip(path, messages):
    import rosbag2_py as bag
    storage = bag.StorageOptions(uri=str(path), storage_id="sqlite3")
    conversion = bag.ConverterOptions("", "")
    writer = bag.SequentialWriter()
    writer.open(storage, conversion)
    serialized = {}
    for number, (topic, msg) in enumerate(messages.items()):
        kind = type(msg)
        name = "/camera/" + topic
        spec = dict(name=name, type=f"{kind.__module__.split('.')[0]}/msg/{kind.__name__}",
                    serialization_format="cdr")
        try:
            meta = bag.TopicMetadata(id=number, **spec)
        except TypeError:
            meta = bag.TopicMetadata(**spec)
        writer.create_topic(meta)
        serialized[topic] = serialize_message(msg)
        writer.write(name, serialized[topic], time.time_ns())
    del writer
    reader = bag.SequentialReader()
    reader.open(storage, conversion)
    read = {}
    while reader.has_next():
        name, data, _ = reader.read_next()
        topic = name.removeprefix("/camera/")
        read[topic] = deserialize_message(data, TOPICS[topic])
        # A fresh CDR serialization may have different padding. Compare the stored bytes
        # with the exact buffer handed to the writer, then check the decoded fields.
        require(data == serialized[topic], "Bag payload mismatch: " + topic)
        require(read[topic] == messages[topic], "Bag message mismatch: " + topic)
    require(set(messages) == set(read), "Missing topics in rosbag2")
    return read


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, help="Override SDK directory together with --registry")
    parser.add_argument("--registry", type=Path, help="Override the current user's saved device file")
    parser.add_argument("--id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", type=int, default=1)
    parser.add_argument("--seconds", type=int, default=4)
    parser.add_argument("--imu", action="store_true")
    parser.add_argument("--synchronized", action="store_true")
    parser.add_argument("--rgb-hz", type=int, choices=(15, 30), default=15)
    parser.add_argument("--require-complete-sync", action="store_true",
                        help="Require matching stamps for every enabled image, point cloud and synchronized IMU")
    parser.add_argument("--imu-max-hz", type=int, help="Limit timed IMU output by sensor timestamp (0 for full rate)")
    parser.add_argument("--imu-depth", type=int, default=512, help="Subscriber queue length for IMU samples")
    parser.add_argument("--bag", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--color-max-fps", type=int, help="Override the node's color publishing limit (0 for no limit)")
    parser.add_argument("--require-continuous-imu", action="store_true",
                        help="Require uninterrupted batch timing and matching subscriber counts")
    parser.add_argument("--depth-output", choices=("z", "radial", "both"), default="both")
    args = parser.parse_args()
    args.synchronized |= args.require_complete_sync
    if args.rgb_hz == 30 and not args.synchronized:
        parser.error("--rgb-hz 30 requires synchronized acquisition")
    args.imu |= args.synchronized
    if (args.runtime is None) != (args.registry is None):
        parser.error("Use both --runtime and --registry, or omit both")
    if not 1 <= args.imu_depth <= 65536:
        parser.error("--imu-depth must be between 1 and 65536")
    if args.imu_max_hz is not None and (not args.imu or not 0 <= args.imu_max_hz <= 1000):
        parser.error("--imu-max-hz needs --imu and a limit of 0..1000")
    if args.color_max_fps is not None and args.color_max_fps < 0:
        parser.error("--color-max-fps must be non-negative")
    if args.require_continuous_imu and not args.imu:
        parser.error("--require-continuous-imu needs --imu")
    args.output.mkdir(parents=True)
    expected = set(TOPICS)
    if not args.synchronized:
        expected -= {"sync/imu", "sync/timing"}
    if not args.imu:
        expected -= {"imu/data_raw", "imu/timing"}
    if args.no_color:
        expected -= {t for t in TOPICS if t.startswith("color/")}
    if args.depth_output == "z":
        expected.remove("tof/radial_m")
    if args.depth_output == "radial":
        expected.remove("depth/image")
    grouped = defaultdict(dict)
    counts = Counter()
    complete, sample = {}, {}
    errors = []
    imu_stamps = []
    imu_flags, color_stamps = [], []
    published = raw_samples = discontinuities = batch_gaps = 0
    next_sequence = None
    matched = valid_points = 0
    width, height = [(48, 32), (8, 8), (16, 16)][(args.mode - 1) // 2]
    depth = {t for t in expected if t.startswith(("tof/", "depth/"))}
    stamps = defaultdict(set)
    intervals = []
    color_to_tof, sync_to_tof = {}, {}
    if args.synchronized:
        depth.update({"sync/imu", "sync/timing"})
        if not args.no_color:
            depth.update({"color/timing", "color/image_raw"})

    def receive(name, msg):
        nonlocal matched, valid_points, published, raw_samples, discontinuities, batch_gaps, next_sequence
        try:
            require(name in expected, "Disabled topic published: " + name)
            counts[name] += 1
            is_color = name.startswith("color/")
            is_imu = name.startswith("imu/")
            if name.endswith("timing"):
                fields = 9 if is_imu else 14 if name == "sync/timing" else 7 if is_color and args.rgb_hz == 30 else 6
                require(len(msg.data) == fields, "Timing fields")
                stamp = msg.data[0]
                if name == "sync/timing":
                    sync_to_tof[stamp] = msg.data[2]
                    times = [msg.data[k] for k in (3, 5, 8)]
                    require(max(times) - min(times) == msg.data[9] <= msg.data[10] < 5000000,
                            "Invalid synchronization bound")
                    require(abs(times[1] - times[2]) < 1000000, "IMU outside synchronization window")
                    intervals.append((msg.data[9], msg.data[10], msg.data[12], msg.data[13]))
                elif is_imu:
                    require(0 <= msg.data[6] <= msg.data[5] and msg.data[5] > 0, "Invalid IMU batch size")
                    if next_sequence is not None and next_sequence != msg.data[3]:
                        batch_gaps += 1
                    next_sequence = msg.data[3] + msg.data[5]
                    raw_samples += msg.data[5]
                    published += msg.data[6]
                    discontinuities += int(bool(msg.data[7] or msg.data[8]))
                    if msg.data[7] or msg.data[8]:
                        imu_flags.append((int(msg.data[7]), int(msg.data[8])))
                else:
                    if is_color:
                        color_stamps.append(stamp)
                        if args.rgb_hz == 30:
                            color_to_tof[stamp] = msg.data[6]
                    require(msg.data[4] == (1 if is_color and not args.synchronized else 2) and msg.data[5] == args.mode,
                            "Unexpected clock or mode")
            else:
                stamp = msg.header.stamp.sec * 1000000000 + msg.header.stamp.nanosec
                require(msg.header.frame_id == ("color_optical_frame" if is_color else
                                                 "imu_link" if isinstance(msg, Imu) else "tof_optical_frame"), name)
                if isinstance(msg, Imu):
                    require(msg.orientation_covariance[0] == -1, "Orientation must be unavailable")
                    if is_imu:
                        imu_stamps.append(stamp)
                else:
                    require((msg.width, msg.height) == ((2304, 1296) if is_color else (width, height)), name)
                if isinstance(msg, CameraInfo):
                    require(msg.k[0] == 0, "Unexpected calibration")
                if isinstance(msg, Image):
                    enc = "rgb8" if is_color else "mono8" if name in ("tof/snr", "tof/valid_mask") else "32FC1"
                    require(msg.encoding == enc and len(msg.data) == msg.step * msg.height, name)
            require(stamp > 0, "Zero stamp")
            if args.synchronized and not is_imu:
                require(stamp not in stamps[name], "Duplicate synchronized stamp on " + name)
                stamps[name].add(stamp)
            if name not in depth:
                sample.setdefault(name, msg)
            elif matched < 5:
                grouped[stamp][name] = msg
                if set(grouped[stamp]) == depth:
                    if args.synchronized:
                        group = grouped[stamp]
                        info = group["sync/timing"].data
                        require(info[1:4] == group["tof/timing"].data[1:4], "Mismatched ToF match")
                        if not args.no_color:
                            require(info[4:6] == group["color/timing"].data[2:4], "Mismatched RGB match")
                    valid_points += check_geometry(grouped[stamp], args.depth_output)
                    matched += 1
                    complete.update(grouped.pop(stamp))
                while len(grouped) > (10 if args.synchronized else 100):
                    del grouped[min(grouped)]
        except Exception as error:
            if not errors:
                errors.append(str(error))

    rclpy.init(args=[])
    node = rclpy.create_node("cxwl_verifier")
    executor = SingleThreadedExecutor()
    imu_qos = QoSProfile(depth=args.imu_depth, reliability=ReliabilityPolicy.BEST_EFFORT)
    timing_qos = QoSProfile(depth=512, reliability=ReliabilityPolicy.BEST_EFFORT)
    sync_qos = QoSProfile(depth=16, reliability=ReliabilityPolicy.BEST_EFFORT)
    for topic, cls in TOPICS.items():
        node.create_subscription(cls, "/camera/" + topic, lambda msg, k=topic: receive(k, msg),
                                 imu_qos if topic == "imu/data_raw" else
                                 timing_qos if topic == "imu/timing" else
                                 sync_qos if args.synchronized else qos_profile_sensor_data)
    cmd = [str(args.node), "--ros-args", "-r", "__ns:=/camera"]
    params = dict(device_id=args.id, depth_output=args.depth_output, mode=args.mode, duration_s=args.seconds,
                  enable_imu=str(args.imu).lower(), publish_color=str(not args.no_color).lower())
    if args.registry is not None:
        params.update(runtime=args.runtime.resolve(), registry=args.registry.resolve())
    if args.synchronized:
        params.update(synchronized="true", rgb_hz=args.rgb_hz)
    if args.color_max_fps is not None:
        params.update(color_max_fps=args.color_max_fps)
    if args.imu_max_hz is not None:
        params.update(imu_max_hz=args.imu_max_hz)
    for key, val in params.items():
        cmd += ["-p", f"{key}:={val}"]
    with (args.output / "node.log").open("wb") as stream:
        process = subprocess.Popen(cmd, stdout=stream, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + args.seconds + 120
        try:
            # Keep one subscription graph for the whole run, including queue drain.
            executor.add_node(node)
            while process.poll() is None and time.monotonic() < deadline:
                executor.spin_once(timeout_sec=0.1)
            # A slow subscriber can still have thousands of queued IMU samples at node exit.
            # A graph event can wake spin_once without dispatching a subscription callback.
            idle_since = time.monotonic()
            until = idle_since + 240
            while process.poll() is not None and time.monotonic() < until:
                before = sum(counts.values())
                executor.spin_once(timeout_sec=0.2)
                if sum(counts.values()) != before:
                    idle_since = time.monotonic()
                elif time.monotonic() - idle_since >= 2:
                    break
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=90)
            executor.shutdown()
            node.destroy_node()
            rclpy.shutdown()
    report = dict(rc=process.returncode, counts=dict(counts), coherent_depth_sets=matched,
                  valid_points=valid_points, imu_in_observed_batches=published, errors=errors)
    if args.synchronized and intervals:
        intermediate = {t for t, seq in color_to_tof.items() if seq == 0}
        if args.rgb_hz == 30 and not args.no_color:
            require(all(color_to_tof[t] == sync_to_tof[t] for t in color_to_tof.keys() & sync_to_tof.keys()),
                    "Color frame has an incorrect ToF sequence")
            report.update(intermediate_color=len(intermediate), paired_color=len(color_to_tof)-len(intermediate))
            report.update(intermediate_images=len(intermediate & stamps["color/image_raw"]),
                          paired_images=len(sync_to_tof.keys() & stamps["color/image_raw"]))
        enabled = [stamps[t] - intermediate if t.startswith("color/") else stamps[t]
                   for t in expected if not t.startswith("imu/")]
        report.update(complete_sync_sets=len(set.intersection(*enabled)),
                      observed_sync_sets=len(set.union(*enabled)),
                      max_span_ns=max(row[0] for row in intervals), max_bound_ns=max(row[1] for row in intervals),
                      rejected_after_lock=intervals[-1][2]-intervals[0][2], host_dropped_groups=intervals[-1][3])
    if len(color_stamps) > 1 and color_stamps[-1] > color_stamps[0]:
        report["observed_color_hz"] = (len(color_stamps) - 1) * 1e9 / (color_stamps[-1] - color_stamps[0])
    if args.imu:
        if args.imu_max_hz is not None:
            report["imu_max_hz"] = args.imu_max_hz
        if len(imu_stamps) > 1:
            report["imu_min_interval_ns"] = min(b - a for a, b in zip(imu_stamps, imu_stamps[1:]))
            if imu_stamps[-1] > imu_stamps[0]:
                report["observed_imu_hz"] = (len(imu_stamps)-1)*1e9/(imu_stamps[-1]-imu_stamps[0])
        report.update(imu_depth=args.imu_depth, raw_samples_in_observed_batches=raw_samples,
                      imu_discontinuities=discontinuities, imu_timing_gaps=batch_gaps,
                      imu_host_gaps=sum(bool(flags & 4) for flags, _ in imu_flags),
                      imu_known_missing=sum(missing for _, missing in imu_flags),
                      imu_received_minus_observed_published=len(imu_stamps) - published)
    print(json.dumps(report), flush=True)
    require(process.returncode == 0 and not errors, "Node or subscription failure")
    require(set(counts) == expected and matched > 0, f"Missing messages: {expected - set(counts)}")
    require(all(b > a for a, b in zip(imu_stamps, imu_stamps[1:])), "Non-monotonic IMU stamps")
    target = 500 if args.imu_max_hz is None else args.imu_max_hz
    if args.imu and target and not discontinuities and not batch_gaps:
        require(len(imu_stamps) > 1 and
                len(imu_stamps) - 1 <= (imu_stamps[-1] - imu_stamps[0]) * target / 1e9 + 1,
                "Too few IMU samples or average above the requested rate")
    if args.bag:
        messages = bag_round_trip(args.output / "bag", dict(complete, **sample))
        check_geometry(messages, args.depth_output)
        report.update(rosbag2_topics=len(messages))
    (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    if args.require_complete_sync:
        if args.rgb_hz == 30 and not args.no_color:
            require(color_to_tof and any(seq == 0 for seq in color_to_tof.values()) and
                    all(stamps[t] == set(color_to_tof) for t in expected if t.startswith("color/")),
                    "Missing intermediate image or timing")
            require(abs(len(color_to_tof)-2*report["intermediate_color"]) <= 1, "Unexpected 2:1 color ratio")
        require(report["complete_sync_sets"] == report["observed_sync_sets"] and not report["host_dropped_groups"],
                "At least one synchronized group is incomplete")
    if args.require_continuous_imu:
        require(not discontinuities and not batch_gaps and len(imu_stamps) == published,
                "Discontinuous IMU stream or missing ROS messages")


if __name__ == "__main__":
    main()
