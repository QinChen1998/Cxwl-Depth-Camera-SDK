"""Count independent decoded streams over one common PC receive-time window."""
import threading
import time

from .imu import BATCH
from .transport import PREVIEW_CONFIG

SECONDS = 120
WINDOW = 5
NAMES = {"tof": "ToF", "rgb": "RGB", "imu": "IMU"}
CONFIG = dict(PREVIEW_CONFIG, bus="spi")


class Meter:
    """No images or raw IMU payloads retained. Counters are per complete sample."""
    def __init__(self, modules, seconds):
        self.seconds = seconds
        self.lock = threading.Lock()
        self.start = None
        self.last = {}
        self.rgb_previous = None
        self.strides = {1: 0, 2: 0}
        self.rgb_stride = 1
        self.rows = {k: dict(count=0, gaps=0, warnings=0, bins=[0] * (seconds // WINDOW))
                     for k in NAMES if k in modules}

    def image(self, name, frame):
        self.add(name, frame["sequence"], frame["monotonic_ns"], time.perf_counter(),
                 bool(frame.get("warning_flags")))

    def add(self, name, seq, ns, arrival, warning=False):
        with self.lock:
            self.last[name] = arrival
            if self.start is None:
                if len(self.last) == len(self.rows):
                    self.start = max(self.last.values()) + 3
                return
            elapsed = arrival - self.start
            # VENC can number a 15 Hz stream on the 30 Hz input timeline.
            # Learn only from normally spaced warm-up frames, then freeze.
            if name == "rgb" and elapsed < 0:
                if self.rgb_previous:
                    prior, stamp = self.rgb_previous
                    delta = (seq - prior) % (1 << 32)
                    if delta in self.strides and 50_000_000 <= ns - stamp <= 85_000_000:
                        self.strides[delta] += 1
                self.rgb_previous = seq, ns
                self.rgb_stride = 2 if self.strides[2] >= max(5, self.strides[1] + 1) else 1
            if not 0 <= elapsed < self.seconds:
                return
            row = self.rows[name]
            step = BATCH if name == "imu" else 1
            if row["count"]:
                stride = self.rgb_stride if name == "rgb" else step
                if seq != (row["seq"] + stride) % (1 << 32) or ns <= row["ns"]:
                    row["gaps"] += 1
                if ns <= row["ns"] or seq == row["seq"]:
                    return
            else:
                row["first_ns"] = ns
            row.update(seq=seq, ns=ns)
            row["warnings"] += int(warning)
            row["count"] += step
            row["bins"][int(elapsed // WINDOW)] += step

    def results(self, elapsed):
        with self.lock:
            result = {}
            for name, row in self.rows.items():
                samples = row["count"]
                hz = samples / elapsed
                step = BATCH if name == "imu" else 1
                board = ((samples - step) * 1e9 / (row["ns"] - row["first_ns"])
                         if samples > step else 0)
                windows = [v / WINDOW for v in row["bins"][:int(elapsed // WINDOW)]]
                def meets(rate):
                    return rate >= 1600 if name == "imu" else 14.55 <= rate <= 15.45
                result[name] = dict(count=samples, hz=hz, board=board, windows=windows,
                                    stride=self.rgb_stride if name == "rgb" else step,
                                    gaps=row["gaps"], warnings=row["warnings"],
                                    passed=elapsed == self.seconds and not row["gaps"]
                                    and meets(hz) and meets(board))
            return result


def run(preview, modules, report, closing, seconds=None):
    """Observe the live readers without consuming GUI frames or owning their session."""
    from .ssh_setup import Cancelled
    seconds = SECONDS if seconds is None else seconds
    if seconds < WINDOW or seconds % WINDOW:
        raise ValueError("测试时长必须是 5 秒的正整数倍。")
    imu = preview.session.imu
    active = modules & preview.modules
    failed = dict(preview.failures)
    meter = Meter(active, seconds)
    start_host = time.perf_counter()
    deadline = start_host + 25
    next_report = WINDOW
    last_seq = 0

    def drop(key, error):
        nonlocal active, last_seq, next_report, meter, deadline, start_host
        failed[key] = error
        active = active - {key}
        if not active:
            raise RuntimeError(f"{NAMES[key]} · {error}")
        meter = Meter(active, seconds)
        next_report = WINDOW
        last_seq = 0
        start_host = time.perf_counter()
        deadline = start_host + 25
        report("parallel_missing", (key, error))

    def observe(key, frame):
        current = meter
        if key in current.rows:
            current.image(key, frame)

    if not active:
        raise RuntimeError("所选模块均未就绪。")
    for key in modules - active:
        report("parallel_missing", (key, failed.get(key, "模块未就绪")))
    preview.observer = observe
    try:
        while True:
            if closing.wait(.04):
                raise Cancelled("操作员已停止频率测试。")
            if preview.status is not None or preview.stop.is_set():
                raise RuntimeError(preview.last_error or "采集提前退出。")
            for key in active - preview.modules:
                drop(key, preview.failures.get(key, "采集失败"))
            now = time.perf_counter()
            if "imu" in active:
                if imu.done.is_set():
                    drop("imu", imu.error or "IMU 已退出。")
                else:
                    for sample in imu.snapshot()[0]:
                        if sample.sequence <= last_seq:
                            continue
                        last_seq = sample.sequence
                        if not sample.batch:
                            drop("imu", "请重新部署高速 FIFO 版本。")
                            break
                        if sample.batch.received >= start_host:
                            meter.add("imu", last_seq, sample.batch.done_us * 1000, sample.batch.received)
            with meter.lock:
                start, last = meter.start, dict(meter.last)
            if start is None:
                if now >= deadline:
                    for key in active - last.keys():
                        drop(key, "首帧超时。" + preview.last_error)
                continue
            stalled = [key for key, stamp in last.items() if now - stamp > 3]
            if stalled:
                for key in stalled:
                    drop(key, "超过 3 秒无新数据。" + preview.last_error)
                continue
            elapsed = now - start
            if elapsed >= seconds:
                return meter.results(seconds)
            if elapsed >= next_report:
                report("parallel_progress", (elapsed, seconds, meter.results(elapsed)))
                next_report += WINDOW
    finally:
        if preview.observer is observe:
            preview.observer = None
