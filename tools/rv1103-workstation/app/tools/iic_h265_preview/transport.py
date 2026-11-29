"""SSH and stream readers shared by the workstation and preview benchmark."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time

from h265 import frames as rgb_frames
from latest_value import LatestValue
from protocol import DEFAULT_CONFIG, MODES, decode_packet, mode_id, validate_config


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
    if not host or any(c.isspace() for c in host):
        raise ValueError("请填写板端 IP 或主机名。")
    directory = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
    return directory / "TMF8829" / "deployed-hosts" / sha256(host.lower().encode()).hexdigest()


def ssh_options(host, *, enrollment_file=None):
    ssh = find_ssh()
    if ssh is None:
        raise FileNotFoundError("找不到 SSH 客户端。请启用 Windows 的 OpenSSH 客户端，或将已安装的 SSH 客户端加入 PATH。")
    record = enrollment_file or deployed_host_record(host)
    if enrollment_file is None and not record.is_file():
        if host != PREVIEW_HOST or not PREVIEW_KNOWN_HOSTS.is_file():
            raise ValueError("该地址还没有部署记录，请先点击「一键部署并预览」。")
        record = PREVIEW_KNOWN_HOSTS
    policy = "accept-new" if enrollment_file else "yes"
    return [ssh, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5",
            "-o", "ServerAliveCountMax=2", "-o", f"StrictHostKeyChecking={policy}",
            "-o", "GlobalKnownHostsFile=none", "-o", "VerifyHostKeyDNS=no",
            "-o", "UpdateHostKeys=no", "-o", "ControlPath=none",
            "-o", f'UserKnownHostsFile="{record.as_posix()}"']


def bus_check(bus):
    device = BUS_DEVICES[bus]
    return f"test -c {device} || {{ echo 'ToF device missing: {device}' >&2; exit 1; }}; "


def start_ssh(host=PREVIEW_HOST, seconds=0, stdout=subprocess.DEVNULL, stderr=None, config=None):
    config = validate_config(PREVIEW_CONFIG if config is None else config)
    bus = config["bus"]
    params = " ".join(str(config[field]) for field in MEASUREMENT_FIELDS)
    board = (bus_check(bus) +
             f"active={BOARD_RUNTIME}/active-version; "
             'if [ -r "$active" ]; then read -r version < "$active"; '
             "case \"$version\" in ''|*[!0-9a-f]*) exit 1;; esac; "
             f'runner={BOARD_RUNTIME}/"$version"/start_ipc_parameters.sh; '
             f'elif [ {bus} = i2c ]; then runner=/root/rv1103_v132_iic_h265_test/start_ipc_parameters.sh; '
             "else echo 'Deploy the SPI preview from the workstation first' >&2; exit 1; fi; "
             'test -r "$runner" || { echo "Deploy the preview from the workstation first" >&2; exit 1; }; '
             f'exec sh "$runner" {seconds:d} {mode_id(config)} {config["accuracy"]} {params} {bus}')
    command = ssh_options(host) + ["-o", "ExitOnForwardFailure=yes", "-L", f"{LOCALHOST}:{RGB_PORT}:{LOCALHOST}:8840",
                               "-L", f"{LOCALHOST}:{TOF_PORT}:{LOCALHOST}:18861", "--", f"root@{host}", board]
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr)


def tof_frames(host, port):
    with socket.create_connection((host, port), timeout=3) as sock, sock.makefile("rb") as stream:
        while True:
            packet = stream.read(PACKET_SIZE)
            if not packet:
                return
            frame = decode_packet(packet)
            yield frame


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
    def __init__(self, host, config):
        self.config = dict(config)
        self.readback = None
        self.process = start_ssh(host, stderr=subprocess.PIPE, config=self.config)
        self.started = time.monotonic()
        self.stopping = None
        self.stop = threading.Event()
        self.last_error = ""
        self.rgb, self.tof = LatestValue(), LatestValue()
        threading.Thread(target=self.read_errors, daemon=True).start()
        threading.Thread(target=receive, args=(rgb_frames, RGB_PORT, self.stop, self.rgb.publish, self.stream_error), daemon=True).start()
        threading.Thread(target=receive, args=(tof_frames, TOF_PORT, self.stop, self.publish_tof, self.stream_error), daemon=True).start()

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
        self.tof.publish(frame)

    def stream_error(self, message):
        if not self.last_error:
            self.last_error = message

    def read_errors(self):
        with self.process.stderr as stream:
            for data in stream:
                message = data.decode("utf-8", errors="replace").strip()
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
                elif message and not message.startswith("channel "):
                    self.last_error = message

    def request_stop(self):
        self.stop.set()
        if self.stopping is None:
            self.stopping = time.monotonic()
            self.process.stdin.close()
