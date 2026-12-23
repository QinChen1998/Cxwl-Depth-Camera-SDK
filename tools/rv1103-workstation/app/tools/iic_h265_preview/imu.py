"""Deployment and six-axis IMU streaming over the shared workstation SSH session."""
from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import math
from pathlib import Path
import re
import struct
import threading
import time
import zlib

from .bus_port import CONTROLLERS, _fdt, _pin_handles, _u32
from .transport import BOARD_RUNTIME


IMU_DIR = BOARD_RUNTIME
SCRIPT = Path(__file__).with_name("imu_stream.sh")
CLOCK = 400_000
BATCH = 24
TARGET = 1660
PORT_LABELS = {"enable": "临时开启", "retime": "临时调频", "existing": "沿用原端口"}


@dataclass(frozen=True)
class Sample:
    sequence: int
    uptime: float
    status: int
    raw: tuple  # latest temperature, Gxyz, Axyz
    batch: FifoBatch | None = None
    extrema: tuple = ()

    @property
    def accel(self):
        return tuple(v * 0.000061 for v in self.raw[4:7])

    @property
    def gyro(self):
        return tuple(v * 0.00875 for v in self.raw[1:4])

    @property
    def temperature(self):
        return 25 + self.raw[0] / 256

    @classmethod
    def parse(cls, line):
        fields = line.split()
        try:
            if len(fields) != 19 or fields[:2] != ["IMU", "DATA"]:
                raise ValueError
            seq, up = int(fields[2]), float(fields[3])
            if seq < 1 or not math.isfinite(up) or up < 0:
                raise ValueError
            if not all(re.fullmatch(r"0[xX][a-fA-F0-9]{2}", v) for v in fields[4:]):
                raise ValueError
            status, *data = (int(v, 16) for v in fields[4:])
            if status & 3 != 3:
                raise ValueError
            return cls(seq, up, status, struct.unpack("<7h", bytes(data)))
        except ValueError:
            raise ValueError("IMU 数据长度、字节或就绪标志异常。") from None


def deployment_payload():
    """Package one atomic deployable file. No compiler is needed on the board."""
    script = SCRIPT.read_bytes().replace(b"\r\n", b"\n")
    try:
        binary = SCRIPT.with_name("imu_fifo.arm").read_bytes()
    except OSError as exc:
        raise RuntimeError("缺少 IMU 采集程序 imu_fifo.arm，请使用完整交付包。") from exc
    if (binary[:6] != b"\x7fELF\x01\x01" or binary[18:20] != b"\x28\x00"
            or script.count(b"__IMU_BINARY_B64__") != 1
            or script.count(b"__IMU_BINARY_SHA256__") != 1):
        raise RuntimeError("IMU 采集程序或部署模板不正确。")
    return (script.replace(b"__IMU_BINARY_B64__", base64.encodebytes(binary).rstrip())
            .replace(b"__IMU_BINARY_SHA256__", sha256(binary).hexdigest().encode("ascii")))


@dataclass(frozen=True)
class FifoBatch:
    """A complete FIFO transaction, with host receipt and device monotonic clocks."""
    sequence: int
    status_us: int
    begin_us: int
    done_us: int
    words: int
    temperature: int
    tx_us: int
    previous_write_us: int
    data: bytes
    received: float

    @classmethod
    def parse(cls, line, received):
        try:
            body, crc = line.rsplit(" ", 1)
            if len(crc) != 8 or zlib.crc32(body.encode("ascii")) != int(crc, 16):
                raise ValueError
            fields = body.split()
            if len(fields) != 11 or fields[:2] != ["IMU", "FIFO"]:
                raise ValueError
            b = cls(*map(int, fields[2:10]), bytes.fromhex(fields[10]), received)
            if (len(b.data) != BATCH * 12 or b.sequence < BATCH or b.sequence % BATCH
                    or not 0 < b.status_us <= b.begin_us < b.done_us <= b.tx_us
                    or not BATCH * 6 <= b.words < 2048 or not -32768 <= b.temperature <= 32767
                    or b.previous_write_us < 0):
                raise ValueError
            return b
        except ValueError:
            raise ValueError("IMU FIFO 数据校验、长度、计数或时间异常。") from None

    def summary(self):
        # Keep the full payload, the latest reading and extrema of each axis.
        groups = tuple(struct.iter_unpack("<6h", self.data))
        extrema = tuple((min(axis), max(axis)) for axis in zip(*groups))
        return Sample(self.sequence, self.done_us / 1e6, 3,
                      (self.temperature,) + groups[-1], self, extrema)


