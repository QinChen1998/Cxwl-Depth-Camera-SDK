"""SSH and stream readers shared by the workstation and preview benchmark."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import threading
import time

from h265 import decode_stream
from latest_value import LatestValue
from protocol import DEFAULT_CONFIG, MODES, decode_packet, mode_id, validate_config

from .vision_health import StartupLog


RGB_PORT, TOF_PORT = 18840, 18862
PACKET_SIZE = 10995
LOCALHOST = "127.0.0.1"
PREVIEW_HOST = "172.32.0.93"
HOST_APP_DIR = Path(__file__).resolve().parents[2]
HOST_KEY_RECORD = Path(".local/ssh/.rv1103_host_check_20261126_known_hosts")
PREVIEW_KNOWN_HOSTS = HOST_APP_DIR / HOST_KEY_RECORD
if not PREVIEW_KNOWN_HOSTS.is_file():
    PREVIEW_KNOWN_HOSTS = HOST_APP_DIR.parent / HOST_KEY_RECORD
PREVIEW_CONFIG = dict(DEFAULT_CONFIG, resolution="48x32")
MEASUREMENT_FIELDS = ("iterations", "short_iterations", "threshold", "period_ms")
BOARD_RUNTIME = "/root/rv1103_rgb_tof_preview_v2"
BUS_DEVICES = {"i2c": "/dev/i2c-3", "spi": "/dev/spidev0.0"}
VISION = frozenset(("rgb", "tof"))
MODULES = VISION | {"imu"}


def v11_modules(selected, config):
    selected = frozenset(selected)
    if not selected or not selected.issubset(MODULES):
        raise ValueError("请至少选择一个有效模块。")
    if "tof" in selected and config.get("bus") != "spi":
        raise ValueError("SoC V1.1 的 ToF 仅连接 SPI0，IIC3 留给 IMU。")
    return selected


def find_ssh():
    if os.name == "nt":
        windows = Path(os.environ.get("SystemRoot") or r"C:\Windows")
        # Sysnative lets 32-bit Python reach the native System32 directory.
        for directory in ("Sysnative", "System32"):
            candidate = windows / directory / "OpenSSH" / "ssh.exe"
            if candidate.is_file():
                return str(candidate)
        return shutil.which("ssh.exe")
    return shutil.which("ssh")


def deployed_host_record(host):
    if not re.fullmatch(r"[a-zA-Z0-9:][a-zA-Z0-9_.:-]{0,252}", host):
        raise ValueError("请填写板端 IP 或主机名。")
    directory = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
    return directory / "TMF8829" / "deployed-hosts" / sha256(host.lower().encode()).hexdigest()


def trusted_record(host):
    record = deployed_host_record(host)
    if not record.is_file() and host == PREVIEW_HOST and PREVIEW_KNOWN_HOSTS.is_file():
        return PREVIEW_KNOWN_HOSTS
    return record


def ssh_options(host):
    """Noninteractive benchmark scripts only. Enrollment belongs to the GUI."""
    ssh = find_ssh()
    if ssh is None:
        raise FileNotFoundError("找不到 SSH 客户端。请启用 Windows 的 OpenSSH 客户端，或将已安装的 SSH 客户端加入 PATH。")
    record = trusted_record(host)
    if not record.is_file():
        raise ValueError("该地址还没有部署记录，请先点击「一键部署并预览」。")
    return [ssh, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5",
            "-o", "ServerAliveCountMax=2", "-o", "StrictHostKeyChecking=yes",
            "-o", "GlobalKnownHostsFile=none", "-o", "VerifyHostKeyDNS=no",
            "-o", "UpdateHostKeys=no", "-o", "ControlPath=none",
            "-o", f'UserKnownHostsFile="{record.as_posix()}"']


def bus_check(bus):
    device = BUS_DEVICES[bus]
    return f"test -c {device} || {{ echo 'ToF device missing: {device}' >&2; exit 1; }}; "


def preview_command(config, seconds=0, modules=VISION):
    from .camera import RECHECK, TOF_RECHECK

    config = validate_config(PREVIEW_CONFIG if config is None else config)
    bus = config["bus"]
    params = " ".join(str(config[field]) for field in MEASUREMENT_FIELDS)
    if modules != VISION:
        modules = v11_modules(modules, config)
    if modules & VISION != VISION:
        if not modules & VISION:
            raise ValueError("IMU 单测不启动图像进程。")
        rgb = "rgb" in modules
        guard = RECHECK if rgb else bus_check("spi") + TOF_RECHECK
        args = "rgb" if rgb else f"tof {mode_id(config)} {params}"
        return (guard + f"active={BOARD_RUNTIME}/active-version; "
                'read -r version < "$active" || { echo "请先一键部署"; exit 1; }; '
                'case "$version" in ""|*[!0-9a-f]*) exit 1;; esac; '
                f'runner={BOARD_RUNTIME}/"$version"/start_single.sh; '
                'test -r "$runner" || { echo "请先部署支持单测的新版工作台"; exit 1; }; '
                f'exec sh "$runner" {args}')
    board = (bus_check(bus) + RECHECK +
             f"active={BOARD_RUNTIME}/active-version; "
             'if [ -r "$active" ]; then read -r version < "$active"; '
             "case \"$version\" in ''|*[!0-9a-f]*) exit 1;; esac; "
             f'runner={BOARD_RUNTIME}/"$version"/start_ipc_parameters.sh; '
             f'elif [ {bus} = i2c ]; then runner=/root/rv1103_v132_iic_h265_test/start_ipc_parameters.sh; '
             "else echo 'Deploy the SPI preview from the workstation first' >&2; exit 1; fi; "
             'test -r "$runner" || { echo "Deploy the preview from the workstation first" >&2; exit 1; }; '
             f'exec sh "$runner" {seconds:d} {mode_id(config)} {config["accuracy"]} {params} {bus}')
    return board


def start_ssh(host=PREVIEW_HOST, seconds=0, stdout=subprocess.DEVNULL, stderr=None, config=None):
    board = preview_command(config, seconds)
    command = ssh_options(host) + ["-o", "ExitOnForwardFailure=yes", "-L", f"{LOCALHOST}:{RGB_PORT}:{LOCALHOST}:8840",
                               "-L", f"{LOCALHOST}:{TOF_PORT}:{LOCALHOST}:18861", "--", f"root@{host}", board]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr)


def tof_frames(host, port):
    with socket.create_connection((host, port), timeout=3) as sock, sock.makefile("rb") as stream:
        yield from tof_stream(stream)


def tof_stream(stream):
    while packet := stream.read(PACKET_SIZE):
        yield decode_packet(packet)


def receive(reader, port, stop, publish, on_error):
    while not stop.is_set():
        try:
            with closing(reader(LOCALHOST, port)) as frames:
                for frame in frames:
                    if stop.is_set():
                        return
                    publish(frame)
        except (ConnectionError, OSError, ValueError) as error:
            on_error(str(error))
        stop.wait(0.25)


class WorkstationPreview:
    def __init__(self, session, config, modules=VISION, *, observer=None):
        self.observer = observer
        self.config = dict(config)
        self.modules = modules
        self.readback = None
        self.session = session
        self.health = getattr(session, "health", None)
        self.failures = self.health.failures if self.health else {}
        self.recovering = False
        self.channel = self._launch() if modules & VISION else None
        self.started = time.monotonic()
        self.stopping = None
        self.stop = threading.Event()
        self.readers_done = threading.Event()
        self.last_error = ""
        self.rgb, self.tof = LatestValue(), LatestValue()
        self.status = None
        threading.Thread(target=self._watch, daemon=True).start()

    def _launch(self):
        with self.session.deadline(12):
            return self.session.command(preview_command(self.config, modules=self.modules))

    def _frames(self, host, port):
        reader = decode_stream if port == 8840 else tof_stream
        with self.session.open_stream(port) as channel, channel.makefile("rb") as stream:
            yield from reader(stream)

    def _run_visual(self):
        # A failed pair can be replaced by one single-sensor process. Readers
        # of the old sockets must never publish into the replacement stream.
        finished = self.readers_done = threading.Event()
        self.received_rgb = False
        self.startup = StartupLog()

        def publish_rgb(frame):
            self.received_rgb = True
            if observer := self.observer:
                observer("rgb", frame)
            self.rgb.publish(frame)

        def error(message):
            if not finished.is_set() and not self.last_error:
                self.last_error = message

        try:
            if self.stop.is_set():
                finished.set()
            for name, port, publish in (("rgb", 8840, publish_rgb), ("tof", 18861, self.publish_tof)):
                if name in self.modules and not finished.is_set():
                    threading.Thread(target=receive, args=(self._frames, port, finished, publish, error),
                                     daemon=True).start()
            self.read_errors()
            return self.channel.recv_exit_status()
        finally:
            finished.set()
            self.channel.close()

    def _recover(self, status):
        if not self.health or self.stop.is_set() or status in (0, 130, 143, -1):
            return False
        failure = self.startup.failure(self.session, self.modules, self.health.stamp,
                                       self.received_rgb, self.readback)
        if not failure or self.stop.is_set():
            return False
        key, detail = failure
        if self.modules == {key}:
            self.last_error = detail
            return False
        # Each recovery removes exactly one module. The IMU channel and its
        # sequence counters live on the session independently of both images.
        self.recovering = True
        self.modules = self.health.isolate(key, detail, self.modules)
        self.failures = self.health.failures
        self.last_error = ""
        self.readback = None
        self.rgb.clear()
        self.tof.clear()
        if key == "rgb":
            self.session.release_camera()
        else:
            self.session.release_port()
        if self.stop.is_set() or self.session.closing_app.is_set():
            return False
        self.channel = self._launch() if self.modules & VISION else None
        self.started = time.monotonic()
        self.recovering = False
        return True

    def _watch(self):
        try:
            while self.channel is not None:
                if self.stop.is_set():
                    self._send_eof(self.channel)
                status = self._run_visual()
                if not self._recover(status):
                    self.status = 0 if self.stop.is_set() and self.recovering else status
                    return
            imu = self.session.imu
            if self.stop.is_set():
                imu.stop.set()
            imu.done.wait()
            self.last_error = imu.error
            self.status = 1 if imu.error else 0
        except (OSError, EOFError, RuntimeError, ValueError) as error:
            self.last_error = str(error) or self.last_error
            self.status = -1
        except Exception as error:
            # Paramiko can fail while opening a replacement channel. Always
            # wake the GUI so it can release the original IMU/port leases.
            self.last_error = f"预览通道异常（{type(error).__name__}），请核对连接后重试。"
            self.status = -1
        finally:
            self.recovering = False
            self.stop.set()

    def publish_tof(self, frame):
        readback = self.readback
        if readback is None:
            return
        if ((frame["rows"], frame["cols"]) != MODES[self.config["resolution"]][2:]
                or frame["signal_present"] != (self.config["bus"] == "spi")):
            self.last_error = "ToF IPC 帧的尺寸或 signal 状态与当前模式不符"
            return
        actual = dict(self.config, **{key: readback[key] for key in MEASUREMENT_FIELDS})
        frame.update(sensor_id=readback["sensor_id"], config=actual, config_readback_verified=True,
                     source="RV1103 ToF IPC v5 / SSH", demo=False)
        if observer := self.observer:
            observer("tof", frame)
        self.tof.publish(frame)

    def read_errors(self):
        with self.channel.makefile("rb") as stream:
            for data in stream:
                message = data.decode("utf-8", errors="replace").strip()
                self.startup.observe(message)
                if message.startswith("TOF_READBACK "):
                    try:
                        _, driver_mode, payload = message.split(" ", 2)
                        readback = json.loads(payload)
                        if int(driver_mode) != mode_id(self.config) or readback["verified"] is not True:
                            raise ValueError("板端模式与请求不一致")
                        for key in (*MEASUREMENT_FIELDS, "sensor_id"):
                            readback[key]
                        self.readback = readback
                    except (KeyError, TypeError, ValueError) as error:
                        self.last_error = f"ToF 读回无效 · {error}"
                elif message and not message.startswith(("channel ", "RUN_", "RGB calibration", "TOF_LIFECYCLE")):
                    if "can't kill pid" not in message and "vviBuf->buf_size:" not in message:
                        self.last_error = re.sub(r"\x1b\[[\d;]*[a-zA-Z]", "", message)

    def request_stop(self):
        self.stop.set()
        self.readers_done.set()
        if self.stopping is None:
            self.stopping = time.monotonic()
            channel = self.channel
            if channel is None:
                self.session.imu.stop.set()
            elif self.status is None:
                threading.Thread(target=self._send_eof, args=(channel,), daemon=True).start()

    @staticmethod
    def _send_eof(channel):
        try:
            channel.shutdown_write()
        except (EOFError, OSError):
            channel.close()
