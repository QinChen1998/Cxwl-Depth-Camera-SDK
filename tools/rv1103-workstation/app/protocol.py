"""Shared network/configuration and distance contracts; no third-party dependencies."""
import json
import math
import struct
import http.client
import threading

MODES = {
    "8x8": (0, 2, 8, 8), "16x16": (5, 6, 16, 16),
    "32x32": (8, 9, 32, 32), "48x32": (11, 12, 32, 48),
}
DEFAULT_CONFIG = dict(resolution="16x16", accuracy="standard", bus="i2c",
                      iterations=600, short_iterations=100, threshold=6, period_ms=66)
HEADER = struct.Struct("<IHHIIQIHHBBHII")
MAX_ZONES = 1536


def validate_config(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULT_CONFIG):
        raise ValueError("配置字段不完整或包含未知字段")
    cfg = dict(value)
    if cfg["resolution"] not in MODES or cfg["accuracy"] not in ("standard", "high"):
        raise ValueError("不支持的分辨率或精度模式")
    if cfg["bus"] not in ("i2c", "spi"):
        raise ValueError("bus 必须为 i2c 或 spi")
    for name, low, high in (("iterations", 1, 65535), ("short_iterations", 1, 65535),
                            ("threshold", 4, 255), ("period_ms", 1, 32767)):
        if type(cfg[name]) is not int or not low <= cfg[name] <= high:
            raise ValueError("%s 范围为 %d..%d" % (name, low, high))
    return cfg


def mode_id(cfg):
    return MODES[cfg["resolution"]][cfg["accuracy"] == "high"]


def decode_packet(data):
    if len(data) not in (7918, 7922, 10995):
        raise ValueError("IPC 包长度错误: %d" % len(data))
    h = HEADER.unpack_from(data)
    magic, version, header_size, size, seq, ns, tick, rows, cols, peaks, unit, flags, warnings, drops = h
    if (magic != 0x39464D54 or (version, size) not in ((3, 7918), (4, 7922), (5, 10995))
            or size != len(data) or header_size != HEADER.size or unit != 0 or peaks != 1
            or (rows, cols) not in {(v[2], v[3]) for v in MODES.values()}):
        raise ValueError("IPC 帧头或版本不兼容")
    n = rows * cols
    mask_start = HEADER.size
    distance_start = mask_start + 192
    range_start = distance_start + MAX_ZONES * 2
    snr_start = range_start + MAX_ZONES * 2
    raw = struct.unpack_from("<%dH" % n, data, range_start)
    mask = [bool(data[mask_start + i // 8] & (1 << (i % 8))) for i in range(n)]
    snr = list(data[snr_start:snr_start + n])
    signal_present = version == 5 and data[10994] == 1
    if version == 5 and data[10994] not in (0, 1):
        raise ValueError("signal 可用标志无效")
    return dict(sequence=seq, monotonic_ns=ns, sensor_tick=tick, rows=rows, cols=cols,
                signal=list(struct.unpack_from("<%dH" % n, data, 7922)) if signal_present else None,
                signal_present=signal_present,
                flags=flags, warning_flags=warnings, dropped_frames=drops,
                distance_mm=[x / 4.0 for x in raw], range_uq2=list(raw),
                valid=mask, snr=snr, fov_correction=data[snr_start + MAX_ZONES],
                temperature=struct.unpack_from("b", data, snr_start + MAX_ZONES + 1)[0])


def usable(frame, threshold):
    # A populated peak is not sufficient if the aggregate frame is invalid or warns.
    good_frame = bool(frame["flags"] & 1) and frame["warning_flags"] == 0
    return [good_frame and v and s >= threshold and d > 0
            for v, s, d in zip(frame["valid"], frame["snr"], frame["distance_mm"])]


def config_signature(cfg):
    return json.dumps(validate_config(cfg), sort_keys=True, separators=(",", ":"))


class Client:
    def __init__(self, host, port=8859, token=""):
        self.base = "http://%s:%d" % (host, int(port))
        self.token = token
        self.session = None
        self._host, self._port = host, int(port)
        self._connection = None
        self._request_lock = threading.Lock()

    def request(self, path, payload=None, timeout=25):
        headers = {"Authorization": "Bearer " + self.token}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        # Direct board connection, never a system proxy. Serialize requests so
        # the persistent connection cannot mix control replies and frame data.
        with self._request_lock:
            for attempt in range(2):
                if self._connection is None:
                    self._connection = http.client.HTTPConnection(self._host, self._port, timeout=timeout)
                connection = self._connection
                connection.timeout = timeout
                if connection.sock:
                    connection.sock.settimeout(timeout)
                try:
                    connection.request("POST" if payload is not None else "GET", path, body=data, headers=headers)
                    response = connection.getresponse()
                    body = response.read()
                except (OSError, http.client.HTTPException):
                    connection.close()
                    self._connection = None
                    # A server can close an idle connection. Retry reads only;
                    # never replay a possibly committed start/apply/stop POST.
                    if payload is None and attempt == 0:
                        continue
                    raise
                result = json.loads(body)
                if response.status >= 400:
                    raise RuntimeError(result.get("error", "HTTP %d" % response.status))
                return result

    def start(self, cfg, takeover=False):
        reply = self.request("/start", {"config": cfg, "takeover": takeover})
        self.session = reply["session"]
        return reply

    def close(self):
        """Release transport only; stopping acquisition requires stop()."""
        with self._request_lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def __del__(self):
        connection = getattr(self, "_connection", None)
        if connection is not None:
            connection.close()

    def apply(self, cfg):
        return self.request("/apply", {"session": self.session, "config": cfg})

    def frame(self, after=-1):
        return self.request("/frame?session=%s&after=%d" % (self.session or "", after), timeout=5)

    def stop(self):
        if not self.session:
            return None
        try:
            result = self.request("/stop", {"session": self.session})
        except RuntimeError:
            status = self.request("/status")
            if status["active"] or status["paused_middleware"]:
                raise
            result = dict(stopped=True, middleware_restored=True, already_expired=True)
        self.session = None
        return result
