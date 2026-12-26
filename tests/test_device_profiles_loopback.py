"""Run with CX101_TRANSPORT_TEST binaries only. All traffic stays on localhost."""
import argparse
import contextlib
import ctypes as c
import json
import math
import os
from pathlib import Path
import re
import secrets
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time

from test_depth_sdk_abi import Frame, Options
from test_firmware_readback import BOOT, INSTANCE, META, SERIAL, SN, frame, identities

BOARD_MODES = [24, 25, 30, 31, 32, 33]
PROFILE = dict(schema=1, soc="RV1103", rgb_count=1, tof_count=1)


def receipt(mode, generation):
    width, height = [(48, 32), (8, 8), (16, 16)][BOARD_MODES.index(mode) // 2]
    return dict(protocol="LSG1", paired_depth_native_protocol="LSG2", state="running",
                boot_id=BOOT, generation=generation, candidate_mode=mode, options="1,1",
                engine="native-hd-capture-v1", model_sha256="", capture_only=True, inference_location="none",
                depth_present=False, photon_enabled=False, width=256, height=256, fresh_ms=1000,
                video_transport="rtsp_h265", video_width=2304, video_height=1296, video_fps=30, video_kbps=4096,
                native_capture_protocol="native-m48-m16-m8-v2", native_columns=width, native_rows=height,
                point_cloud_format="xyz-f32le-metres")


def point(i):
    # Radial distance and the norm of the board XYZ sample must agree.
    x, y, distance = i / 10000, -0.1, 1 + i / 4000
    return x, y, math.sqrt(distance * distance - x * x - y * y)


def depth_reply(meta, request):
    magic, seq, xyz = struct.unpack_from("<III", request)
    assert magic == 0x3251534c and xyz == 1
    width, height = meta["native_columns"], meta["native_rows"]
    header = dict(meta, protocol="LSG2", request=seq, data=False, photon_data=False, rgb_data=False,
                  raw_data=True, raw_columns=width, raw_rows=height, raw_fov_correction=6,
                  tof_warning_flags=0, raw_sequence=str(seq), raw_timestamp_ns=str(10**9 + seq * 10**7),
                  raw_age_ms=0, video_progress_source="venc_info:chn0", video_encoded_sequence=str(seq),
                  video_retrieved_sequence=str(seq), video_observed_ns=str(seq), video_age_ms=0)
    wire = json.dumps(header, separators=(",", ":")).encode()
    count = width * height
    raw = b"".join(struct.pack("<HBB", 4000 + i, i % 255, 1) for i in range(count))
    points = b"".join(struct.pack("<fff", *point(i)) for i in range(count))
    return struct.pack("<9I", 0x3247534c, len(wire), 0, 0, len(raw), len(points), 0, 0, 0) + wire + raw + points


def imu_batch(n):
    # Synthetic 25 us timer, 23 ticks per sample, 24 samples per batch.
    done = 30000000000 + n * 13800000
    timer = (0xffc000 + n * 552) & 0xffffff
    head = struct.pack("<4Q4I", n * 24 + 1, done + 1000, done + 101000, done, timer, 0, 216, 0)
    return head + b"".join(struct.pack("<6hI", 0, -100, 0, 0, 0, 16384,
                                      (timer - (24 - i) * 23) & 0xffffff) for i in range(24))


def synthetic_video(ffmpeg):
    # One synthetic IDR, including parameter sets. The optional encoder runs
    # exclusively in the test process and is never linked into the SDK.
    encoded = subprocess.check_output([
        ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=red:size=2304x1296:rate=30",
        "-frames:v", "1", "-c:v", "libx265", "-preset", "ultrafast",
        "-x265-params", "pools=none:log-level=error:frame-threads=1:keyint=1:repeat-headers=1:info=0",
        "-f", "hevc", "pipe:1"], timeout=20)
    units = [nal for nal in re.split(b"\x00\x00\x00?\x01", encoded) if nal]
    assert {32, 33, 34}.issubset({(unit[0] >> 1) & 63 for unit in units})
    assert all(len(unit) < 64000 for unit in units)
    return units


def serve_rgb(stream, channel, units):
    # Minimal interleaved RTSP/RTP source. One intra picture per access unit.
    while line := stream.readline(1024):
        op, url, _ = line.decode().split()
        fields = {}
        while (line := stream.readline(2048)) not in (b"\r\n", b""):
            key, value = line.decode().split(":", 1)
            fields[key.lower()] = value.strip()
        headers = ["RTSP/1.0 200 OK", "CSeq: " + fields["cseq"]]
        body = ""
        if op == "OPTIONS":
            headers.append("Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN")
        elif op == "DESCRIBE":
            body = ("v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=SDK fixture\r\n"
                    "c=IN IP4 127.0.0.1\r\nt=0 0\r\na=control:*\r\nm=video 0 RTP/AVP 96\r\n"
                    "a=rtpmap:96 H265/90000\r\na=control:trackID=0\r\n")
            headers += ["Content-Base: " + url.rstrip("/") + "/", "Content-Type: application/sdp",
                        f"Content-Length: {len(body)}"]
        else:
            headers.append("Session: 12345678")
            if op == "SETUP":
                headers.append("Transport: RTP/AVP/TCP;unicast;interleaved=0-1")
        channel.sendall(("\r\n".join(headers) + "\r\n\r\n" + body).encode())
        if op != "PLAY":
            continue
        seq = 0
        for n in range(450):
            for i, unit in enumerate(units):
                seq += 1
                marker = 0x80 if i == len(units) - 1 else 0
                packet = struct.pack("!BBHII", 0x80, marker | 96, seq, 90000 + 3000 * n, 42) + unit
                channel.sendall(b"$\x00" + struct.pack("!H", len(packet)) + packet)
            time.sleep(1 / 30)
        return


class Peer(socketserver.BaseRequestHandler):
    def handle(self):
        raw = self.request
        raw.settimeout(6)
        peer = self.server
        try:
            if peer.legacy:
                self.exchange(raw, 2)
            else:
                raw.sendall(b"CX3\n")
                with peer.tls.wrap_socket(raw, server_side=True) as channel:
                    self.exchange(channel, 3)
        except OSError:
            # The SDK closes local streams as part of Stop/Disconnect.
            pass
        except Exception as exc:
            peer.errors.append(repr(exc))

    def exchange(self, channel, version):
        peer = self.server
        channel.sendall(f"CX{version} {SERIAL} {BOOT} {peer.instance} {secrets.token_hex(16)}\n".encode())
        with channel.makefile("rb") as stream:
            msg = stream.readline(769).decode().split()
            if not msg:
                return
            assert msg[0] == "CX" + str(version) and msg[3] == BOOT
            op = msg[2]
            args = msg[5:-1]
            peer.events.append((op, args))
            if op == "HELLO":
                assert msg[4:] == ["-", "-"]
                body = dict(peer.hello)
                if peer.release_unconfirmed:
                    if peer.reject_stop == "missing":
                        body.pop("active", None)
                    else:
                        body["active"] = True
            elif op in ("START", "START2"):
                assert args[0] == peer.hello["epoch"] and args[3] == "off"
                assert args[4:] == (["IMU1"] if op == "START2" else [])
                peer.meta = receipt(int(args[2]), args[1])
                calibration = dict(schema=1, run_id="dtof_" + args[1], sensor_fov_correction=6,
                                   processing_fov_correction=6, temporary_calibration=False)
                peer.grant = secrets.token_hex(16)
                body = dict(grant=peer.grant, capture=dict(receipt=peer.meta, calibration=calibration))
                if op == "START2" and not peer.bad_imu:
                    body["imu_protocol"] = 1
            elif op == "DATA":
                assert args[:2] == [peer.meta["generation"], peer.grant]
                body = dict(version=1, batch_bytes=432) if args[2] == "IMU" else {}
            elif op in ("PING", "STOP"):
                assert args == [peer.meta["generation"]]
                if op == "STOP" and peer.reject_stop:
                    peer.release_unconfirmed = True
                body = dict(stopped=not peer.release_unconfirmed)
            else:
                raise AssertionError(op)
            reply = dict(v=version, id=msg[1], code="ok", serial=SERIAL, boot=BOOT,
                         instance=peer.instance, body=body)
            channel.sendall(frame(json.dumps(reply, separators=(",", ":")).encode()))
            if op != "DATA":
                return
            if args[2] == "DEPTH":
                while request := stream.read(32):
                    channel.sendall(depth_reply(peer.meta, request))
            elif args[2] == "IMU":
                for n in range(300):
                    channel.sendall(imu_batch(n))
                    time.sleep(.0138)
            else:
                assert args[2] == "RGB"
                if peer.video:
                    serve_rgb(stream, channel, peer.video)
                else:
                    while channel.recv(4096):
                        pass


class Batch(c.Structure):
    _fields_ = [("size", c.c_uint32), ("count", c.c_uint32), ("epoch", c.c_uint64),
                ("generation", c.c_char_p), ("imu_epoch", c.c_uint32), ("gap", c.c_uint32),
                ("first", c.c_uint64), ("missing", c.c_uint64), ("fifo", c.c_uint64), ("samples", c.c_void_p)]


def exercise(sdk, registry, peer):
    lib = c.CDLL(str(sdk))
    ptr, string, number = c.c_void_p, c.c_char_p, c.c_uint32

    def bind(name, *args):
        fn = getattr(lib, "CxwlDepth_" + name)
        fn.restype, fn.argtypes = c.c_int32, args
        return fn

    manager, session = ptr(), ptr()
    open_manager = bind("OpenDeviceManager", c.POINTER(Options), ptr, ptr, c.POINTER(ptr))
    close_manager = bind("CloseDeviceManager", ptr)
    select = bind("OpenSelectedDevice", ptr, string, string, c.POINTER(ptr))
    disconnect, pump = bind("Disconnect", ptr), bind("Poll", ptr)
    get = bind("GetDeviceCapabilities", ptr, ptr)
    mount = bind("SetTofMount", ptr, number, c.c_int32)
    configure = bind("ConfigureStreams", ptr, ptr)
    motion = bind("GetMotionCapabilities", ptr, ptr)
    status = bind("GetMotionStatus", ptr, ptr)
    start, stop = bind("Start", ptr), bind("Stop", ptr)
    subscribe = bind("Subscribe", ptr, ptr, ptr, ptr)
    subscribe_imu = bind("SubscribeImu", ptr, ptr, ptr)
    cloud = bind("GetFramePointCloud", c.POINTER(Frame), c.POINTER(Frame))
    release = bind("FreeJson", ptr)

    def read(name, handle):
        fn = bind(name + "Alloc", ptr, c.POINTER(ptr), c.POINTER(number))
        raw, size = ptr(), number()
        assert fn(handle, c.byref(raw), c.byref(size)) == 0, name
        try:
            return json.loads(c.string_at(raw, size.value - 1))
        finally:
            assert release(raw) == 0

    def scan():
        return read("ListAttachedDevices", manager)

    def state():
        return read("GetState", session)

    @contextlib.contextmanager
    def selected(saved=None):
        token = None if saved else scan()["scan_id"].encode()
        assert select(manager, saved or SN.encode(), token, c.byref(session)) == 0
        try:
            assert state()["connection_state"] == "stopped"
            yield
        finally:
            deadline = time.monotonic() + 12
            while (code := disconnect(session)) == 2 and time.monotonic() < deadline:
                time.sleep(.01)
            assert code == 0, code
        if token:
            assert select(manager, SN.encode(), token, c.byref(session)) == 4 and not session.value

    def expect(angle, source, platform=0, modes=63, imu=0):
        values = (c.c_int32 * 9)(36)
        result = get(session, values)
        assert result == 0, (result, state(), peer.events[-3:])
        assert list(values) == [36, platform, 1, 1, int(bool(imu)), modes, imu, angle, source], list(values)
        mc = (number * 14)(56)
        assert motion(session, mc) == 0 and list(mc)[1:3] == [int(bool(imu)), imu]

    def options(mode=1, imu=False, index=0):
        return (number * 5)(20, mode, index, int(imu), 64)

    def capture(mode, angle, source, imu=False, bad_ack=False, reject_stop=False):
        frames, videos, samples, failures = [], [], [], []
        previous = len(peer.events)

        @c.CFUNCTYPE(None, ptr, c.POINTER(Frame))
        def depth(_, address):
            data = address.contents
            try:
                if data.stream == 1:
                    assert (data.image.width, data.image.height) == (2304, 1296)
                    r, g, b = c.string_at(data.image.data, 3)
                    assert r > 235 and g < 20 and b < 20
                    videos.append((data.epoch, data.generation))
                    return
                assert data.stream == 2
                meta = json.loads(data.metadata)
                assert (meta["tof_index"], meta["tof_mount_degrees"], meta["tof_mount_source"]) == (0, angle, source)
                if not frames:
                    assert get(session, (number * 9)(36)) == 2 and mount(session, 0, 90) == 2
                    assert stop(session) == 2
                view = Frame(size=c.sizeof(Frame))
                assert cloud(address, c.byref(view)) == 0 and view.sequence == data.sequence
                assert view.epoch == data.epoch and view.generation == data.generation
                assert data.mode == mode and data.image.width == view.image.width
                count = data.image.width * data.image.height
                assert count == [1536, 64, 256][(mode - 1) // 2]
                depth_m = (c.c_float * count).from_address(data.image.data)
                points = (c.c_float * (3 * count)).from_address(view.image.data)
                for i in (0, 1, count - 1):
                    assert math.isclose(depth_m[i], 1 + i / 4000, abs_tol=1e-6)
                    assert math.isclose(points[i * 3], i / 10000, abs_tol=1e-6)
                    assert math.isclose(points[i * 3 + 2], point(i)[2], abs_tol=1e-6)
                frames.append((data.epoch, data.generation))
            except Exception as exc:
                failures.append(("depth", repr(exc), data.mode))

        @c.CFUNCTYPE(None, ptr, c.POINTER(Batch))
        def inertial(_, address):
            batch = address.contents
            try:
                assert batch.count == 24 and batch.size == c.sizeof(Batch)
                if not samples:
                    assert status(session, (number * 28)(112)) == 0 and stop(session) == 2
                    assert configure(session, options()) == 2 and subscribe_imu(session, None, None) == 2
                raw = c.string_at(batch.samples, 80)
                assert struct.unpack_from("<Q", raw)[0] == batch.first
                assert struct.unpack_from("<6h", raw, 40) == (0, -100, 0, 0, 0, 16384)
                samples.append((batch.epoch, batch.generation))
            except Exception as exc:
                failures.append(("IMU", repr(exc)))

        assert configure(session, options(mode, imu)) == 0
        assert subscribe(session, depth, None, None) == 0 and subscribe_imu(session, inertial, None) == 0
        peer.bad_imu = bad_ack
        peer.reject_stop = reject_stop
        try:
            assert start(session) == 0
            assert mount(session, 0, 90) == 2 and configure(session, options()) == 2
            deadline = time.monotonic() + 7
            while time.monotonic() < deadline:
                assert pump(session) == 0
                events = peer.events[previous:]
                if failures or peer.errors or (bad_ack and any(op == "STOP" for op, _ in events)):
                    break
                if (frames and (not imu or len(samples) >= 2) and (videos or not peer.video)
                        and any(op == "DATA" and a[2] == "RGB" for op, a in events)):
                    break
                time.sleep(.005)
            assert not failures and not peer.errors, (failures, peer.errors)
            starts = [(op, a) for op, a in events if op in ("START", "START2")]
            assert len(starts) == 1 and starts[0][0] == ("START2" if imu else "START"), (events, state())
            assert int(starts[0][1][2]) == BOARD_MODES[mode - 1]
            if bad_ack:
                assert not frames and not samples and any(op == "STOP" for op, _ in events)
            else:
                assert frames, (events, state())
                if peer.video:
                    assert set(videos) == set(frames), (videos[:1], frames[:1], state())
                assert set(samples) == (set(frames) if imu else set()), (samples[:1], frames[:1])
                assert {a[2] for op, a in events if op == "DATA"} == ({"DEPTH", "RGB", "IMU"} if imu else {"DEPTH", "RGB"})
                expect(angle, source, 1 if source == 2 else 0, imu=63 if imu else 0)
        finally:
            assert stop(session) == 0
            deadline = time.monotonic() + 9
            expected = "error" if reject_stop else "stopped"
            while time.monotonic() < deadline:
                assert pump(session) == 0
                if state()["connection_state"] == expected and not state()["busy"]:
                    break
                time.sleep(.01)
            assert state()["connection_state"] == expected and not state()["busy"], state()
            if reject_stop:
                assert peer.release_unconfirmed and state()["error"] == "capture_failed"
            assert subscribe(session, None, None, None) == 0 and subscribe_imu(session, None, None) == 0
            peer.bad_imu = False
            peer.reject_stop = peer.release_unconfirmed = False
        assert any(op == "STOP" and args[0] == starts[0][1][1] for op, args in peer.events[previous:])

    runtime = os.fsencode(sdk.parent)
    options_in = Options(c.sizeof(Options), 3, runtime, os.fsencode(registry))
    device = dict(id="legacy", name="fixture", host="127.0.0.1", ssh_port=22, serial=SERIAL, public_key="",
                  username="fixture", calibration="rv20261109-f6", camera_mount_rotation=180, legacy_coordinator=False,
                  last_connected="", service_instance=INSTANCE)
    registry.write_text(json.dumps(dict(kind="cxwl-depth-camera-devices", schema=1, active="legacy", devices=[device])))
    before = registry.read_bytes()
    assert open_manager(c.byref(options_in), None, None, c.byref(manager)) == 0
    try:
        peer.legacy = True
        saved = read("ListSavedDevices", manager)[0]["id"].encode()
        with selected(saved):
            expect(-1, 0)
            assert mount(session, 0, 90) == 0
            expect(90, 1)
        with selected(saved):
            expect(90, 1)
        peer.legacy = False
        with selected():
            expect(-1, 0)
            assert configure(session, options(1, True)) == 6 and configure(session, options(index=1)) == 6
            assert mount(session, 0, 0) == 0
            expect(0, 1)
        with selected():
            expect(0, 1)
            assert mount(session, 0, 90) == 0
            expect(90, 1)
            assert mount(session, 0, -1) == 0
            expect(-1, 0)
        print("PASS CX2/CX3 independent mount persistence, explicit clear and single-use scan IDs", flush=True)

        for descriptor in (dict(PROFILE, soc="RV1126"), dict(PROFILE, tof_count=2, soc="RV1103B"),
                           dict(PROFILE, tof_mount_degrees=180)):
            peer.hello = dict(META, device_profile=descriptor)
            row = scan()["devices"][0]
            assert not row["selectable"] and not row["verified"] and "device_id" not in row
        peer.hello = dict(META, device_profile=dict(PROFILE, tof_mount_degrees=0))
        old = scan()["scan_id"].encode()
        peer.hello["device_profile"]["tof_mount_degrees"] = 90
        assert select(manager, SN.encode(), old, c.byref(session)) == 4 and not session.value
        with selected():
            expect(90, 2, platform=1)
            assert mount(session, 0, 0) == 6
            expect(90, 2, platform=1)

        peer.hello = dict(META, imu_protocol=1, modes=[24, 25, 32],
                          device_profile=dict(PROFILE, tof_mount_degrees=0, imu_modes=[25, 30]))
        with selected():
            expect(0, 2, 1, 19, 2)
            assert configure(session, options(2, True)) == 0
            for invalid in (options(1, True), options(3), options(5, True), options(2, True, 1)):
                assert configure(session, invalid) == 6
                stats = (number * 28)(112)
                assert state()["mode"] == 2 and status(session, stats) == 0 and stats[1] == 1
        print("PASS reserved platforms, stale snapshots, authority and atomic stream selection", flush=True)
        for mode in range(1, 7):
            peer.hello = dict(META)
            with selected():
                angle = 90 if mode % 2 == 0 else 0
                assert mount(session, 0, angle) == 0
                capture(mode, angle, 1)
        print("PASS six native grids/modes, angle metadata, unchanged ranges, same-frame XYZ and STOP", flush=True)
        if peer.video:
            print("PASS interleaved H.265, native RGB8 and matching video/depth generations", flush=True)
        with selected():
            assert mount(session, 0, -1) == 0
            capture(1, -1, 0)
            assert mount(session, 0, 90) == 0
        peer.hello = dict(META, imu_protocol=1)
        with selected():
            expect(90, 1, imu=63)
            capture(1, 90, 1, imu=True)
        with selected():
            capture(2, 90, 1, imu=True, bad_ack=True)
        with selected():
            stats = (number * 28)(112)
            assert status(session, stats) == 0 and stats[1] == 0
            assert mount(session, 0, 0) == 0
            capture(6, 0, 1, imu=True)
            assert mount(session, 0, 90) == 0
        peer.hello = dict(META, device_profile=dict(PROFILE, tof_mount_degrees=0))
        with selected():
            capture(1, 0, 2)
        print("PASS START2, IMU1 samples, shared generation, bad receipt rollback and device precedence", flush=True)
        peer.hello = dict(META, imu_protocol=1)
        for reject in ("active", "missing"):
            with selected():
                capture(1, 90, 1, imu=True, bad_ack=True, reject_stop=reject)
        for invalid in (None, 0, "false", True):
            peer.hello = dict(META, active=invalid)
            assert not scan()["devices"][0]["selectable"]
        peer.hello = dict(META)
        with selected():
            expect(90, 1)
        print("PASS rejected STOP plus active or unknown state never reported as stopped", flush=True)
    finally:
        assert close_manager(manager) == 0
    assert registry.read_bytes() == before and not peer.errors, peer.errors


def consumers(tools, folder, peer):
    def command(tool, *args, success=True):
        result = subprocess.run([tools / ("CxwlDepth" + tool), *args], capture_output=True, timeout=25)
        assert (result.returncode == 0) == success, (tool, result.returncode, result.stderr[-500:])
        return result

    peer.hello = dict(META)
    output = folder / "overlay.png"
    before = len(peer.events)
    for tool in ["Imu", "CppImu"]:
        result = command(tool, "--sn", SN, success=False)
        assert b"IMU unavailable" in result.stderr
    assert not any(op.startswith("START") for op, _ in peer.events[before:])
    unknown = command("RgbdOverlay", "--sn", SN, "--save", output, success=False)
    assert b"Unknown ToF mount" in unknown.stderr and not output.exists(), unknown.stderr
    command("DeviceManagement", "profile-sn", SN, "0")
    mismatch = command("RgbdOverlay", "--sn", SN, "--save", output, success=False)
    assert b"matching ToF-to-RGB calibration" in mismatch.stderr and not output.exists(), mismatch.stderr

    reference = Path(__file__).resolve().parents[1] / "sdk/examples/RgbdOverlay/parameters/tof_to_rgb.json"
    data = json.loads(reference.read_text(encoding="utf-8"))
    data.update(tof_mount_degrees=0, R=[[1, 0, 0], [0, 1, 0], [0, 0, 1]], t_m=[0, 0, 0])
    temporary = folder / "synthetic.json"
    temporary.write_text(json.dumps(data))
    for angle, extra in [(0, ["--calibration", temporary]), (90, [])]:
        command("DeviceManagement", "profile-sn", SN, str(angle))
        target = folder / f"overlay-{angle}.png"
        result = command("RgbdOverlay", "--sn", SN, "--save", target, *extra)
        assert b"1536 projected points" in result.stdout, result.stdout
        assert struct.unpack_from("!II", target.read_bytes(), 16) == (2304, 1296)
    print("PASS overlay CLI, unknown/mismatched mount refused, synthetic 0 and reference 90", flush=True)
    peer.hello = dict(META, imu_protocol=1)
    for tool in ["Imu", "CppImu"]:
        result = command(tool, "--sn", SN)
        assert b"samples" in result.stdout and b"rad/s" in result.stdout
    print("PASS C/C++ IMU examples with and without IMU capability", flush=True)


def check_validators(runtime, folder, peer):
    scripts = Path(__file__).resolve().parents[1] / "tools"
    store = folder / "validator.json"

    def validate(name, script, angle, *extra, failure=None, sn=SN):
        output = folder / name
        result = subprocess.run([
            sys.executable, "-B", scripts / ("validate_sdk_" + script + ".py"),
            "--runtime", runtime, "--registry", store, "--output", output, "--sn", sn,
            "--expected-tof-mount", str(angle), "--seconds", "1", *extra], capture_output=True, timeout=90)
        if failure:
            assert result.returncode and failure in result.stderr, (name, result.stderr[-500:])
            return
        assert not result.returncode, (name, result.stdout[-400:], result.stderr[-500:])
        report = "motion.json" if script == "motion" else "summary.json"
        data = json.loads((output / report).read_text(encoding="utf-8"))
        assert data["selection"] == "product_sn"
        if "--legacy" in extra:
            assert data["legacy_no_motion"] and data["device_profile"]["tof_mount_degrees"] == angle
            return
        assert len(data["modes"]) == 6 and all(
            mode["ply_matches_board_bytes"] and mode["released"] and mode["quality_frames"] >= 30
            and mode["device_profile"]["tof_mount_degrees"] == angle for mode in data["modes"])
        transitions = data["transitions"]
        assert transitions["released"] and transitions["distinct_generations"] == len(transitions["steps"]) == 8
        assert all(step["device_profile"]["tof_mount_degrees"] == angle for step in transitions["steps"])
        if script == "motion":
            assert data["passed"] and transitions["steps"][0]["mode"] == 2

    peer.hello = dict(META)
    before = len(peer.events)
    validate("legacy", "motion", -1, "--legacy")
    validate("wrong-angle", "motion", 90, "--legacy", failure=b"ToF mount does not match")
    validate("wrong-id", "live_outputs", -1, "--development-runtime", sn=SN + "X", failure=b"Product not found")
    peer.hello = dict(META, device_profile=dict(PROFILE, tof_mount_degrees=0))
    validate("wrong-rgbd", "live_outputs", 90, "--development-runtime", failure=b"ToF mount does not match")
    assert not any(op.startswith("START") for op, _ in peer.events[before:])
    validate("dual", "live_outputs", 0, "--development-runtime", "--all-modes", "--transitions")
    peer.hello = dict(META, imu_protocol=1, device_profile=dict(PROFILE, tof_mount_degrees=90))
    before = len(peer.events)
    validate("wrong-imu", "motion", 0, failure=b"ToF mount does not match")
    assert not any(op.startswith("START") for op, _ in peer.events[before:])
    validate("motion", "motion", 90, "--modes", "2", "3", "4", "5", "6", "1", "--transitions")
    assert not store.exists() and not Path(str(store) + ".mounts").exists()
    print("PASS both validator CLIs, rejected selections, all six modes, transitions, reconnect, restart and PLY",
          flush=True)


def run(tools, folder, ffmpeg=None, validators=False):
    sdk = (tools / ("CxwlDepthSdk.dll" if os.name == "nt" else "libCxwlDepthSdk.so")).resolve(strict=True)
    library = sdk.read_bytes()
    for marker in (b"CX101_TEST_USB", b"CX101_TEST_PORT", b"CX101_TEST_CA"):
        if marker not in library:
            raise ValueError("Use the isolated CX101_TRANSPORT_TEST library only")
    for key in list(os.environ):
        if key.startswith(("RV_", "CX101_", "CXWL_")):
            del os.environ[key]
    with contextlib.ExitStack() as stack:
        peer = stack.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Peer))
        peer.daemon_threads = True
        peer.tls = identities(folder)[0]
        peer.video = synthetic_video(ffmpeg) if ffmpeg else None
        peer.instance, peer.hello, peer.legacy = INSTANCE, dict(META), False
        peer.reject_stop = peer.release_unconfirmed = False
        peer.events, peer.errors = [], []
        worker = threading.Thread(target=peer.serve_forever, args=(.05,), daemon=True)
        worker.start()
        stack.callback(worker.join)
        stack.callback(peer.shutdown)
        os.environ.update(CX101_TEST_USB=SERIAL, CX101_TEST_CA=str(folder / "ca.pem"),
                          CX101_TEST_PORT=str(peer.server_address[1]), XDG_DATA_HOME=str(folder / "data"))
        exercise(sdk, folder / "devices.json", peer)
        if sys.platform.startswith("linux"):
            peer.hello = dict(META)
            for args, angle in [([], -1), (["0"], 0), ([], 0), (["90"], 90), (["clear"], -1)]:
                result = subprocess.run([tools / "CxwlDepthDeviceManagement", "profile-sn", SN, *args],
                                        capture_output=True, timeout=10)
                assert result.returncode == 0, result.stderr
                assert json.loads(result.stdout)["tof_mount_degrees"] == angle
            print("PASS DeviceManagement profile-sn readback across processes")
            if peer.video:
                consumers(tools, folder, peer)
        if validators:
            check_validators(sdk.parent, folder, peer)
        assert not peer.errors, peer.errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tools", type=Path, help="Directory of loopback-only SDK and test runners")
    parser.add_argument("ffmpeg", nargs="?", help="Optional FFmpeg executable with libx265")
    parser.add_argument("--validators", action="store_true", help="Also exercise both live validators on synthetic data")
    args = parser.parse_args()
    if sys.flags.optimize or (args.validators and not args.ffmpeg):
        parser.error("Assertions must be enabled. --validators requires an FFmpeg encoder.")
    with tempfile.TemporaryDirectory() as tmp:
        run(args.tools.resolve(strict=True), Path(tmp), args.ffmpeg, args.validators)