class SecondWindow:
    """Lowest count just before each arriving batch, including gaps between arrivals."""
    def __init__(self):
        self.times = deque()
        self.start = self.end = self.minimum = None
        self.groups = 0
        self.low = False

    @property
    def average(self):
        if self.start is None or self.end <= self.start:
            return 0.0
        return (self.groups - BATCH) / (self.end - self.start)

    def add(self, stamp):
        self.groups += BATCH
        self.end = stamp
        if self.start is None:
            self.start = stamp
        while self.times and self.times[0] < stamp - 1:
            self.times.popleft()
        count = BATCH * len(self.times)
        self.times.append(stamp)
        if stamp - self.start < 1:
            return None
        if self.minimum is None or count < self.minimum:
            self.minimum = count
        entering = count < TARGET and not self.low
        self.low = count < TARGET
        return count if entering else None


def port_reply(mode, handle, cells):
    # Check the operating tree even if /dev/i2c-3 was already present.
    pins = _pin_handles("i2c", [("i2c3m1-xfer", handle, cells)])
    if mode == "existing":
        return b"OK\n"
    settings = {"clock-frequency": _u32(CLOCK)}
    if mode == "enable":
        settings.update({"pinctrl-names": b"default\0", "pinctrl-0": pins, "status": b"okay\0"})
    elif mode != "retime":
        raise ValueError("未知的 IIC3 端口状态。")
    dtbo = _fdt([(CONTROLLERS["i2c"], settings)])
    return ("".join(f"\\0{byte:03o}" for byte in dtbo) + "\n").encode("ascii")


_BASE = f"""set -eu
umask 077
base={IMU_DIR}
runner=$base/imu_stream.sh
lock=/run/rv1103_imu_workstation.lock
""" + r"""
fail() { echo "IMU ERROR $*"; exit 1; }
[ ! -L "$base" ] && [ ! -L "$runner" ] || fail "IMU 目录或文件是链接，已中止"
[ ! -e "$lock" ] || fail "IMU 正在使用或部署，请先停止另一工作台"
"""
_LOCK = r"""
mkdir "$lock" || fail "IMU 操作冲突"
stage=''
cleanup() {
    if [ -n "$stage" ]; then rm -f "$stage"; fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 1' HUP TERM INT PIPE
"""
_INSTALL = _BASE + _LOCK + r"""
[ "$(tr -d '\000' < /proc/device-tree/aliases/i2c3)" = /i2c@ff460000 ] ||
    fail "设备树映射不符合 RV1103 IIC3"
mkdir -p "$base"
cd -P "$base"
[ "$(pwd -P)" = "$base" ] || fail "IMU 目录不匹配"
[ ! -e "$runner" ] || { [ -f "$runner" ] && grep -q '^# RV1103 I2C3_M1, IMU\.' "$runner"; } ||
    fail "存在同名非工作台文件，已保留"
stage=$(mktemp "$base/.imu.XXXXXX")
cat > "$stage"
printf '%s  %s\n' "$version" "$stage" | sha256sum -c - >/dev/null || fail "IMU 上传校验失败"
sh -n "$stage" || fail "IMU 脚本语法不兼容"
if [ ! -f "$runner" ] || ! cmp -s "$stage" "$runner"; then
    mv -f "$stage" "$runner"
    stage=''
fi
printf '%s  %s\n' "$version" "$runner" | sha256sum -c - >/dev/null || fail "IMU 安装校验失败"
echo "IMU INSTALLED $version"
"""
_REMOVE = _BASE + _LOCK + r"""
if [ ! -e "$runner" ]; then echo "IMU ABSENT"; exit 0; fi
cd -P "$base"
[ "$(pwd -P)" = "$base" ] && [ -f "$runner" ] &&
    grep -q '^# RV1103 I2C3_M1, IMU\.' "$runner" || fail "文件不属于 IMU 部署，已保留"
rm -f "$runner"
cd /
rmdir "$base" 2>/dev/null || :
echo "IMU REMOVED"
"""
_START = _BASE + r"""
[ -f "$runner" ] || fail "请先勾选 IMU 并点击「一键部署并预览」"
printf '%s  %s\n' "$version" "$runner" | sha256sum -c - >/dev/null ||
    fail "板端 IMU 版本或校验不一致，请重新部署 IMU"
exec sh "$runner"
"""


