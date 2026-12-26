"""Live IMU1 acceptance, using the same depth, F6, XYZ and PLY checks as the legacy validator."""
import argparse
import ctypes as c
import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time

from validate_sdk_live_outputs import (SDK, MODES, Status, capture, check, require, write_json,
                                       verify_transitions)
from measure_sdk_timing import Paths

U, Q, H = c.c_uint32, c.c_uint64, c.c_void_p


def fields(names, typ):
    return [(n, typ) for n in names.split()]


class Capabilities(c.Structure):
    _fields_ = fields("size version modes reserved_modes axes bits capacity reserved", U) + \
              fields("accel_range gyro_range", c.c_float) + fields("acceleration angular", c.c_double)


class MotionOptions(c.Structure):
    _fields_ = fields("size profile queue reserved", U)


class MotionStatus(c.Structure):
    _fields_ = fields("size profile state imu_epoch", U) + fields(
        "epoch last received dispatched restarts pipe_gaps dropped invalid_time source_missing stop_discarded", Q
    ) + fields("hz", c.c_double) + fields("queued high_water", U)


class Sample(c.Structure):
    _fields_ = fields("seq ns lo hi", Q) + fields("tick flags", U) + \
              fields("gyro accel", c.c_int16 * 3) + fields("omega force", c.c_float * 3) + fields("reserved", U)


class Batch(c.Structure):
    _fields_ = fields("size count", U) + [("epoch", Q), ("generation", c.c_char_p)] + \
              fields("imu_epoch gap", U) + fields("first missing done", Q) + [("samples", c.POINTER(Sample))]


Callback = c.CFUNCTYPE(None, H, c.POINTER(Batch))


