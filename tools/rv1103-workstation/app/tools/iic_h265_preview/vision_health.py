"""V1.1 camera preflight and attribution of sensor startup failures."""
from ipaddress import IPv4Address
from pathlib import Path
import re


# The 2304 x 1296 H.265 encoder on this RV1103 requests 1311 4 KiB pages
# for its wrap buffer, in addition to the ISP and video input buffers.
WRAP_KIB = 5244
RUN_DIR = re.compile(r"/tmp/rv1103_rgb_tof_v1_3/run\.[A-Za-z0-9]{6}")
ALLOC_FAILED = re.compile(r"rk-dma-heap-cma: alloc failed, req-size:\s*(\d+) pages, ret:\s*-12\b")
KERNEL_LOG = r"""
dmesg 2>/dev/null | grep -E 'rk-dma-heap-cma: alloc failed|get_wrap_buf|mpp_vcodec_chan_start' | tail -24
"""


class RgbUnavailable(RuntimeError):
    """The camera cannot start, but the verified connection can still be used."""


def memory_command(host, allow_cleanup):
    try:
        address = str(IPv4Address(host))
    except ValueError:
        # Never pass unchecked user input to the shell or guess a DNS target.
        address, allow_cleanup = "", False
    script = Path(__file__).with_name("camera_cma.sh").read_text(encoding="utf-8")
    return f"server_ip={address}\nallow_cleanup={int(bool(allow_cleanup))}\n" + script


def memory_stats(lines):
    """Only trust a complete RV1103 bitmap consistent with its own counters."""
    counts = {}
    bitmap = []
    for line in lines:
        if m := re.fullmatch(r"(Total|Used):\s+(\d+) KiB", line):
            counts[m[1]] = int(m[2])
        elif re.fullmatch(r"[0-9a-fA-F]{8}(?:\s+[0-9a-fA-F]{8})*", line):
            bitmap.extend(line.split())
    if not counts.get("Total") or not 0 <= counts.get("Used", -1) <= counts["Total"]:
        return None, None
    free = counts["Total"] - counts["Used"]
    if len(bitmap) * 32 * 4 != counts["Total"]:
        return free, None
    # The low bit in each word describes the first page.
    bits = "".join(f"{int(word, 16):032b}"[::-1] for word in bitmap)
    if bits.count("0") * 4 != free:
        return free, None
    return free, max(map(len, bits.split("1"))) * 4


def check_camera_memory(session, auto_camera, report):
    camera = session.camera
    cleanup = auto_camera and camera and camera.requested and camera.paused
    status, lines = session.run(memory_command(session.host, cleanup), seconds=10)
    stamp = None
    for line in lines:
        if match := re.fullmatch(r"RGB HELD (\d+) (\d+)", line):
            report("camera_log", f"udhcpc (PID {match[1]}) 仍持有 {match[2]} KiB 视频缓冲。")
        elif match := re.fullmatch(r"RGB RELEASED (\d+) (\d+)", line):
            report("camera_log", f"已结束遗留的 udhcpc (PID {match[1]})，释放 {match[2]} KiB，USB 固定地址已复核。")
        elif line.startswith("RGB ERROR "):
            raise RgbUnavailable(line.removeprefix("RGB ERROR "))
        elif match := re.fullmatch(r"RGB CHECKED (\d+(?:\.\d+)?)", line):
            stamp = float(match[1])
    if status or stamp is None:
        raise RuntimeError("未收到完整的 RGB 启动检查结果，请检查板端连接。")
    free, largest = memory_stats(lines)
    if free is None:
        report("camera_log", "固件未提供 CMA 统计，将以相机实际启动结果为准。")
    else:
        size = f"最大连续块 {largest} KiB" if largest is not None else "连续块大小未知"
        report("camera_log", f"RGB 启动前 · CMA 空闲 {free} KiB · {size}。")
        if (free if largest is None else largest) < WRAP_KIB:
            raise RgbUnavailable(f"视频连续内存不足，CMA 空闲 {free} KiB，{size}，编码器需要 {WRAP_KIB} KiB。")
    return stamp