def _checked(session, cmd, expected, data=b""):
    status, lines = session.run(cmd, data)
    if status or not lines or lines[-1] not in expected:
        raise RuntimeError(" · ".join(lines[-2:]).removeprefix("IMU ERROR ") or "板端未确认 IMU 操作。")
    return lines[-1]


def _prepare_int1(session, report):
    """Run only for a V1.1 IMU deployment. No UART command is installed on the board."""
    try:
        guard = SCRIPT.with_name("imu_uart.sh").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise RuntimeError("无法读取工作台的 imu_uart.sh，请完整解压新版交付包。") from exc
    report("ssh_log", "正在检查 GPIO42，确认是 UART2 调试占用后将临时释放串口引脚…")
    try:
        status, lines = session.run(_BASE + _LOCK + guard, seconds=8)
    except (OSError, EOFError) as exc:
        raise RuntimeError("检查 GPIO42 时通信中断，未确认 UART2 引脚状态。请检查 USB 连接后重新一键部署。") from exc
    if not status and lines and lines[-1] == "IMU UART READY":
        report("ssh_log", "GPIO42 已是输入，未切换 UART2。")
    elif not status and lines and lines[-1] == "IMU UART RELEASED":
        report("ssh_log", "UART2 调试引脚已临时释放，GPIO42/43 已确认输入。停止采集后保持释放，重启后请再次一键部署。")
    else:
        detail = next((s[10:] for s in lines if s.startswith("IMU ERROR ")), "")
        raise RuntimeError(detail or "未确认 GPIO42 状态，未启动 IMU，请检查 USB 连接和引脚配置。")


def perform(session, action, stream, report, closing, *, remember=True):
    if action == "imu_remove":
        return _checked(session, _REMOVE, ("IMU ABSENT", "IMU REMOVED")) == "IMU REMOVED"
    if action not in ("imu_deploy", "imu_preview"):
        raise ValueError("未知的 IMU 操作。")
    payload = deployment_payload()
    version = sha256(payload).hexdigest()
    prefix = f"version={version}\n"
    if action == "imu_deploy" and not stream.stop.is_set():
        report("ssh_log", "正在上传 IMU 高速采集程序，校验 SHA-256…")
        _checked(session, prefix + _INSTALL, (f"IMU INSTALLED {version}",), payload)
        if remember:
            try:
                session.remember_deployment()
            except OSError as exc:
                raise RuntimeError("IMU 文件已部署，但本机未能保存 SSH 指纹，未启动采集。") from exc
        report("ssh_log", f"IMU 部署校验通过 · {IMU_DIR}/imu_stream.sh")
        if not closing.is_set() and not stream.stop.is_set():
            _prepare_int1(session, report)
    if closing.is_set() or stream.stop.is_set():
        return "已取消启动，未采集。"
    report("ssh_log", "正在核对 IIC3、GPIO42 和 IMU 接线…")
    with session.deadline(12):
        channel = session.command(prefix + _START)
    with channel:
        try:
            stream.read(channel, report, closing)
        except RuntimeError as exc:
            if action == "imu_preview" and str(exc).startswith("GPIO42 未释放"):
                raise RuntimeError("GPIO42 未释放。普通连接不会切换 UART2，请确认 SoC V1.1 接线后点击「一键部署并预览」。") from exc
            raise
        if not channel.status_event.wait(3) or channel.recv_exit_status() != 0:
            raise RuntimeError("IMU 恢复已确认，但脚本异常退出，请检查板端日志。")
    return "已停止采集，传感器、IIC3 和上下拉已恢复。"