class Acceptance(SDK):
    def __init__(self, runtime, registry, slow=False):
        super().__init__(runtime)
        self.owner = threading.get_ident()
        self.runtime = runtime
        self.registry = registry
        self.slow = slow
        self.identifier = None
        for name, types in {
            "Open": (c.POINTER(Paths), c.POINTER(H)), "SelectDevice": (H, c.c_char_p),
            "GetMotionCapabilities": (H, c.POINTER(Capabilities)), "SetMotionOptions": (H, c.POINTER(MotionOptions)),
            "GetMotionStatus": (H, c.POINTER(MotionStatus)), "SubscribeImu": (H, Callback, H)
        }.items():
            fn = getattr(self.dll, "CxwlDepth_" + name)
            fn.argtypes, fn.restype = types, c.c_int
            setattr(self, name, fn)
        self.imu_callback = Callback(self.imu)
        self.raw_disconnect, self.Disconnect = self.Disconnect, self.finish
        self.raw_subscribe, self.SubscribeEx = self.SubscribeEx, self.subscribe
        self.raw_stop, self.Stop = self.Stop, self.stop
        self.options = MotionOptions(c.sizeof(MotionOptions), 1, 2 if slow else 64, 0)
        self.caps = Capabilities(size=c.sizeof(Capabilities))
        self.report = []

    def open(self, session):
        if self.product_sn is not None:
            self.open_product(session)
        else:
            if self.identifier is None:
                self.identifier = json.loads(self.registry.read_text(encoding="utf-8-sig"))["active"].encode()
            paths = Paths(c.sizeof(Paths), 3, str(self.runtime).encode(), str(self.registry).encode())
            check(self.Open(c.byref(paths), c.byref(session)), "Open")
            check(self.SelectDevice(session, self.identifier), "SelectDevice")
        check(self.GetMotionCapabilities(session, c.byref(self.caps)), "GetMotionCapabilities")

    def legacy(self):
        session = H()
        try:
            self.open(session)
            require(self.caps.modes == self.caps.version == 0, "Legacy service unexpectedly advertises motion")
            require(self.SetMotionOptions(session, c.byref(self.options)) == 6, "Implicit legacy fallback")
            profile = self.profile(session)
            require(not profile.get("device_profile", {}).get("imu_count"), "Inconsistent legacy motion profile")
            return profile
        finally:
            if session:
                check(self.raw_disconnect(session), "Close legacy")

    def connect(self, options, session):
        self.session = session
        self.generations, self.errors, self.stopped = {}, [], False
        self.slept = False
        try:
            self.open(self.session)
            mode = options.mode
            require(self.caps.modes & (1 << (mode - 1)) and not self.caps.modes & ~63
                    and (self.caps.version, self.caps.axes, self.caps.bits, self.caps.capacity) == (1, 6, 24, 24),
                    "Incorrect or unavailable IMU capabilities for the selected mode")
            profile = self.profile(self.session, mode)
            if profile:
                require(profile["device_profile"]["imu_modes"] == self.caps.modes, "Inconsistent motion masks")
            check(self.SetMode(self.session, mode), "SetMode")
            check(self.SubscribeImu(self.session, self.imu_callback, 741), "SubscribeImu")
            check(self.SetMotionOptions(self.session, c.byref(self.options)), "SetMotionOptions")
            check(self.Start(self.session), "Start")
            require(self.SetMotionOptions(self.session, c.byref(self.options)) == 2, "Changing a running profile")
        except Exception:
            if self.session:
                while (code := self.raw_disconnect(self.session)) == 2:
                    super().dispatch(self.session)
                check(code, "Close after failed IMU setup")
            raise

    def subscribe(self, session, callback, event, user):
        @self.callback
        def check_frame(arg, p):
            f = p.contents.frame
            entry = self.generations.setdefault((f.epoch, f.generation), self.blank())
            label = "rgb" if f.stream == 1 else "depth"
            entry[label] += 1
            now = time.perf_counter()
            entry.setdefault(label + "_start", now)
            entry[label + "_end"] = now
            callback(arg, p)
        self.frame_callback = check_frame
        return self.raw_subscribe(session, check_frame, event, user)

    @staticmethod
    def blank():
        return dict(samples=0, valid=0, last=0, gaps=0, missing=0, rgb=0, depth=0, worst_interval_ms=0)

    def imu(self, user, p):
        if self.errors:
            return
        try:
            b = p.contents
            require(not self.stopped and self.owner == threading.get_ident() and user == 741, "Callback lifetime/thread")
            require(b.count == 24 and b.size == c.sizeof(Batch) and b.generation, "Batch layout")
            k = b.epoch, b.generation
            e = self.generations.setdefault(k, self.blank())
            if not e["samples"]:
                require(self.raw_stop(self.session) == 2, "Reentrant control")
                e["start"] = time.perf_counter()
            now = time.perf_counter()
            e["worst_interval_ms"] = max(e["worst_interval_ms"], (now - e.get("end", now)) * 1000)
            e["end"] = now
            require(b.first == e["last"] + 1 + b.missing, "Unaccounted sequence hole")
            e["missing"] += b.missing
            e["gaps"] |= b.gap
            for n in range(b.count):
                s = b.samples[n]
                require(s.seq == b.first+n and s.tick < 2**24, "Invalid sequence or tick")
                if s.flags & 1:
                    require(s.flags & 2 and 0 < s.lo <= s.ns <= s.hi, "Invalid time bounds")
                    e["valid"] += 1
                else:
                    require(not (s.ns or s.lo or s.hi), "Invalid time must be zero")
                for axis in range(3):
                    require(math.isclose(s.omega[axis], s.gyro[axis]*self.caps.angular, rel_tol=1e-6)
                            and math.isclose(s.force[axis], s.accel[axis]*self.caps.acceleration, rel_tol=1e-6),
                            "Unexpected SI conversion")
            e["samples"] += b.count
            e["last"] = b.first + b.count - 1
            if self.slow and e["samples"] > 2500 and not self.slept:
                self.slept = True
                time.sleep(.18)
        except Exception as exc:
            self.errors.append(str(exc))

    def dispatch(self, session):
        super().dispatch(session)
        if self.errors:
            raise RuntimeError(self.errors[0])

    def stop(self, session):
        self.stopped = True
        return self.raw_stop(session)

    def finish(self, session):
        status = MotionStatus(size=c.sizeof(MotionStatus))
        check(self.GetMotionStatus(session, c.byref(status)), "GetMotionStatus")
        rc = self.raw_disconnect(session)
        if rc:
            return rc
        entries = list(self.generations.values())
        for e in entries:
            for label in ("rgb", "depth"):
                if e[label] > 1:
                    e[label+"_hz"] = (e[label]-1)/(e[label+"_end"]-e[label+"_start"])
            if e["samples"] > 24:
                e["host_hz"] = (e["samples"]-24)/(e["end"]-e["start"])
        item = {"streams": entries, "status": {k: getattr(status, k) for k, _ in status._fields_}}
        self.report.append(item)
        print("IMU", json.dumps(item), flush=True)
        return rc

    def check_last(self):
        item = self.report[-1]
        s = item["status"]
        require(s["state"] == 0 and not s["queued"] and s["received"] ==
                s["dispatched"] + s["dropped"] + s["stop_discarded"], "Stop accounting")
        require(not s["pipe_gaps"] and not s["restarts"] and not s["source_missing"], "Hardware discontinuity")
        require(s["hz"] >= 1704, "IMU rate below 1704 Hz")
        for e in item["streams"]:
            require(e["depth"] and e["rgb"] and e["valid"] and e["samples"], "Mixed epochs or missing stream")
            if self.slow:
                require(e["gaps"] == 4 and e["missing"] == s["dropped"] > 0, "Host gap accounting")
            else:
                require(not (e["gaps"] or e["missing"] or s["dropped"]), "Data loss")