def rgb_failure(session, stamp, run_dir, explicit):
    """Use only the current run's log and kernel events after its preflight."""
    command = KERNEL_LOG if stamp is not None else ""
    if run_dir and RUN_DIR.fullmatch(run_dir):
        command += (f'log={run_dir}/pairs.log\n'
                    'if [ -f "$log" ] && [ ! -L "$log" ]; then '
                    'tail -40 "$log" | grep -F "RK_MPI RGB/H265 open" || :; fi\n')
    lines = []
    if command:
        try:
            _, lines = session.run(command, seconds=5)
        except (OSError, EOFError):
            pass
    events = []
    for line in lines:
        if "RK_MPI RGB/H265 open" in line:
            explicit = True
        match = re.match(r"\[\s*(\d+\.\d+)\]\s*(.*)", line)
        if match and stamp is not None and float(match[1]) >= stamp:
            events.append(match[2])
    if explicit or any("get_wrap_buf" in line or "mpp_vcodec_chan_start" in line for line in events):
        for line in reversed(events):
            if match := ALLOC_FAILED.search(line):
                return f"H.265 编码器启动失败，CMA 无法分配 {int(match[1]) * 4} KiB 连续视频内存（-12）。"
    if explicit:
        return "RK_MPI RGB/H265 open · 相机或 H.265 编码器初始化失败，未确认 CMA 分配异常。"
    return ""


class StartupLog:
    """Keep the original driver failure even when cleanup prints another error."""
    def __init__(self):
        self.run_dir = None
        self.rgb_open = False
        self.tof_failure = ""
        self.spi_open = False
        self.enable_zero = False
        self.rgb_missing = ""

    def observe(self, message):
        if message.startswith("RUN_DIR="):
            self.run_dir = message[8:].split(" ", 1)[0]
        if "RK_MPI RGB/H265 open" in message:
            self.rgb_open = True
        if message.startswith(("未识别 SC3336", "无法读取原相机参数")):
            self.rgb_missing = message
        if message.startswith("Successfully initialized SPI /dev/spidev0.0"):
            self.spi_open = True
        if re.search(r"\bpwup ENABLE=0x0+\b", message):
            self.enable_zero = True
        if message.startswith(("#Err,timeout", "#Err,CPU not ready", "Download Error", "#Err,FW downl", "ToF 驱动在首帧前退出",
                               "ToF 初始化超时", "ToF register readback missing")) and not self.tof_failure:
            self.tof_failure = message

    def failure(self, session, modules, stamp, received_rgb, readback):
        if "tof" in modules and readback is None and self.tof_failure:
            if self.enable_zero:
                prefix = "SPI 已打开，但 " if self.spi_open else ""
                return "tof", prefix + "ENABLE 读到 0x00，传感器未就绪。请检查 ToF 供电、EN 和 SPI 接线。"
            return "tof", "SPI 初始化失败 · " + self.tof_failure
        if "rgb" in modules and not received_rgb:
            detail = self.rgb_missing or rgb_failure(session, stamp, self.run_dir, self.rgb_open)
            if detail:
                return "rgb", detail
        return None


class VisionHealth:
    def __init__(self, report, auto_camera):
        self.report = report
        self.auto_camera = auto_camera
        self.stamp = None
        self.failures = {}

    def isolate(self, module, detail, selected):
        remaining = selected - {module}
        name = {"rgb": "RGB", "tof": "ToF", "imu": "IMU"}[module]
        if not remaining:
            raise RuntimeError(f"{name} 未启动 · {detail}")
        self.failures = {**self.failures, module: detail}
        active = " + ".join(k for k in ("ToF", "RGB", "IMU") if k.lower() in remaining)
        self.report("ssh_log", f"{name} 未启动 · {detail.rstrip('。')}。保留 {active}，等待数据。")
        return remaining