class ImuStream:
    """The worker stores bounded recent history. Tk never has to drain old frames."""

    def __init__(self):
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.done = threading.Event()
        self.error = ""
        self.safe_to_continue = False
        self._lock = threading.Lock()
        self._frames = deque(maxlen=400)
        self._arrival = 0.0
        self.board_window = SecondWindow()
        self.host_window = SecondWindow()

    def begin(self, session, deploy, report, closing, *, remember=True):
        """Start IIC3 first. SPI and H.265 use separate channels of this transport."""
        self.report = report

        def watch():
            try:
                perform(session, "imu_deploy" if deploy else "imu_preview", self, report, closing, remember=remember)
            except (OSError, EOFError, ValueError, RuntimeError) as exc:
                self.error = str(exc) or "IMU 通道中断"
            except Exception as exc:
                self.error = f"IMU 通道异常（{type(exc).__name__}）"
            finally:
                self.done.set()
                self.ready.set()

        threading.Thread(target=watch, daemon=True).start()
        if not self.ready.wait(20):
            raise TimeoutError("等待 IMU 采样数据超时。")
        if self.done.is_set() or closing.is_set():
            raise RuntimeError(self.error or "IMU 启动已取消。")

    def release(self):
        self.stop.set()
        if not self.done.wait(12):
            self.report("port_warning", "IMU 未在时限内确认恢复，请核对 IIC3。")
        elif self.error:
            self.report("imu_log", "IMU · " + self.error)
        else:
            self.report("imu_log", "IMU 已停止，传感器、IIC3 和上下拉已恢复。")

    def snapshot(self):
        with self._lock:
            return tuple(self._frames), self._arrival

    def publish(self, sample):
        with self._lock:
            prior = self._frames[-1] if self._frames else None
            if prior and bool(prior.batch) != bool(sample.batch):
                raise ValueError("IMU 采集格式发生变化。")
            if sample.sequence != (prior.sequence if prior else 0) + (BATCH if sample.batch else 1):
                raise ValueError("IMU 数据序号不连续。")
            if self._frames and sample.uptime <= self._frames[-1].uptime:
                raise ValueError("IMU 采样时间未递增。")
            if prior and sample.batch:
                if (sample.batch.status_us < prior.batch.done_us or
                        sample.batch.words + BATCH * 6 < prior.batch.words or
                        sample.batch.received < prior.batch.received):
                    raise ValueError("IMU 时间戳或 FIFO 计数回退。")
            self._frames.append(sample)
            self._arrival = time.monotonic()
            self.ready.set()

    def read(self, channel, report, closing):
        channel.settimeout(9)
        requested = ""
        int1 = port = pull = ready = stopped = restored = False
        error = detail = ""
        try:
            with channel.makefile("rb") as lines:
                for raw in lines:
                    stamp = time.perf_counter()
                    line = raw.decode("utf-8", "replace").strip()
                    fields = line.split()
                    stopping = self.stop.is_set() or closing.is_set() or bool(error)
                    if line.startswith("IMU ERROR "):
                        error = error or line[10:]
                    elif line.startswith("IMU WARNING "):
                        error = " · ".join(filter(None, (error, line[12:])))
                    elif line == "IMU RESTORED":
                        restored = True
                    elif line.startswith("IMU REQUEST "):
                        try:
                            if requested or not int1 or len(fields) != 5:
                                raise ValueError("IIC3 检查响应异常。")
                            reply = port_reply(*fields[2:])
                            requested = fields[2]
                        except (RuntimeError, ValueError) as exc:
                            error = str(exc)
                        stopped = stopping or bool(error)
                        channel.sendall(b"STOP\n" if stopped else reply)
                    elif line == "IMU NEXT" and not stopped:
                        if not ready:
                            error = error or "缺少芯片身份确认，已停止读取。"
                        stopped = stopping or bool(error)
                        channel.sendall(b"STOP\n" if stopped else b"READ\n")
                    elif line.startswith("IMU FIFO "):
                        if not stopping and not stopped:
                            try:
                                if not ready:
                                    raise ValueError("IMU 未就绪，已拒绝数据。")
                                batch = FifoBatch.parse(line, stamp)
                                self.publish(batch.summary())
                                for name, window, t in (("板端", self.board_window, batch.done_us / 1e6),
                                                        ("电脑", self.host_window, stamp)):
                                    count = window.add(t)
                                    if count is not None:
                                        report("imu_log", f"IMU · {name}最近 1 秒 {count} Hz，低于目标 "
                                               f"{TARGET} Hz · 继续采集")
                            except ValueError as exc:
                                error = str(exc)
                        if (stopping or error) and not stopped:
                            channel.sendall(b"STOP\n")
                            stopped = True
                    elif line.startswith("IMU DATA "):
                        if not stopping:
                            try:
                                if not ready:
                                    raise ValueError("IMU 未就绪，已拒绝数据。")
                                self.publish(Sample.parse(line))
                            except ValueError as exc:
                                error = str(exc)
                    elif line == "IMU INT1":
                        int1 = True
                        report("imu_step", ("int1", "GPIO42 已释放"))
                    elif line == "IMU SDA RELEASED":
                        report("imu_log", "IMU · GPIO58/59 无内核占用，已将 GPIO58 从输出低电平临时切为输入，GPIO59 保持输入。")
                    elif line == "IMU SDA RESTORED":
                        report("imu_log", "IMU · GPIO58 已恢复原输出低电平，GPIO59 保持输入。")
                    elif line == "IMU PORT " + requested and requested:
                        port = True
                        report("imu_step", ("port", PORT_LABELS[fields[-1]] + f" · {CLOCK // 1000} kHz"))
                    elif line == "IMU PULL" and port:
                        pull = True
                        report("imu_step", ("pull", "SDA、SCL 内部上拉已开启，空闲电平为高"))
                    elif line in ("IMU CHIP 0x6a", "IMU CHIP 0x6b") and pull:
                        ready = True
                        report("imu_step", ("chip", "0x" + fields[-1][2:].upper()))
                    elif line:
                        detail = line[:180]
        except (OSError, EOFError) as exc:
            error = error or f"IMU 数据连接中断（{type(exc).__name__}）"
        finally:
            if not restored and requested:
                report("port_warning", "未确认 IMU 恢复，请核对传感器、IIC3 频率和上拉状态。")
        if error:
            self.safe_to_continue = restored and not self.ready.is_set()
            raise RuntimeError(error)
        if not stopped or not restored:
            raise RuntimeError(detail or "IMU 采集意外退出，请检查 SSH 连接或重新部署。")
        board, pc = self.board_window, self.host_window
        if board.minimum is not None and pc.minimum is not None:
            report("imu_log", f"IMU · 全程平均（板端 / 电脑） {board.average:.2f} Hz / {pc.average:.2f} Hz"
                   f" · 1 秒最低（板端 / 电脑） {board.minimum} Hz / {pc.minimum} Hz")