def main():
    parser = argparse.ArgumentParser()
    for key in ("runtime", "registry", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=4)
    parser.add_argument("--modes", type=int, choices=range(1, 7), nargs="+", default=[1])
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--slow", action="store_true")
    parser.add_argument("--queue-batches", type=int, help="Use 1..256 batches for normal capture (default 64)")
    parser.add_argument("--transitions", action="store_true")
    parser.add_argument("--sn", help="Select one verified product by exact S/N with a fresh scan for each session")
    parser.add_argument("--expected-tof-mount", type=int, choices=(-1, 0, 90), help="Check the known fixture, never write it")
    args = parser.parse_args()
    require(os.getenv("RV_TEST_OFFLINE_ONLY") != "1" and args.seconds > 0, "Live test settings")
    runtime, registry = args.runtime.resolve(), args.registry.resolve()
    sdk = Acceptance(runtime, registry, args.slow)
    if args.queue_batches is not None:
        require(not args.slow and 1 <= args.queue_batches <= 256, "Choose a normal queue or the slow-consumer scenario")
        sdk.options.queue = args.queue_batches
    sdk.expected_mount = args.expected_tof_mount
    require(sdk.AbiVersion() == 3 and c.sizeof(Sample) == 80 and c.sizeof(Batch) == 64, "ABI")
    args.output.mkdir(parents=True)
    report = dict(library_sha256=hashlib.sha256(sdk.path.read_bytes()).hexdigest(), motion=sdk.report, modes=[], queue=sdk.options.queue,
                  selection="product_sn" if args.sn is not None else "saved")
    try:
        with sdk.product(runtime, registry, args.sn):
            if args.legacy:
                report.update(sdk.legacy())
                report["legacy_no_motion"] = True
            else:
                for i in args.modes:
                    preset = MODES[i-1]
                    report["modes"].append(capture(sdk, runtime, registry, args.output/preset[1], preset, args.seconds))
                    sdk.check_last()
                if args.transitions:
                    start = sdk.Start
                    def restart(session):
                        sdk.stopped = False
                        return start(session)
                    sdk.Start = restart
                    report["transitions"] = verify_transitions(sdk, runtime, registry, args.output, args.modes)
                    for e in sdk.report[-1]["streams"]:
                        require(e["depth"] and e["rgb"] and e["samples"], "Incomplete IMU generation")
        report["passed"] = True
    finally:
        write_json(args.output/"motion.json", report)


if __name__ == "__main__":
    main()
