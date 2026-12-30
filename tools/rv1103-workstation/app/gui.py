"""RV1103 sensor workstation, Tk/Pillow/PyAV."""
import argparse
import csv
from collections import deque
import json
import math
from pathlib import Path
import queue
import re
import statistics
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from calibration import Capture, corrected_distances, validate_calibration
from protocol import Client, DEFAULT_CONFIG, usable
from theme import COLORS, apply_theme
from h265 import frames as video_frames
from urllib.parse import urlsplit
from view_geometry import native_to_view, view_to_native, rotated_shape, rotate_image, rgb_size
from alignment import DEFAULTS as ALIGN_DEFAULTS, validate as validate_alignment, nearest_frame, edges, project
from installation import CURRENT as CURRENT_INSTALLATION, validate_profile
from latest_value import LatestValue
from rtsp_rgb import RtspWorker
from imu_panel import ImuPanel
from sensor_layout import SensorLayout
from tools.iic_h265_preview import ssh_credentials
from tools.iic_h265_preview.transport import VISION
from tools.iic_h265_preview import parallel_rate
from tri133.panel import TriPanel, TRI
from photon_preview import PhotonTool


IIC_PREVIEW = "IIC 双路预览（旧板）"
SPI_PREVIEW = "SPI 双路预览（旧板）"
SOC_V11 = "SoC V1.1"
MODULE_NAMES = {"tof": "ToF · SPI", "rgb": "RGB", "imu": "IMU · IIC"}
PREVIEW_MODES = {SOC_V11: "spi", IIC_PREVIEW: "i2c", SPI_PREVIEW: "spi"}
HTTP_CONTROL = "测距控制（HTTP）"
SSH_ACTIONS = {"verify": "仅验证登录", "deploy": "一键部署并预览", "preview": "连接所选模块",
               "rate": "帧率校验", "parallel_rate": "频率测试", "remove": "删除板端部署",
               "imu_remove": "删除 IMU 部署"}


def default_connection_mode(host, port):
    try:
        from tools.iic_h265_preview.transport import PREVIEW_HOST, deployed_host_record
        if port == "8859" and (host == PREVIEW_HOST or deployed_host_record(host).is_file()):
            return SOC_V11
    except (ImportError, ValueError):
        return HTTP_CONTROL
    return HTTP_CONTROL


class RgbWorker(threading.Thread):
    def __init__(self, network, output):
        super().__init__(daemon=True)
        self.network, self.output = network, output
        self.latest = queue.Queue(maxsize=1)
        self.start()

    def run(self):
        while self.network.running:
            client = self.network.client
            session = client.session if client else None
            if not session or not getattr(self.network, "rgb_available", False):
                time.sleep(0.1)
                continue
            try:
                stream = video_frames(urlsplit(client.base).hostname, self.network.rgb_port)
                try:
                    for frame in stream:
                        if not self.network.running or client.session != session:
                            break
                        frame["session"] = session
                        try:
                            self.latest.get_nowait()
                        except queue.Empty:
                            pass
                        self.latest.put_nowait(frame)
                finally:
                    stream.close()
            except Exception as error:
                if client.session == session:
                    self.output.put(("rgb_error", str(error)))
                time.sleep(1)


class NetworkWorker(threading.Thread):
    def __init__(self, output):
        super().__init__(daemon=True)
        self.commands = queue.Queue()
        self.latest = LatestValue()
        self.output = output
        self.client = None
        self.running = True
        self.after = -1
        self.rgb_available = False
        self.rgb_port = 8840

    def run(self):
        while self.running:
            try:
                name, args = self.commands.get(timeout=0.002 if self.client and self.client.session else 0.02)
            except queue.Empty:
                name, args = "poll", ()
            try:
                if name == "connect":
                    if self.client and self.client.session:
                        self.client.stop()
                    if self.client:
                        self.client.close()
                    self.client = Client(*args)
                    reply = self.client.request("/status")
                    self.rgb_available = reply["capabilities"].get("rgb_h265", False)
                    self.rgb_port = reply["capabilities"].get("rgb_port", 8840)
                elif name == "start":
                    self.latest.clear()
                    self.rgb_available = False
                    reply = self.client.start(*args)
                    self.rgb_available = reply.get("rgb_ready", False)
                    self.after = -1
                elif name == "apply":
                    self.latest.clear()
                    self.rgb_available = False
                    reply = self.client.apply(*args)
                    self.rgb_available = reply.get("rgb_ready", False)
                    self.after = -1
                elif name == "stop":
                    self.latest.clear()
                    reply = self.client.stop()
                    self.after = -1
                elif name == "disconnect":
                    self.latest.clear()
                    if self.client:
                        self.client.stop()
                        self.client.close()
                    self.client = None
                    reply = None
                elif name == "quit":
                    if self.client:
                        self.client.stop()
                        self.client.close()
                    self.running = False
                    reply = None
                elif name == "poll":
                    if self.client and self.client.session:
                        reply = self.client.frame(self.after)
                        if reply["frame"]:
                            self.after = reply["frame"]["monotonic_ns"]
                            if "server_monotonic_ns" in reply:
                                reply["frame"]["server_frame_age_ms"] = (reply["server_monotonic_ns"]-self.after)/1e6
                            # Acquisition replaces a snapshot; control events alone use FIFO.
                            self.latest.publish(reply["frame"])
                    continue
                else:
                    continue
                self.output.put((name, reply))
            except Exception as error:
                self.latest.clear()
                if name == "poll":
                    try:
                        status = self.client.request("/status", timeout=5)
                        stopped = not status["active"] and not status["paused_middleware"]
                        self.output.put(("interrupted", dict(stopped=stopped, reason=status.get("error") or str(error),
                                                              inactive=not status["active"],
                                                              restoring=bool(status["paused_middleware"]))))
                        if not status["active"]:
                            self.client.session = None
                    except Exception:
                        self.output.put(("error", (name, "连接异常，未确认采集已停止：" + str(error))))
                    time.sleep(0.5)
                else:
                    message = str(error)
                    if name == "connect":
                        if self.client:
                            self.client.close()
                            self.client = None
                        self.rgb_available = False
                        if isinstance(error, ConnectionRefusedError):
                            host, port, _ = args
                            message = (f"{host}:{port} 拒绝连接。请检查板端测距控制服务。"
                                       f"当前自研 RV1103 请使用「{SOC_V11}」。")
                    self.output.put(("error", (name, message)))


def color(value, low, high):
    t = max(0, min(1, (value - low) / max(high - low, 1)))
    # Blue -> cyan -> yellow -> red; invalid cells have a separate dark fill.
    stops = ((37, 78, 170), (20, 175, 200), (240, 211, 65), (216, 68, 47))
    k = min(2, int(t * 3))
    a = t * 3 - k
    rgb = [round(stops[k][i] * (1-a) + stops[k+1][i] * a) for i in range(3)]
    return "#%02x%02x%02x" % tuple(rgb)


def draw_sensor_failure(canvas, width, height, label, reason):
    narrow = height < 150 or width < 240
    canvas.create_text(width/2, height/2 - (0 if narrow else 25), text=label, fill="#ffbf69",
                       font=("Microsoft YaHei UI", 11 if narrow else 14, "bold"))
    if not narrow:
        canvas.create_text(width/2, height/2 + 21, text=reason, fill="#e0eafa", justify="center",
                           width=max(150, width - 32), font=("Microsoft YaHei UI", 10))


class Heatmap(tk.Canvas):
    def __init__(self, parent, select, label):
        super().__init__(parent, background=COLORS["plot"], highlightthickness=0)
        self.frame = None
        self.empty_message = "等待深度数据"
        self.empty_reason = ""
        self.values = None
        self.good = None
        self.label = label
        self.low, self.high = 0, 2000
        self.selected = 0
        self.bounds = None
        self.select = select
        self.cell_photo = None
        self.rotation = 0
        self.mirror_horizontal = False
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Map>", lambda e: self.draw())
        self.bind("<Button-1>", self.clicked)

    def clicked(self, event):
        if self.bounds and self.frame:
            x, y, cell = self.bounds
            col, row = int((event.x-x)//cell), int((event.y-y)//cell)
            rows, cols = rotated_shape(self.frame["rows"], self.frame["cols"], self.rotation)
            if (event.x >= x and event.y >= y and 0 <= col < cols and 0 <= row < rows):
                row, col = view_to_native(row, col, self.frame["rows"], self.frame["cols"], self.rotation, self.mirror_horizontal)
                self.select(row*self.frame["cols"] + col)

    def set_frame(self, frame, values, good, low, high, selected):
        self.frame, self.values, self.good = frame, values, good
        self.low, self.high, self.selected = low, high, selected
        self.draw()

    def draw(self):
        if not self.winfo_viewable():
            return
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if not self.frame:
            if self.empty_reason:
                draw_sensor_failure(self, w, h, self.empty_message, self.empty_reason)
                return
            self.create_text(w/2, h/2, text=self.empty_message, fill="#e0eafa", font=("Microsoft YaHei UI", 13, "bold"))
            if h > 125:
                self.create_text(w/2, h/2+31, text="ToF   ·   深度测量", fill="#839ab8", font=("Microsoft YaHei UI", 10))
            return
        native_rows, native_cols = self.frame["rows"], self.frame["cols"]
        rows, cols = rotated_shape(native_rows, native_cols, self.rotation)
        compact = h < 285 or w < 300
        cell = min((w-(14 if compact else 70))/cols, (h-(14 if compact else 112))/rows)
        if cell <= 0:
            return
        x, y = (w-cols*cell)/2, (h-rows*cell)/2 if compact else 43
        self.bounds = (x, y, cell)
        if not compact:
            self.create_text(20, 21, anchor="w", text=self.label, fill="#d5e6f8", font=("Microsoft YaHei UI", 10))
            self.create_text(w-20, 21, anchor="e", text="%d × %d  /  LIVE" % (cols, rows), fill="#7897bd", font=("Segoe UI", 9))
        from PIL import Image, ImageTk
        pixels = []
        for i, value in enumerate(self.values):
            fill = color(value, self.low, self.high) if self.good[i] and value is not None else "#283447"
            pixels.append(tuple(int(fill[j:j+2], 16) for j in (1, 3, 5)))
        grid = Image.new("RGB", (native_cols, native_rows))
        grid.putdata(pixels)
        grid = rotate_image(grid, self.rotation, self.mirror_horizontal)
        grid = grid.resize((max(1, round(cols*cell)), max(1, round(rows*cell))), Image.Resampling.NEAREST)
        self.cell_photo = ImageTk.PhotoImage(grid)
        self.create_image(x, y, anchor="nw", image=self.cell_photo)
        # Rasterize zone colors once instead of thousands of Tcl rectangle calls per frame.
        for r in range(rows+1):
            self.create_line(x, y+r*cell, x+cols*cell, y+r*cell, fill="#172337")
        for c in range(cols+1):
            self.create_line(x+c*cell, y, x+c*cell, y+rows*cell, fill="#172337")
        for r in range(rows):
            for c in range(cols):
                nr, nc = view_to_native(r, c, native_rows, native_cols, self.rotation, self.mirror_horizontal)
                i = nr*native_cols+nc
                value = self.values[i]
                good = self.good[i] and value is not None
                if cols <= 16 and cell >= 23 and good:
                    self.create_text(x+(c+0.5)*cell, y+(r+0.5)*cell, text="%.0f" % value,
                                     fill="white", font=("Segoe UI", max(7, int(cell/4))))
        i = min(self.selected, rows*cols-1)
        r, c = divmod(i, native_cols)
        r, c = native_to_view(r, c, native_rows, native_cols, self.rotation, self.mirror_horizontal)
        self.create_rectangle(x+c*cell, y+r*cell, x+(c+1)*cell, y+(r+1)*cell, outline="white", width=2)
        if compact:
            return
        bar_width = min(240, w-90)
        bar_x, bar_y = (w-bar_width)/2, y+rows*cell+16
        for step in range(80):
            value = self.low+(self.high-self.low)*step/79
            self.create_rectangle(bar_x+step*bar_width/80, bar_y, bar_x+(step+1)*bar_width/80, bar_y+5,
                                  fill=color(value, self.low, self.high), outline="")
        self.create_text(w/2, bar_y+23, text="%.1f → %.1f   ·   深灰为无效 / 未校正区域" % (self.low, self.high),
                         fill="#9bb2ca", font=("Microsoft YaHei UI", 9))


class RateResults(ttk.Frame):
    """Display the board's per-profile verdicts from the streamed test report."""

    def __init__(self, parent):
        super().__init__(parent)
        self.cards = {}
        self.headings = {}
        self.states = {}
        for index, (hz, heading) in enumerate(((0, "帧率校验"), (15, "48×32  ·  15 Hz"), (30, "16×16  ·  30 Hz"))):
            self.columnconfigure(index, weight=1, uniform="profile")
            card = ttk.Frame(self, style="Card.TFrame", padding=(12, 5))
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 6, 0))
            caption = ttk.Label(card, text=heading, style="MetricCaption.TLabel")
            caption.pack(anchor="w")
            self.headings[hz] = caption, heading
            verdict = ttk.Label(card, style="Card.TLabel", font=("Microsoft YaHei UI", 14, "bold"))
            verdict.pack(anchor="w")
            detail = ttk.Label(card, style="Card.TLabel", justify="left")
            detail.pack(anchor="w")
            self.cards[hz] = verdict, detail

    def show_status(self, hz, state, detail=None):
        self.states[hz] = state
        color = {"通过": "success", "未通过": "danger", "未完成": "danger",
                 "测试中": "accent"}.get(state, "muted")
        verdict, description = self.cards[hz]
        verdict.configure(text=state, foreground=COLORS[color])
        if detail is not None:
            description.configure(text=detail)

    def begin(self, bus, host):
        for caption, heading in self.headings.values():
            caption.configure(text=heading)
        self.current_hz = None
        self.show_status(0, "测试中", f"{bus}   {host}   {time.strftime('%H:%M:%S')}")
        for hz in (15, 30):
            self.show_status(hz, "等待测试", "")


    def board_line(self, line):
        stage = re.fullmatch(r"(?:IIC|SPI) (15|30)Hz 测试中…", line)
        if stage:
            self.current_hz = int(stage[1])
            self.show_status(self.current_hz, "测试中", "正在采集配对帧")
            return
        if line.startswith("采集异常") and self.current_hz and self.states[self.current_hz] == "通过":
            self.show_status(self.current_hz, "未完成")
            return
        result = re.fullmatch(r"(IIC|SPI) (15|30)Hz \| ToF ([\d.]+) \| RGB ([\d.]+) fps \| "
                              r"(\d+)组 \| 跳变 (\d+) \| 告警 (\d+) \| (通过|未通过)", line)
        if result:
            bus, hz, tof, rgb, pairs, gaps, warnings, verdict = result.groups()
            self.show_status(int(hz), verdict, f"ToF {tof} Hz   ·   RGB 配对 {rgb} Hz\n"
                             f"配对 {pairs} 帧   ·   序号跳变 {gaps} 次   ·   告警 {warnings} 次")
            return (f"{bus} {hz} Hz · ToF {tof} Hz · RGB 配对 {rgb} Hz · 配对 {pairs} 帧"
                    f" · 跳变 {gaps} 次 · 告警 {warnings} 次 · {verdict}")

    def finish(self, error):
        for hz in (15, 30):
            if self.states[hz] == "测试中":
                self.show_status(hz, "未完成", "未收到本档结果")
            elif self.states[hz] == "等待测试":
                self.show_status(hz, "未执行" if error else "未完成", "")
        if "未通过" in (self.states[15], self.states[30]):
            overall = "未通过"
        elif error or any(self.states[hz] != "通过" for hz in (15, 30)):
            overall = "未完成"
        else:
            overall = "通过"
        self.show_status(0, overall)


class App:
    def __init__(self, root, settings=None):
        self.root = root
        self.settings = settings or {}
        root.title("RV1103 · RGB + ToF + IMU 传感器工作台")
        root.geometry(f"{min(1680, root.winfo_screenwidth()-60)}x{min(980, root.winfo_screenheight()-100)}")
        root.minsize(780, 530)
        root.resizable(True, True)
        self.dpi = max(1, float(root.tk.call("tk", "scaling")) * .75)
        self.sidebar_preference = None
        self.tof_size = self.rgb_size_class = None
        self.style = apply_theme(root)
        self.output = queue.Queue()
        self.worker = NetworkWorker(self.output)
        self.worker.start()
        self.rgb_worker = RgbWorker(self.worker, self.output)
        self.rtsp_worker = RtspWorker(self.rgb_worker.latest, self.output)
        self.rgb_last = None
        self.rgb_arrivals = []
        self.rgb_presented_times = deque(maxlen=2000)
        self.rgb_photo = None
        self.active = self.connected = self.busy = False
        self.last = self.capture = self.completed = self.calibration = self.reference = None
        self.reference_shape = None
        self.selected = 0
        self.history = []
        self.last_arrival = 0
        self.last_ns = None
        self.warning_notified = False
        self.demo = False
        self.report_cache = None
        self.calibration_source = None
        self.frame_intervals = []
        self.temperature_warning_c = float(self.settings.get("temperature_warning_c", 80))
        self.stop_reason = None
        self.iic_preview = None
        self.iic_next_config = None
        self.ssh_action = None
        self.ssh_closing = threading.Event()
        self.parallel_cancel = threading.Event()
        self.rate_job = None
        self.rate_autostop = False
        self.rate_errors = {}
        self.auto_port = tk.BooleanVar(root, True)
        self.auto_camera = tk.BooleanVar(root, True)
        self.restore_warnings = []
        self.close_after_preview = False
        self._build()
        self.root.after(5, self._drain)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build(self):
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)
        heading = self.heading = ttk.Frame(outer)
        heading.pack(fill="x")
        self.workstation_name = ttk.Label(heading, text="RV1103", style="Title.TLabel")
        self.workstation_name.pack(side="left")
        self.brand = ttk.Label(heading, text="  /  传感器工作台", style="Muted.TLabel")
        self.brand.pack(side="left", padx=(8, 18))
        self.style.configure("Pane.TButton", padding=(4, 3), font=("Microsoft YaHei UI", 9))
        self.style.configure("Layout.TButton", padding=(7, 5), width=0, font=("Microsoft YaHei UI", 9))
        self.style.configure("Layout.TMenubutton", padding=(7, 5), font=("Microsoft YaHei UI", 9))
        self.style.configure("Map.TNotebook.Tab", padding=(8, 5), font=("Microsoft YaHei UI", 9))
        self.style.configure("TNotebook.Tab", padding=(8, 5))
        self.style.configure("TButton", padding=(9, 6), width=0)
        self.style.configure("TCombobox", padding=(6, 4))
        self.style.configure("TEntry", padding=(6, 5))
        self.style.configure("MetricValue.TLabel", font=("Segoe UI", 17, "bold"))
        self.module_bar = ttk.Frame(heading)
        self.module_vars, self.module_checks = {}, {}
        self.style.configure("Module.TCheckbutton", padding=(11, 6), font=("Microsoft YaHei UI", 10, "bold"))
        self.style.map("Module.TCheckbutton", background=[("selected", "#deebff"), ("!selected", "#ffffff")],
                       foreground=[("selected", "#145ab8"), ("!selected", "#65768c")])
        for key, name in MODULE_NAMES.items():
            # The current two-sensor board has no IMU. IIC3 is opt-in.
            var = self.module_vars[key] = tk.BooleanVar(value=key in VISION)
            toggle = ttk.Checkbutton(self.module_bar, text=name, variable=var, style="Module.TCheckbutton",
                                     command=lambda k=key: self.select_modules(k))
            self.module_checks[key] = toggle
            toggle.pack(side="left", padx=2)
        self.select_all = ttk.Button(self.module_bar, text="全选", width=5, command=lambda: self.select_modules("all"))
        self.select_all.pack(side="left", padx=4)
        self.phase = tk.StringVar(value="●  未连接")
        self.phase_label = ttk.Label(heading, textvariable=self.phase, style="Badge.TLabel")
        self.phase_label.pack(side="right")
        self.last_layout = None
        shell = outer
        pages = outer = ttk.Frame(shell)
        pages.pack(fill="both", expand=True)
        self.state = tk.StringVar(value="未连接 · 原始距离单位 mm · 单目标回波")
        self.state_label = ttk.Label(outer, textvariable=self.state, style="Muted.TLabel")
        self.notice = tk.StringVar(value="告警帧保持实时显示，但不参与精度统计或偏移校正。")
        self.notice_label = ttk.Label(outer, textvariable=self.notice, foreground="#b66d19", wraplength=1300)
        self.notice.trace_add("write", self.layout_notice)
        connection = self.connection = ttk.Frame(outer, style="Card.TFrame", padding=(8, 6))
        connection.pack(fill="x")
        self.frequency_bar = ttk.Frame(outer)
        self.frequency_text = tk.StringVar()
        self.frequency_label = ttk.Label(self.frequency_bar, textvariable=self.frequency_text,
                                         font=("Microsoft YaHei UI", 10, "bold"))
        self.frequency_label.pack(side="left", padx=(3, 10))
        self.frequency_time = tk.StringVar()
        ttk.Label(self.frequency_bar, textvariable=self.frequency_time, style="Muted.TLabel").pack(side="right")
        self.frequency_progress = ttk.Progressbar(self.frequency_bar, maximum=parallel_rate.SECONDS)
        self.frequency_progress.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.state_label.pack(anchor="w", pady=(2, 1))
        self.layout_notice()
        self.host = tk.StringVar(value=self.settings.get("host", "172.32.0.93"))
        self.port = tk.StringVar(value=str(self.settings.get("port", 8859)))
        self.token = tk.StringVar(value=self.settings.get("token", ""))
        profile = self.settings.get("profile")
        aliases = {"IIC 双路预览": IIC_PREVIEW, "SPI 双路预览": SPI_PREVIEW}
        profile = aliases.get(profile, profile)
        if profile not in (TRI, *PREVIEW_MODES, HTTP_CONTROL):
            profile = default_connection_mode(self.host.get(), self.port.get())
        self.connection_mode = tk.StringVar(value=profile)
        self.mode_widget = ttk.Combobox(connection, values=(TRI, *PREVIEW_MODES, HTTP_CONTROL),
                                        textvariable=self.connection_mode, state="readonly", width=19)
        self.mode_widget.pack(side="left", padx=(0, 12))
        self.mode_widget.bind("<<ComboboxSelected>>", lambda _: self._buttons())
        self.ip_label = ttk.Label(connection, text="IP", style="Card.TLabel")
        self.ip_label.pack(side="left", padx=(0, 5))
        self.host_entry = ttk.Entry(connection, textvariable=self.host, width=15)
        self.host_entry.pack(side="left", padx=(0, 12))
        self.actions = actions = ttk.Frame(connection, style="Card.TFrame")
        actions.pack(side="left")
        inputs = self.connection_inputs = ttk.Frame(actions, style="Card.TFrame")
        inputs.pack(side="left")
        self.http_fields = ttk.Frame(inputs, style="Card.TFrame")
        self.http_inputs = []
        for label, var, width, show in (("端口", self.port, 7, ""), ("访问令牌", self.token, 20, "*")):
            ttk.Label(self.http_fields, text=label, style="Card.TLabel").pack(side="left", padx=(0, 5))
            entry = ttk.Entry(self.http_fields, textvariable=var, width=width, show=show)
            entry.pack(side="left", padx=(0, 12))
            self.http_inputs.append(entry)
        self.verify_btn = ttk.Button(inputs, text=SSH_ACTIONS["verify"], command=self.verify_login)
        self.forget_btn = ttk.Button(inputs, text="忘记密码", command=self.forget_password)
        self.connect_btn = ttk.Button(actions, text="连接设备", command=self.connect)
        self.connect_btn.pack(side="left")
        self.deploy_preview_btn = ttk.Button(actions, text="一键部署并预览", command=self.deploy_preview)
        self.deploy_preview_btn.pack(side="left", padx=(8, 0))
        self.parallel_btn = ttk.Button(actions, command=self.start_parallel, style="Primary.TButton", text="频率测试")
        self.disconnect_btn = ttk.Button(actions, text="断开并恢复", command=lambda: self.command("disconnect"))
        self.disconnect_btn.pack(side="left", padx=8)
        self.remove_preview_btn = ttk.Button(actions, text="删除板端部署", command=self.remove_preview)
        self.remove_preview_btn.pack(side="left")
        self.solo_camera_toggle = ttk.Checkbutton(heading, text="接管 rkipc 并清理遗留视频缓冲", variable=self.auto_camera)
        summary_area = self.summary_area = ttk.Frame(outer)
        summary_area.pack(fill="x", pady=(12, 4))
        summary_area.columnconfigure(0, weight=1)
        metrics = ttk.Frame(summary_area)
        metrics.grid(row=0, column=0, sticky="ew")
        self.metrics = {}
        for index, (key, label, initial) in enumerate((
                ("resolution", "采集分辨率", "—"), ("fps", "接收帧率 · FPS", "—"),
                ("quality", "可用区域 · %", "—"), ("distance", "所选区域距离 · mm", "—"),
                ("temperature", "模块温度 · °C", "—"))):
            metrics.columnconfigure(index, weight=1, uniform="metric")
            card = ttk.Frame(metrics, style="Card.TFrame", padding=(12, 5))
            card.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else 5, 0 if index == 4 else 5))
            ttk.Label(card, text=label, style="MetricCaption.TLabel").pack(anchor="w")
            self.metrics[key] = tk.StringVar(value=initial)
            ttk.Label(card, textvariable=self.metrics[key], style="MetricValue.TLabel").pack(anchor="w", pady=(1, 0))
        body = self.body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(6, 1))
        self.side_box = ttk.Frame(body)
        self.side_canvas = tk.Canvas(self.side_box, bg=COLORS["background"], bd=0, highlightthickness=0, width=325)
        self.side_scroll = ttk.Scrollbar(self.side_box, orient="vertical", command=self.side_canvas.yview)
        self.side_canvas.configure(yscrollcommand=self.side_scroll.set)
        self.side_canvas.pack(side="left", fill="both", expand=True)
        sidebar = ttk.Notebook(self.side_canvas, width=310)
        self.sidebar = sidebar
        self.tof_pairs = deque(maxlen=30)
        self.alignment_context = None
        self.alignment_enabled = tk.BooleanVar(value=False)
        self.alignment_vars = {k: tk.StringVar(value=str(v)) for k,v in ALIGN_DEFAULTS.items()}
        self.alignment_status = tk.StringVar(value="对齐未启用")
        self.alignment_drag = None
        self.side_item = self.side_canvas.create_window(0, 0, window=sidebar, anchor="nw")
        self.side_canvas.bind("<Configure>", self.size_sidebar)
        sidebar.bind("<Configure>", self.size_sidebar, add="+")
        control_page, test_page = ttk.Frame(sidebar), ttk.Frame(sidebar)
        sidebar.add(control_page, text="采集参数")
        sidebar.add(test_page, text="测试与校正")
        self.rate_results = RateResults(summary_area)
        def select_summary(_event):
            if self.rate_results.states and sidebar.select() == str(test_page):
                metrics.grid_remove()
                self.rate_results.grid(row=0, column=0, sticky="ew")
            else:
                self.rate_results.grid_remove()
                metrics.grid()
        sidebar.bind("<<NotebookTabChanged>>", select_summary, add="+")
        self.test_page = test_page
        installation_page = ttk.Frame(sidebar, padding=12)
        sidebar.add(installation_page, text="安装配置")
        self.installation_name = tk.StringVar(value="自定义安装")
        ttk.Label(installation_page, text="安装配置名称").pack(anchor="w", pady=6)
        ttk.Entry(installation_page, textvariable=self.installation_name, width=26).pack(anchor="w")
        ttk.Button(installation_page, text="应用当前安装：ToF 180° / RGB 90°",
                   command=self.apply_installation).pack(fill="x", pady=12)
        ttk.Label(installation_page, text="预设：ToF 左右镜像开启。\n应用预设会重置空间对齐参数；不改变采集参数。\n自定义方向可在两侧画面顶部设置。", wraplength=270).pack(anchor="w")
        ttk.Button(installation_page, text="保存安装与对齐配置", command=lambda:self.alignment_file(False)).pack(fill="x", pady=(16,4))
        ttk.Button(installation_page, text="加载安装与对齐配置", command=lambda:self.alignment_file(True)).pack(fill="x", pady=4)
        ttk.Label(installation_page, text="加载会恢复旋转、镜像与缩放平移参数。\n保存/加载前请启动两路采集，以核对模块和分辨率。\n安装方向与时间配对独立；不补偿时间延迟。", wraplength=270).pack(anchor="w", pady=12)
        alignment_page = ttk.Frame(sidebar, padding=12)
        sidebar.add(alignment_page, text="实时对齐")
        self.photon = PhotonTool(self,alignment_page)
        ttk.Checkbutton(alignment_page, text="叠加 ToF 深度边缘", variable=self.alignment_enabled,
                        command=self.draw_rgb).pack(anchor="w", pady=8)
        ttk.Label(alignment_page,textvariable=self.alignment_status,wraplength=275).pack(anchor="w",pady=(0,4))
        for key, label, step in (("scale_x", "横向缩放", .01), ("scale_y", "纵向缩放", .01),
                                 ("offset_x", "水平平移 / RGB宽度 %", .1),
                                 ("offset_y", "垂直平移 / RGB高度 %", .1),
                                 ("angle", "微调顺时针角度 / °", .1),
                                 ("opacity", "线条透明度（近似）", .1),
                                 ("edge_mm", "深度突变门限 / mm", 10)):
            ttk.Label(alignment_page, text=label).pack(anchor="w", pady=(8, 2))
            from alignment import LIMITS
            field = ttk.Spinbox(alignment_page, textvariable=self.alignment_vars[key],
                                from_=LIMITS[key][0], to=LIMITS[key][1], increment=step,
                                command=self.draw_rgb, width=22)
            field.pack(anchor="w")
            field.bind("<Return>", lambda e: self.draw_rgb())
            field.bind("<FocusOut>", lambda e: self.draw_rgb())
        ttk.Button(alignment_page, text="重置对齐", command=self.reset_alignment).pack(fill="x", pady=(12,4))
        ttk.Button(alignment_page, text="保存安装与对齐 JSON", command=lambda:self.alignment_file(False)).pack(fill="x", pady=4)
        ttk.Button(alignment_page, text="加载安装与对齐 JSON", command=lambda:self.alignment_file(True)).pack(fill="x", pady=4)
        ttk.Label(alignment_page, text="青框为估算重叠范围，黄色为光强轮廓，绿色为深度突变。\nShift＋左键拖动平移叠加层。\n请先统一旋转与镜像。二维对齐仅适用于相近距离。", wraplength=270).pack(anchor="w",pady=6)
        control = ttk.LabelFrame(control_page, text="测量参数（写入并读回）", padding=10)
        control.pack(fill="x")
        self.vars = {}
        self.parameter_widgets = []
        options = {"resolution": ("分辨率", ["8x8", "16x16", "32x32", "48x32"]),
                   "accuracy": ("精度模式", ["standard", "high"]), "bus": ("通信总线", ["i2c", "spi"])}
        for row, (key, (label, choices)) in enumerate(options.items()):
            ttk.Label(control, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=4)
            initial = "48x32" if key == "resolution" and self.connection_mode.get() in PREVIEW_MODES else DEFAULT_CONFIG[key]
            self.vars[key] = tk.StringVar(value=initial)
            widget = ttk.Combobox(control, textvariable=self.vars[key], values=choices, state="readonly", width=16)
            widget.grid(row=row, column=1, sticky="ew")
            self.parameter_widgets.append(widget)
            if key == "bus":
                self.bus_widget = widget
        for row, (key, label) in enumerate((("iterations", "积分次数 [k]"),
                                            ("short_iterations", "短积分次数 [k]"),
                                            ("threshold", "置信度阈值"), ("period_ms", "周期 [ms]")), 3):
            self.vars[key] = tk.StringVar(value=str(DEFAULT_CONFIG[key]))
            ttk.Label(control, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=4)
            widget = ttk.Entry(control, textvariable=self.vars[key], width=18)
            widget.grid(row=row, column=1, sticky="ew")
            self.parameter_widgets.append(widget)
        self.bus_note = tk.StringVar(value="先连接以读取板端接口能力")
        self.bus_label = ttk.Label(control, textvariable=self.bus_note, wraplength=280, style="Card.TLabel")
        self.bus_label.grid(row=7, columnspan=2, sticky="w", pady=6)
        self.preview_options = ttk.Frame(control)
        self.preview_options.grid(row=7, columnspan=2, sticky="w", pady=4)
        self.port_toggle = ttk.Checkbutton(self.preview_options, variable=self.auto_port)
        self.port_toggle.pack(anchor="w")
        self.camera_toggle = ttk.Checkbutton(self.preview_options, variable=self.auto_camera,
                                             text="临时接管 rkipc（中断原 RTSP）")
        self.camera_toggle.pack(anchor="w")
        self.start_btn = ttk.Button(control, text="开始测量（空闲模块）", style="Success.TButton", command=lambda: self.start(False))
        self.start_btn.grid(row=8, columnspan=2, sticky="ew", pady=3)
        self.takeover_btn = ttk.Button(control, text="接管 ToF（暂停中间件）", command=lambda: self.start(True))
        self.takeover_btn.grid(row=9, columnspan=2, sticky="ew", pady=3)
        self.apply_btn = ttk.Button(control, text="应用参数 / 切换模式", style="Primary.TButton", command=self.apply)
        self.apply_btn.grid(row=10, columnspan=2, sticky="ew", pady=3)
        self.stop_btn = ttk.Button(control, text="停止测试并恢复中间件", style="Danger.TButton", command=lambda: self.command("stop"))
        self.stop_btn.grid(row=11, columnspan=2, sticky="ew", pady=3)
        self.readback_text = tk.StringVar(value="尚未读回")
        ttk.Label(control, textvariable=self.readback_text, wraplength=285, foreground=COLORS["success"], style="Card.TLabel").grid(
            row=12, columnspan=2, sticky="w", pady=5)
        self.rate_check_btn = ttk.Button(test_page, command=self.start_rate_check)
        self.rate_check_btn.pack(fill="x", pady=(8, 0))
        test = ttk.LabelFrame(test_page, text="距离测试 / 偏移校正", padding=10)
        test.pack(fill="x", pady=8)
        self.distance = tk.StringVar(value="500")
        self.samples = tk.StringVar(value="100")
        self.max_std = tk.StringVar(value="10")
        self.min_valid = tk.StringVar(value="90")
        for row, (label, var) in enumerate((("真实距离 [mm]", self.distance), ("采样帧数", self.samples),
                                             ("校正有效率 ≥ [%]", self.min_valid), ("校正标准差 ≤ [mm]", self.max_std))):
            ttk.Label(test, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(test, textvariable=var, width=12).grid(row=row, column=1)
        self.geometry = tk.StringVar(value="中心 2×2（近轴近似）")
        ttk.Combobox(test, values=["中心 2×2（近轴近似）", "导入参考距离矩阵"], textvariable=self.geometry,
                     state="readonly", width=26).grid(row=4, columnspan=2, pady=5)
        ttk.Button(test, text="导入全区域参考矩阵 CSV", command=self.load_reference).grid(row=5, columnspan=2, sticky="ew")
        self.reference_note = tk.StringVar(value="近轴测试含几何近似；高精度/全区域校正须导入参考斜距矩阵")
        ttk.Label(test, textvariable=self.reference_note, wraplength=285, style="Card.TLabel").grid(row=6, columnspan=2, pady=4, sticky="w")
        self.capture_btn = ttk.Button(test, text="开始采样（使用原始数据）", style="Primary.TButton", command=self.begin_capture)
        self.capture_btn.grid(row=7, columnspan=2, sticky="ew", pady=3)
        self.cancel_btn = ttk.Button(test, text="取消采样", command=self.cancel_capture)
        self.cancel_btn.grid(row=8, columnspan=2, sticky="ew", pady=3)
        self.progress = ttk.Progressbar(test, length=260)
        self.progress.grid(row=9, columnspan=2, sticky="ew", pady=5)
        self.build_btn = ttk.Button(test, text="由已完成采样生成校正表", style="Success.TButton", command=self.build_calibration)
        self.build_btn.grid(row=10, columnspan=2, sticky="ew", pady=3)
        ttk.Button(test, text="加载校正表", command=self.load_calibration).grid(row=11, column=0, sticky="ew")
        ttk.Button(test, text="保存校正表", command=self.save_calibration).grid(row=11, column=1, sticky="ew")
        self.use_calibration = tk.BooleanVar(value=False)
        ttk.Checkbutton(test, text="显示 / 导出时应用软件校正", variable=self.use_calibration,
                        command=self.toggle_calibration).grid(row=12, columnspan=2, sticky="w", pady=4)
        self.deck = ttk.Frame(body)
        self.deck.pack(side="left", fill="both", expand=True)
        self.layout = SensorLayout(self.deck, heading, self.update_workspace)
        self.params_btn = ttk.Button(self.layout.controls, text="参数", style="Layout.TButton",
                                     command=self.toggle_sidebar)
        self.params_btn.pack(side="left", padx=(3, 0))
        right = self.tof_panel = ttk.Frame(self.layout.windows["tof"])
        right.pack(fill="both", expand=True)
        rgb_panel = self.rgb_panel = ttk.Frame(self.layout.windows["rgb"], style="Card.TFrame", padding=(6, 3))
        rgb_panel.pack(fill="both", expand=True)
        self.rgb_title = ttk.Label(rgb_panel, text="RGB / 硬件 H.265 · 2304 × 1296 · 15 Hz", style="Card.TLabel")
        self.rgb_status = tk.StringVar(value="等待采集 · 目标 15 Hz")
        rtsp_tools = self.rtsp_tools = ttk.Frame(rgb_panel)
        rtsp_tools.pack(fill="x")
        self.rtsp_url = tk.StringVar(value="rtsp://%s:554/live/0" % self.settings.get("host","172.32.0.93"))
        ttk.Entry(rtsp_tools,textvariable=self.rtsp_url,width=36).pack(side="left",fill="x",expand=True)
        self.rtsp_start_btn = ttk.Button(rtsp_tools,text="启动 RGB",command=self.start_rtsp_rgb)
        self.rtsp_start_btn.pack(side="left")
        self.rtsp_stop_btn = ttk.Button(rtsp_tools,text="停止 RGB",command=self.stop_rtsp_rgb)
        self.rtsp_stop_btn.pack(side="left")
        self.sync_start_btn = ttk.Button(rtsp_tools,text="同步采集／重新标定",command=self.open_sync_startup)
        self.sync_start_btn.pack(side="left")
        self.rgb_status_label = ttk.Label(rgb_panel, textvariable=self.rgb_status, wraplength=550, style="Card.TLabel")
        self.rgb_status_label.pack(anchor="w", pady=4)
        rgb_tools = self.rgb_tools = ttk.Frame(rgb_panel, style="Card.TFrame")
        rgb_tools.pack(fill="x")
        self.rgb_zoom = tk.StringVar(value="适应窗口")
        zoom = ttk.Combobox(rgb_tools, textvariable=self.rgb_zoom, values=["适应窗口", "1:2", "1:1", "2:1"], state="readonly", width=10)
        zoom.pack(side="left")
        zoom.bind("<<ComboboxSelected>>", lambda e: self.reset_rgb_view())
        self.rgb_rotation = tk.StringVar(value="0°")
        ttk.Label(rgb_tools, text="旋转", style="Card.TLabel").pack(side="left", padx=(6, 0))
        rotate = ttk.Combobox(rgb_tools, textvariable=self.rgb_rotation, values=["0°", "90°", "180°", "270°"], state="readonly", width=6)
        rotate.pack(side="left", padx=6)
        rotate.bind("<<ComboboxSelected>>", lambda e: self.reset_rgb_view())
        self.iic_preview_btn = ttk.Button(rgb_tools, text="双路预览（IIC）", command=self.toggle_iic_preview)
        self.iic_preview_btn.pack(side="left", padx=6)
        self.png_btn = ttk.Button(rgb_tools, text="保存原图 PNG", style="Layout.TButton", command=self.save_rgb)
        self.png_btn.pack(side="left")
        canvas_box = ttk.Frame(rgb_panel)
        canvas_box.pack(fill="both", expand=True, pady=(4, 2))
        self.rgb_stage = canvas_box
        self.rgb_canvas = tk.Canvas(canvas_box, background=COLORS["plot"], highlightthickness=0, borderwidth=0)
        self.rgb_scroll_x = ttk.Scrollbar(canvas_box, orient="horizontal", command=self.rgb_canvas.xview)
        self.rgb_scroll_y = ttk.Scrollbar(canvas_box, orient="vertical", command=self.rgb_canvas.yview)
        self.rgb_canvas.configure(xscrollcommand=self.rgb_scroll_x.set, yscrollcommand=self.rgb_scroll_y.set)
        canvas_box.bind("<Configure>", lambda e: self.draw_rgb())
        canvas_box.bind("<Map>", lambda e: self.draw_rgb())
        self.rgb_canvas.bind("<ButtonPress-1>", self.rgb_drag_start)
        self.rgb_canvas.bind("<B1-Motion>", self.rgb_drag_move)
        self.rgb_canvas.bind("<ButtonRelease-1>", lambda e: self.rgb_canvas.configure(cursor=""))
        self.rgb_help = ttk.Label(rgb_panel, text="全分辨率 H.265 解码图。旋转只改变显示，PNG 保持原图。\n1:2＝半尺寸，1:1＝原尺寸；按住左键拖动查看。\n适应模式的图像窗口随画面比例变化，不拉伸、不裁切。", style="Card.TLabel", wraplength=540)
        tof_tools = self.tof_tools = ttk.Frame(right, style="Card.TFrame", padding=(6, 3))
        tof_tools.pack(fill="x", pady=(0, 1))
        ttk.Label(tof_tools, text="顺时针旋转", style="Card.TLabel").pack(side="left")
        self.tof_rotation = tk.StringVar(value="0°")
        tof_rotate = ttk.Combobox(tof_tools, textvariable=self.tof_rotation, values=["0°", "90°", "180°", "270°"], state="readonly", width=6)
        tof_rotate.pack(side="left", padx=6)
        tof_rotate.bind("<<ComboboxSelected>>", lambda e: self.rotate_tof())
        self.tof_mirror_horizontal = tk.BooleanVar(value=self.settings.get("tof_mirror_horizontal", True))
        ttk.Checkbutton(tof_tools, text="左右镜像", variable=self.tof_mirror_horizontal,
                        command=self.rotate_tof).pack(side="left", padx=(4, 0))
        scale = self.scale_bar = ttk.Frame(right, style="Card.TFrame", padding=(6, 2))
        scale.pack(fill="x")
        self.scale_min, self.scale_max = tk.StringVar(value="0"), tk.StringVar(value="2000")
        ttk.Label(scale, text="色标 mm", style="Card.TLabel").pack(side="left")
        ttk.Entry(scale, textvariable=self.scale_min, width=6).pack(side="left", padx=5)
        ttk.Entry(scale, textvariable=self.scale_max, width=6).pack(side="left", padx=5)
        ttk.Button(scale, text="更新色标", style="Layout.TButton", command=self.draw_frame).pack(side="left")
        self.calibration_note = tk.StringVar(value="未加载校正表")
        ttk.Label(scale, textvariable=self.calibration_note, style="Card.TLabel", wraplength=250).pack(side="left", padx=12)
        self.tabs = ttk.Notebook(right, style="Map.TNotebook")
        self.tabs.pack(fill="both", expand=True, pady=(2, 0))
        self.maps = []
        for label in ("原始距离 [mm]", "校正距离 [mm]", "有效性 / SNR", "区域偏移 [mm]", "光子强度 / signal"):
            page = ttk.Frame(self.tabs)
            self.tabs.add(page, text=label)
            view = Heatmap(page, self.select_zone, label)
            view.mirror_horizontal = self.tof_mirror_horizontal.get()
            view.pack(fill="both", expand=True)
            self.maps.append(view)
        self.tabs.bind("<<NotebookTabChanged>>", lambda e: self.draw_frame())
        self.zone_text = tk.StringVar(value="点击热力图查看区域数据")
        self.zone_label = ttk.Label(right, textvariable=self.zone_text, style="Muted.TLabel")
        self.trend = tk.Canvas(right, height=76, background=COLORS["plot"], highlightthickness=0)
        self.trend.pack(fill="x", pady=4)
        self.trend.bind("<Configure>", lambda e: self.draw_trend())
        self.summary = tk.StringVar(value="尚未采样。校正效果须在另一已知距离下独立验证。")
        self.tof_summary = ttk.Label(right, textvariable=self.summary, wraplength=950)
        exports = self.exports = ttk.Frame(right)
        exports.pack(fill="x")
        ttk.Button(exports, text="导出当前帧 CSV", style="Layout.TButton", command=self.export_frame).pack(side="left")
        ttk.Button(exports, text="导出报告 CSV + JSON", style="Layout.TButton", command=self.export_report).pack(side="left", padx=8)
        self.imu = ImuPanel(self.layout.windows["imu"], self)
        self.imu.pack(fill="both", expand=True)
        right.bind("<Configure>", self.adapt_tof)
        rgb_panel.bind("<Configure>", self.adapt_rgb)
        self.root.bind("<Configure>", self.adapt_main, add="+")
        journal = ttk.Frame(shell)
        journal.pack(side="bottom", before=pages, fill="x", pady=(4, 0))
        ttk.Label(journal, text="运行日志", style="Muted.TLabel").pack(side="left", padx=(0, 8), anchor="n")
        scroll = ttk.Scrollbar(journal)
        scroll.pack(side="right", fill="y")
        self.log = tk.Text(journal, height=4, font=("Consolas", 9), state="disabled", relief="flat",
                           yscrollcommand=scroll.set,
                           background="#eaf0f7", foreground="#5e728e", padx=12, pady=8,
                           highlightthickness=0, borderwidth=0)
        self.log.pack(fill="x", expand=True)
        scroll.configure(command=self.log.yview)
        for tag in ("accent", "success", "danger"):
            self.log.tag_configure(tag, foreground=COLORS[tag])
        self.tri = TriPanel(self, control)
        self._buttons()

    def layout_notice(self, *_):
        if not self.notice.get():
            self.notice_label.pack_forget()
        elif not self.notice_label.winfo_manager():
            anchor=self.tri.strip if hasattr(self,"tri") and self.tri.enabled else self.state_label
            self.notice_label.pack(after=anchor, anchor="w", pady=(0, 5))

    def modules(self):
        if self.connection_mode.get() == TRI:
            return VISION | ({"imu"} if self.module_vars["imu"].get() else set())
        if self.connection_mode.get() != SOC_V11:
            return VISION
        return frozenset(k for k, v in self.module_vars.items() if v.get())

    def selected_label(self, modules=None):
        selected = self.modules() if modules is None else modules
        return " + ".join(MODULE_NAMES[k].split()[0] for k in MODULE_NAMES if k in selected)

    def select_modules(self, key):
        if key == "all":
            for value in self.module_vars.values():
                value.set(True)
        elif not self.modules():
            self.module_vars[key].set(True)
            self.log_message("请保留至少一个测试模块。")
        self._buttons()

    def layout_modules(self):
        self.tri.switch(self.connection_mode.get() == TRI)
        mode, selected = self.connection_mode.get(), self.modules()
        if self.last_layout == (mode, selected):
            return
        self.last_layout = mode, selected
        v11, use_imu = mode in (SOC_V11, TRI), "imu" in selected
        if v11 and not self.parallel_btn.winfo_manager():
            self.parallel_btn.pack(before=self.disconnect_btn, side="left", padx=(8, 0))
        elif not v11:
            self.parallel_btn.pack_forget()
        if mode==SOC_V11:
            self.frequency_bar.pack(after=self.connection, fill="x", pady=(6, 2))
        else:
            self.frequency_bar.pack_forget()
        self.clear_frequency()
        use_tof, use_rgb = "tof" in selected, "rgb" in selected
        self.module_bar.pack_forget()
        self.solo_camera_toggle.pack_forget()
        if v11:
            self.module_bar.pack(side="left")
            if use_rgb and not use_tof:
                self.solo_camera_toggle.pack(side="left", padx=8)
        self.imu.reset()
        self.sidebar_preference = None
        self.tof_size = self.rgb_size_class = None
        self.layout.select(selected, v11)
        self.adapt_main()
        for widget in (self.start_btn, self.takeover_btn, self.stop_btn):
            if v11:
                widget.grid_remove()
            else:
                widget.grid()
        self.camera_toggle.pack_forget()
        if use_rgb:
            self.camera_toggle.pack(anchor="w")
        self.rtsp_tools.pack_forget()
        self.rgb_help.pack_forget()
        self.iic_preview_btn.pack_forget()
        self.rgb_title.pack_forget()
        if not v11:
            self.rgb_title.pack(before=self.rgb_panel.pack_slaves()[0], anchor="w")
            self.rtsp_tools.pack(after=self.rgb_title, fill="x")
            self.iic_preview_btn.pack(side="left", padx=6)
            self.rgb_help.pack(anchor="w")
        for panel in (self.tof_panel, self.rgb_panel):
            panel.event_generate("<Configure>", width=panel.winfo_width(), height=panel.winfo_height())
        if mode == TRI:
            self.tri.idle()
        elif v11:
            self.state.set("SoC V1.1  ·  " + self.selected_label() + "  ·  勾选模块后统一部署或连接")
            self.notice.set("")
        elif not self.connected:
            self.state.set("未连接 · " + mode)
            self.notice.set("HTTP 使用独立测距服务。需要部署时请先选择 SoC V1.1 或旧板预览模式。"
                            if mode == HTTP_CONTROL else "旧版板卡连接模式。SoC V1.1 请在左侧选择对应板型。")


    def size_sidebar(self, _event=None):
        canvas = self.side_canvas
        h = max(1, canvas.winfo_height())
        width = max(300, self.sidebar.winfo_reqwidth())
        requested = self.sidebar.winfo_reqheight()
        if int(canvas.cget("width")) != width:
            canvas.configure(width=width)
        if requested > h:
            if not self.side_scroll.winfo_manager():
                self.side_scroll.pack(side="right", fill="y")
        else:
            self.side_scroll.pack_forget()
            canvas.yview_moveto(0)
        canvas.itemconfigure(self.side_item, width=width, height=max(requested, h))
        canvas.configure(scrollregion=(0, 0, width, max(requested, h)))

    def toggle_sidebar(self):
        self.sidebar_preference = not self.side_box.winfo_manager()
        self.update_workspace()

    def update_workspace(self):
        if not hasattr(self, "log"):
            return
        selected = self.modules()
        v11 = self.connection_mode.get() in (SOC_V11, TRI)
        h = self.root.winfo_height() / self.dpi
        show = "tof" in selected and (not v11 or bool(self.sidebar_preference))
        if show and not self.side_box.winfo_manager():
            self.side_box.pack(before=self.deck, side="left", fill="y", padx=(0, 7))
        elif not show:
            self.side_box.pack_forget()
        self.params_btn.configure(text="收起参数" if show else "参数", state="normal" if "tof" in selected else "disabled")
        metrics = "tof" in selected and (not v11 or show and (h >= 720 or self.rate_results.states))
        if metrics and not self.summary_area.winfo_manager():
            self.summary_area.pack(before=self.body, fill="x", pady=(6, 0))
        elif not metrics:
            self.summary_area.pack_forget()

    def adapt_main(self, event=None):
        if event and event.widget is not self.root:
            return
        w, h = self.root.winfo_width() / self.dpi, self.root.winfo_height() / self.dpi
        if w < 100:
            return
        v11 = self.connection_mode.get() in (SOC_V11, TRI)
        self.notice_label.configure(wraplength=max(200, int(w * self.dpi - 30)))
        small, short = w < 1020, h < 785
        self.log.configure(height=2 if h < 655 else 3 if short else 5, pady=4 if short else 7)
        self.brand.pack_forget()
        self.layout.controls.pack_forget()
        self.phase_label.pack_forget()
        if v11 and w < 635:
            self.workstation_name.pack_forget()
        elif not self.workstation_name.winfo_manager():
            self.workstation_name.pack(side="left", before=next(iter(self.heading.pack_slaves()), None))
        if not small or not v11:
            before = self.module_bar if v11 else None
            self.brand.pack(side="left", before=before, padx=(8, 12))
        if v11:
            self.layout.controls.pack(side="left", padx=(4, 0))
        if w >= 845 or not v11:
            self.phase_label.pack(side="right")
        multi = v11 and "rgb" in self.modules() and "tof" not in self.modules()
        if multi:
            self.solo_camera_toggle.pack_forget()
            if w > 1040:
                self.solo_camera_toggle.pack(side="left", padx=(8, 0))
            else:
                self.solo_camera_toggle.pack(side="bottom", anchor="w", before=self.heading.pack_slaves()[0])
        # At high DPI the two login controls need a separate row in a narrow window.
        if self.connection_mode.get() == TRI:
            self.tri.arrange(w)
            self.update_workspace()
            return
        stack = w < (735 if v11 else 600)
        self.connection_inputs.pack_configure(side="top" if stack else "left", anchor="w",
                                              pady=(0, 3 if stack else 0))
        if w < 1180 and self.actions.pack_info()["side"] != "bottom":
            self.actions.pack_forget()
            self.actions.pack(side="bottom", before=self.mode_widget, fill="x", pady=(3, 0))
        elif w >= 1180 and self.actions.pack_info()["side"] != "left":
            self.actions.pack_forget()
            self.actions.pack(side="left")
        self.update_workspace()

    def adapt_tof(self, event):
        w, h = event.width / self.dpi, event.height / self.dpi
        self.zone_label.configure(wraplength=max(180, event.width - 12))
        cls = w > 640, w > 350, w > 260 and h > 235, w > 300 and h > 320, h > 410, h > 480, h > 610
        if cls == self.tof_size:
            return
        self.tof_size = cls
        wide, normal, tools, scale, details, export, trend = cls
        labels = (("原始距离 [mm]", "校正距离 [mm]", "有效性 / SNR", "区域偏移 [mm]", "光子强度 / signal") if wide
                  else ("原始距离", "校正距离", "SNR", "区域偏移", "光子强度") if normal
                  else ("距离", "校正", "SNR", "偏移", "光强"))
        for index, name in enumerate(labels):
            self.tabs.tab(index, text=name)
        for widget in (self.tof_tools, self.scale_bar, self.zone_label, self.trend, self.tof_summary, self.exports):
            widget.pack_forget()
        if tools:
            self.tof_tools.pack(before=self.tabs, fill="x", pady=(0, 1))
        if scale:
            self.scale_bar.pack(before=self.tabs, fill="x")
        if export:
            self.exports.pack(before=self.tabs, side="bottom", fill="x")
        if trend:
            self.tof_summary.pack(before=self.tabs, side="bottom", anchor="w", pady=2)
            self.trend.pack(before=self.tabs, side="bottom", fill="x", pady=2)
        if details:
            self.zone_label.pack(before=self.tabs, side="bottom", anchor="w", pady=2)
        self.draw_frame()

    def adapt_rgb(self, event):
        w, h = event.width / self.dpi, event.height / self.dpi
        v11 = self.connection_mode.get() in (SOC_V11, TRI)
        self.rgb_status_label.configure(wraplength=max(150, event.width - 20))
        cls = v11, h > 215 and w > 240, h > 135, w > 350
        if cls == self.rgb_size_class:
            return
        self.rgb_size_class = cls
        _, controls, status, wide = cls
        self.rgb_status_label.pack_forget()
        self.rgb_tools.pack_forget()
        if status or not v11:
            self.rgb_status_label.pack(before=self.rgb_stage, anchor="w", pady=(0, 3))
        if controls or not v11:
            self.rgb_tools.pack(before=self.rgb_stage, fill="x")
            label = "保存预览 PNG" if self.connection_mode.get() == TRI and not self.tri.full_video() else "保存原图 PNG"
            self.png_btn.configure(text=label if wide else "PNG")

    def ready_modules(self):
        selected = self.iic_preview.modules if self.iic_preview else self.modules()
        return (("tof" not in selected or self.last is not None) and
                ("rgb" not in selected or self.rgb_last is not None) and
                ("imu" not in selected or bool(self.imu.frames)))

    def log_message(self, text, tag=""):
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("%H:%M:%S ") + text + "\n", tag)
        if int(self.log.index("end-1c").split(".")[0]) > 1000:
            self.log.delete("1.0", "100.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def draw_rgb(self):
        if self.rgb_last and not self.rgb_stage.winfo_viewable():
            return
        self.rgb_canvas.delete("all")
        if not self.rgb_last:
            self.rgb_photo = None
            self.alignment_status.set("没有实时 RGB 数据，叠加已隐藏")
            w, h = self.rgb_stage.winfo_width(), self.rgb_stage.winfo_height()
            self.rgb_canvas.place(x=0, y=0, width=w, height=h)
            self.rgb_scroll_x.place_forget()
            self.rgb_scroll_y.place_forget()
            self.rgb_canvas.configure(scrollregion=(0, 0, w, h))
            if self.active and self.iic_preview and "rgb" in self.iic_preview.failures:
                draw_sensor_failure(self.rgb_canvas, w, h, "RGB 未启动", self.iic_preview.failures["rgb"])
                return
            self.rgb_canvas.create_text(w/2, h/2, text="等待 RGB 画面", fill="#e0eafa",
                                        font=("Microsoft YaHei UI", 13, "bold"))
            if h > 125:
                desc = "384 × 216   ·   NV12" if self.connection_mode.get() == TRI and not self.tri.full_video() else "2304 × 1296   ·   H.265"
                self.rgb_canvas.create_text(w/2, h/2+31, text=desc, fill="#839ab8",
                                            font=("Segoe UI", 10))
            return
        from PIL import Image, ImageTk
        image = self.rgb_last["image"]
        mode = self.rgb_zoom.get()
        degrees = int(self.rgb_rotation.get().rstrip("°"))
        available = (max(1, self.rgb_stage.winfo_width()), max(1, self.rgb_stage.winfo_height()))
        target = rgb_size(image.width, image.height, degrees, mode, available)
        viewport = target if mode == "适应窗口" else (min(target[0], max(1, available[0]-16)), min(target[1], max(1, available[1]-16)))
        self.rgb_canvas.place(x=max(0, (available[0]-viewport[0])//2), y=0, width=viewport[0], height=viewport[1])
        self.rgb_scroll_x.place_forget()
        self.rgb_scroll_y.place_forget()
        left = max(0, (available[0]-viewport[0])//2)
        if target[0] > viewport[0]:
            self.rgb_scroll_x.place(x=left, y=viewport[1], width=viewport[0], height=16)
        if target[1] > viewport[1]:
            self.rgb_scroll_y.place(x=left+viewport[0], y=0, width=16, height=viewport[1])
        # Downscale before rotation so fit/half-size do not copy a full-size rotated frame.
        unrotated = (target[1], target[0]) if degrees in (90, 270) else target
        factor = max(1, int(min(image.width/unrotated[0], image.height/unrotated[1])))
        if factor > 1:
            image = image.reduce(factor)
        if image.size != unrotated:
            image = image.resize(unrotated, Image.Resampling.NEAREST if mode == "2:1" else Image.Resampling.BILINEAR)
        image = rotate_image(image, degrees)
        self.rgb_photo = ImageTk.PhotoImage(image)
        self.rgb_canvas.create_image(0, 0, anchor="nw", image=self.rgb_photo)
        self.rgb_canvas.configure(scrollregion=(0, 0, image.width, image.height))
        self.draw_alignment(image.size)

    def current_alignment_context(self):
        if not self.last or not self.rgb_last:
            raise ValueError("请先开始 RGB 与 ToF 实时采集")
        return dict(sensor_id=self.last["sensor_id"], rows=self.last["rows"], cols=self.last["cols"],
                    rgb_size=list(self.rgb_last["image"].size), rgb_rotation=self.rgb_rotation.get(),
                    tof_rotation=self.tof_rotation.get(), tof_mirror=self.tof_mirror_horizontal.get())

    def draw_alignment(self, size):
        if self.iic_preview:
            self.alignment_status.set("双路独立预览 · 时间配对未启用")
            return
        if self.rgb_last and self.rgb_last.get("independent_rtsp"):
            self.alignment_status.set("RTSP 独立预览：时钟未校准，不进行 ToF 时间配对")
            return
        photon = self.photon.show.get() and self.connection_mode.get()==TRI
        if not self.alignment_enabled.get() and not photon:
            self.alignment_status.set("对齐未启用")
            return
        try:
            parameters = validate_alignment({k:v.get() for k,v in self.alignment_vars.items()})
            if time.monotonic()-self.rgb_last["arrival"] > 3:
                raise ValueError("RGB 数据已过期，叠加已隐藏")
            if not self.last or time.monotonic()-self.last_arrival > 3:
                raise ValueError("无新鲜 ToF 数据，叠加已隐藏")
            if self.alignment_context and self.current_alignment_context() != self.alignment_context:
                raise ValueError("方向、分辨率或模块已变化：请重置或加载匹配参数")
            if self.connection_mode.get() == TRI:
                if self.rgb_last["kind"] != "FRAME" or self.last.get("kind")!="FRAME":
                    raise ValueError("非同步预览，时间配对已关闭")
                if self.last["meta"]["rgb"]!=self.rgb_last["monotonic_ns"]:
                    raise ValueError("RGB 与 ToF 帧不匹配，叠加已隐藏")
                frame = self.last
            else:
                frame = nearest_frame(self.tof_pairs, self.rgb_last["monotonic_ns"])
            if not frame:
                raise ValueError("配对时间差超过 200 ms / 等待配对，叠加已隐藏")
            degrees = int(self.tof_rotation.get().rstrip("°"))
            mirror = self.tof_mirror_horizontal.get()
            opacity = parameters["opacity"]
            stipple = "" if opacity >= .875 else "gray75" if opacity >= .625 else "gray50" if opacity >= .375 else "gray25"
            if opacity <= 0:
                raise ValueError("透明度为 0，叠加已隐藏")
            status = []
            if photon:
                status.append(self.photon.draw(frame,size,parameters,degrees,mirror,stipple))
            if self.alignment_enabled.get():
                segments = edges(frame,degrees,mirror,parameters["edge_mm"])
                for segment in segments:
                    self.rgb_canvas.create_line(*project(segment,size,parameters), fill="#31ff9b",
                                                width=2, stipple=stipple, tags="alignment")
                status.append(f"深度边缘 {len(segments)} 段")
            delta = (frame["monotonic_ns"]-self.rgb_last["monotonic_ns"])/1e6
            self.alignment_status.set(f"Δt={delta:+.1f} ms · "+" · ".join(status))
        except (ValueError, KeyError, TypeError) as error:
            self.alignment_status.set(str(error))

    def reset_alignment(self):
        self.alignment_context = None
        self.photon.show.set(False)
        self.photon.message.set("已重置，请保持目标静止后估算。")
        for key,value in ALIGN_DEFAULTS.items():
            self.alignment_vars[key].set(str(value))
        self.draw_rgb()

    def alignment_file(self, load):
        try:
            context = self.current_alignment_context()
            path = (filedialog.askopenfilename(filetypes=[("对齐 JSON", "*.json")]) if load else
                    filedialog.asksaveasfilename(defaultextension=".json", initialfile="rgb_tof_alignment.json"))
            if not path:
                return
            if load:
                data = json.loads(Path(path).read_text(encoding="utf-8"))
                context, parameters, name = validate_profile(data, context)
                self.tof_rotation.set(context["tof_rotation"])
                self.rgb_rotation.set(context["rgb_rotation"])
                self.tof_mirror_horizontal.set(context["tof_mirror"])
                self.installation_name.set(name)
                for key,value in parameters.items():
                    self.alignment_vars[key].set(str(value))
                photon = data.get("photon_overlay") is True and self.connection_mode.get()==TRI
                self.photon.show.set(photon)
                self.alignment_enabled.set(not photon or data.get("depth_overlay") is True)
                self.photon.message.set("已加载安装与对齐配置。")
            else:
                parameters = validate_alignment({k:v.get() for k,v in self.alignment_vars.items()})
                if self.alignment_context and self.alignment_context != context:
                    raise ValueError("方向已变化，请先重置并重新对齐")
                name = self.installation_name.get().strip()
                if not name or len(name)>80:
                    raise ValueError("安装配置名称须为 1..80 字符")
                Path(path).write_text(json.dumps(dict(schema=2, name=name, context=context, parameters=parameters,
                    photon_overlay=self.photon.show.get() and self.connection_mode.get()==TRI,
                    depth_overlay=self.alignment_enabled.get(),
                    method="display-space 2D; TRI1 FRAME only" if self.connection_mode.get()==TRI
                           else "manual 2D; nearest timestamp <=200ms; not extrinsic calibration"),
                    ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            self.alignment_context = context
            self.rotate_tof()
            self.reset_rgb_view()
            self.log_message("安装与空间对齐配置已%s：%s；时间配对策略不变" % ("加载" if load else "保存", self.installation_name.get()))
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror("实时对齐参数", str(error))

    def apply_installation(self):
        self.tof_rotation.set(CURRENT_INSTALLATION["tof_rotation"])
        self.rgb_rotation.set(CURRENT_INSTALLATION["rgb_rotation"])
        self.tof_mirror_horizontal.set(CURRENT_INSTALLATION["tof_mirror"])
        self.installation_name.set("当前安装 · ToF180 / RGB90")
        self.reset_alignment()
        self.rotate_tof()
        self.reset_rgb_view()
        self.log_message("已应用安装预设并重置空间对齐，时间配对策略不变")

    def reset_rgb_view(self):
        self.rgb_canvas.xview_moveto(0)
        self.rgb_canvas.yview_moveto(0)
        self.draw_rgb()

    def rgb_drag_start(self, event):
        self.alignment_drag = None
        overlay = self.alignment_enabled.get() or (self.connection_mode.get()==TRI and self.photon.show.get())
        if getattr(event, "state", 0) & 1 and overlay and self.rgb_last:
            self.alignment_drag = (self.rgb_canvas.canvasx(event.x), self.rgb_canvas.canvasy(event.y))
            return
        if self.rgb_zoom.get() != "适应窗口" and self.rgb_last:
            self.rgb_canvas.configure(cursor="fleur")
            self.rgb_canvas.scan_mark(event.x, event.y)

    def rgb_drag_move(self, event):
        if self.alignment_drag and self.rgb_photo:
            x,y = self.rgb_canvas.canvasx(event.x), self.rgb_canvas.canvasy(event.y)
            try:
                for key,delta,length in (("offset_x",x-self.alignment_drag[0],self.rgb_photo.width()),
                                         ("offset_y",y-self.alignment_drag[1],self.rgb_photo.height())):
                    self.alignment_vars[key].set(str(round(max(-200,min(200,float(self.alignment_vars[key].get())+delta/length*100)),3)))
                self.alignment_drag = (x,y)
                self.draw_rgb()
            except ValueError:
                pass
            return
        if self.rgb_zoom.get() != "适应窗口" and self.rgb_last:
            self.rgb_canvas.scan_dragto(event.x, event.y, gain=1)

    def rotate_tof(self):
        degrees = int(self.tof_rotation.get().rstrip("°"))
        for view in self.maps:
            view.rotation = degrees
            view.mirror_horizontal = self.tof_mirror_horizontal.get()
            view.draw()

        self.draw_rgb()

    def save_rgb(self):
        if self.rgb_last and self.rgb_last.get('independent_rtsp'):
            if time.monotonic()-self.rgb_last['arrival']>3:
                messagebox.showwarning('RGB', '实时画面已过期')
                return
            path=filedialog.asksaveasfilename(defaultextension='.png',initialfile='rgb_rtsp.png')
            if path:
                try:
                    self.rgb_last['image'].save(path)
                    Path(path+'.json').write_text(json.dumps(dict(source='RTSP',
                        size=list(self.rgb_last['image'].size),timestamp_basis='host decode arrival',
                        pairing='not synchronized with ToF'),indent=2),encoding='utf-8')
                except OSError as error:
                    messagebox.showerror('保存失败',str(error))
            return
        self.save_native_rgb()

    def save_native_rgb(self):
        frame = self.rgb_last
        if not frame or time.monotonic()-frame["arrival"] > 3 or not self.active:
            messagebox.showwarning("没有实时帧", "RGB 已停止或超过 3 秒没有更新，不能保存为实时帧。")
            return
        path = filedialog.asksaveasfilename(defaultextension=".png", initialfile="rgb_%d.png" % frame["sequence"], filetypes=[("PNG", "*.png")])
        if not path:
            return
        try:
            import hashlib
            frame["image"].save(path, format="PNG")
            metadata = {k: v for k, v in frame.items() if k not in ("data", "image", "session", "arrival")}
            metadata.update(sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                            display_rotation_clockwise_degrees=int(self.rgb_rotation.get().rstrip("°")),
                            display_zoom=self.rgb_zoom.get(), saved_orientation="native decoder frame",
                            tof_monotonic_ns=self.last["monotonic_ns"] if self.last else None,
                            pairing=frame.get("kind", "latest displayed ToF; independent acquisition, not hardware synchronization"))
            with open(path + ".json", "w", encoding="utf-8") as stream:
                json.dump(metadata, stream, indent=2, ensure_ascii=False)
            self.log_message("完整 RGB PNG 与元数据已保存：" + path)
        except OSError as error:
            messagebox.showerror("保存失败", str(error))

    def _buttons(self):
        self.layout_modules()
        if self.tri.enabled:
            self.tri.buttons()
            return
        for control in (*self.module_checks.values(), self.select_all, self.imu.example, self.solo_camera_toggle):
            control.configure(state="disabled" if self.busy or self.active or self.connected else "normal")
        preview = self.iic_preview
        http = self.connection_mode.get() == HTTP_CONTROL
        self.phase.set("●  处理中" if self.busy else "●  IMU 异常" if preview and self.imu.stale else
                       "●  启动中" if preview and (preview.recovering or not self.ready_modules()) else
                       "●  部分采集" if preview and preview.failures else "●  采集中" if self.active else
                       "●  已停止" if self.connected and self.stop_reason else "●  已连接" if self.connected else "●  未连接")
        def set_state(widget, allowed):
            widget.configure(state="normal" if allowed else "disabled")
        if http:
            self.verify_btn.pack_forget()
            self.forget_btn.pack_forget()
            self.http_fields.pack(side="left")
        else:
            self.http_fields.pack_forget()
            self.verify_btn.pack(side="left", padx=(0, 8))
            if ssh_credentials.SUPPORTED:
                self.forget_btn.pack(side="left", padx=(0, 8))
        set_state(self.forget_btn, not self.busy and not self.active and not self.connected)
        set_state(self.verify_btn, not self.busy and not self.active and not self.connected)
        self.verify_btn.configure(text="验证中…" if self.ssh_action == "verify" else SSH_ACTIONS["verify"])
        set_state(self.connect_btn, not self.busy and not self.active)
        self.deploy_preview_btn.configure(text="正在部署…" if self.ssh_action == "deploy" else "一键部署并预览")
        set_state(self.deploy_preview_btn, not http and not self.ssh_action and not self.busy and not self.active and not self.connected)
        mode = self.connection_mode.get()
        if not http and not preview:
            self.bus_label.grid_remove()
            self.preview_options.grid()
            bus = PREVIEW_MODES[mode]
            if self.vars["bus"].get() != bus:
                self.vars["bus"].set(bus)
            port = "SPI0 / CS0" if bus == "spi" else "I2C3_M1"
            self.port_toggle.configure(text=f"自动临时启用 {port}（结束后恢复）")
            set_state(self.port_toggle, not self.busy)
            self.camera_toggle.configure(text="接管 rkipc 并清理遗留视频缓冲" if mode == SOC_V11 else "临时接管 rkipc（中断原 RTSP）")
            set_state(self.camera_toggle, not self.busy)
        else:
            self.preview_options.grid_remove()
            self.bus_label.grid()
        label = "SPI" if mode == SOC_V11 else mode.split()[0] if mode in PREVIEW_MODES else "请选择 IIC 或 SPI"
        self.rate_check_btn.configure(text=f"{label} 帧率校验中…" if self.ssh_action == "rate" else f"RGB + ToF 帧率校验（{label} · 15 / 30 Hz）")
        modules = self.modules()
        set_state(self.rate_check_btn, not self.busy and not self.active and mode in PREVIEW_MODES and modules == VISION)
        checking = self.ssh_action == "parallel_rate" or self.rate_job is not None
        self.parallel_btn.configure(text="停止测试" if checking else "频率测试",
                                    style="Danger.TButton" if checking else "Primary.TButton")
        set_state(self.parallel_btn, (checking and not self.parallel_cancel.is_set()) or
                  (not checking and mode == SOC_V11 and bool(modules) and not self.busy
                   and not self.connected and (not self.active or preview is not None)))
        if checking:
            self.phase.set("●  频率测试中")
        self.remove_preview_btn.configure(text="正在删除…" if self.ssh_action in ("remove", "imu_remove") else "删除 IMU 部署" if self.modules() == {"imu"} else "删除板端部署")
        set_state(self.remove_preview_btn, not self.busy and not self.active)
        set_state(self.host_entry, not self.busy and not self.active)
        self.disconnect_btn.configure(text="停止并恢复" if preview and mode == SOC_V11 else "断开并停止预览" if preview else "断开并恢复")
        set_state(self.disconnect_btn, (self.connected or preview is not None) and not self.busy)
        self.mode_widget.configure(state="disabled" if self.busy or self.active or self.connected else "readonly")
        for entry in self.http_inputs:
            set_state(entry, http and not self.busy and not self.active)
        for widget in (self.start_btn, self.takeover_btn):
            set_state(widget, self.connected and not self.active and not self.busy)
        set_state(self.apply_btn, self.active and not checking and not self.busy and not self.capture and (not preview or self.last is not None))
        if preview:
            for widget in self.parameter_widgets:
                if widget is not self.bus_widget:
                    editable = "readonly" if isinstance(widget, ttk.Combobox) else "normal"
                    widget.configure(state=editable if not checking and not self.busy and self.last is not None else "disabled")
        self.bus_widget.configure(state="readonly" if self.connected and not self.busy and not self.capture and not preview else "disabled")
        set_state(self.stop_btn, self.active and not self.busy)
        set_state(self.capture_btn, self.active and self.last is not None and not self.busy and not self.capture and not preview)
        set_state(self.cancel_btn, self.capture is not None)
        set_state(self.build_btn, self.completed is not None and not self.capture and not self.busy)
        self.iic_preview_btn.configure(text="停止双路预览" if preview else "双路预览")
        set_state(self.iic_preview_btn, not self.busy and (preview or not self.active))
        for widget in (self.rtsp_start_btn, self.rtsp_stop_btn, self.sync_start_btn):
            set_state(widget, not preview and not self.ssh_action)

    def update_metrics(self):
        if not self.last:
            for value in self.metrics.values():
                value.set("—")
            return
        frame = self.last
        self.metrics["resolution"].set(frame["config"]["resolution"].replace("x", " × "))
        good = usable(frame, frame["config"]["threshold"])
        self.metrics["quality"].set("%.1f" % (100*sum(good)/len(good)))
        self.metrics["temperature"].set(str(frame["temperature"]))
        self.metrics["distance"].set("%.2f" % frame["distance_mm"][self.selected] if good[self.selected] else "无效")
        ns = frame["monotonic_ns"]
        if self.last_ns is not None and ns > self.last_ns:
            self.frame_intervals.append((ns-self.last_ns)/1e9)
            self.frame_intervals = self.frame_intervals[-30:]
        self.last_ns = ns
        self.metrics["fps"].set("%.1f" % (1/statistics.mean(self.frame_intervals)) if self.frame_intervals else "—")
        if self.iic_preview:
            self.layout.windows["tof"].show_rate(self.metrics["fps"].get() + " Hz", live=True)

    def read_config(self):
        from protocol import validate_config
        cfg = {k: v.get() for k, v in self.vars.items()}
        for key in ("iterations", "short_iterations", "threshold", "period_ms"):
            cfg[key] = int(cfg[key])
        return validate_config(cfg)

    def read_iic_config(self):
        if "tof" not in self.modules():
            return dict(DEFAULT_CONFIG, bus="spi", resolution="48x32")
        config = dict(self.read_config(), bus=PREVIEW_MODES.get(self.connection_mode.get(), "i2c"))
        preview = self.iic_preview
        if preview and preview.readback:
            from tools.iic_h265_preview.transport import MEASUREMENT_FIELDS
            for key in MEASUREMENT_FIELDS:
                if config[key] == preview.readback[key]:
                    # Keep the requested value when the chip quantized it.
                    config[key] = preview.config[key]
        return config

    def command(self, name, *args):
        if self.iic_preview:
            if name in ("stop", "disconnect"):
                self.stop_iic_preview()
            return
        if self.busy:
            return
        if name in ("stop", "disconnect", "apply"):
            self.cancel_capture()
        self.busy = True
        self._buttons()
        self.worker.commands.put((name, args))

    def connect(self):
        if self.connection_mode.get() in PREVIEW_MODES:
            self.toggle_iic_preview()
            return
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError("端口范围为 1..65535")
            self.command("connect", self.host.get().strip(), port, self.token.get().strip())
        except ValueError as error:
            messagebox.showerror("连接参数", str(error))

    def start(self, takeover):
        try:
            self.command("start", self.read_config(), takeover)
        except ValueError as error:
            messagebox.showerror("参数错误", str(error))

    def apply(self):
        if self.tri.enabled:
            self.tri.start()
            return
        if self.iic_preview:
            if self.busy or self.last is None:
                return
            try:
                config = self.read_iic_config()
            except ValueError as error:
                messagebox.showerror("参数错误", str(error), parent=self.root)
                return
            if config == self.iic_preview.config:
                self.notice.set("当前已使用所选 ToF 参数。")
                return
            self.iic_next_config = config
            self.stop_iic_preview()
            return
        try:
            self.command("apply", self.read_config())
        except ValueError as error:
            messagebox.showerror("参数错误", str(error))

    def _drain(self):
        if self.tri.job:
            try:
                self.tri.poll()
            finally:
                self.root.after(12, self._drain)
            return
        if self.iic_preview:
            self.poll_iic_preview()
        preview = self.iic_preview
        if (not self.active or self.busy) and self.rtsp_worker.generation is None:
            if self.rgb_last:
                self.rgb_last = None
                self.rgb_arrivals = []
                self.draw_rgb()
            self.rgb_status.set("RGB 已停止 / 未开始 · 无实时数据")
        try:
            frame = preview.rgb.take() if preview else self.rgb_worker.latest.get_nowait()
            if frame is None:
                raise queue.Empty
            rtsp = frame.get("independent_rtsp") and frame.get("rtsp_generation") is self.rtsp_worker.generation and self.rtsp_worker.generation is not None
            native = self.worker.client and frame.get("session") == self.worker.client.session
            if rtsp or (self.active and not self.busy and (preview or native)):
                if not self.rgb_last or frame["monotonic_ns"] != self.rgb_last["monotonic_ns"]:
                    first_rgb = self.rgb_last is None
                    self.rgb_last = frame
                    self.rgb_arrivals.append(time.perf_counter())
                    self.rgb_arrivals = self.rgb_arrivals[-60:]
                    fps = (len(self.rgb_arrivals)-1)/(self.rgb_arrivals[-1]-self.rgb_arrivals[0]) if len(self.rgb_arrivals)>1 else 0
                    delta = (self.last["monotonic_ns"]-frame["monotonic_ns"])/1e6 if self.last else 0
                    attainment = "15 Hz 未达标" if fps < 14.9 else "15 Hz 达标（滚动窗口）"
                    timing = "独立采样" if preview else "最新 ToF − RGB %.1f ms" % delta
                    self.rgb_status.set("LIVE · 显示 %.2f Hz · %s · #%d\n2304×1296 / H.265 → RGB · %s" % (fps, attainment, frame["sequence"], timing))
                    if self.connection_mode.get() == SOC_V11:
                        self.layout.windows["rgb"].show_rate(f"显示 {fps:.2f} Hz", live=True)
                        self.rgb_status.set(f"2304 × 1296  ·  {fps:.2f} Hz  ·  {attainment}  ·  #{frame['sequence']}")
                    self.draw_rgb()
                    if rtsp:
                        self.rgb_status.set("LIVE · RTSP · %d×%d · 显示 %.2f Hz\n独立预览；未进行 ToF 时间同步" % (frame['width'],frame['height'],fps))
                    if self.rgb_stage.winfo_viewable():
                        self.rgb_presented_times.append(time.perf_counter())
                    if preview and first_rgb:
                        self._buttons()
        except queue.Empty:
            pass
        if self.rgb_last and time.monotonic()-self.rgb_last["arrival"] > 3:
            self.rgb_last = None
            self.draw_rgb()
            self.layout.windows["rgb"].show_rate("断流", live=True)
            self.rgb_status.set("RGB 超过 3 秒未更新 · 已清除过期画面")
        try:
            while True:
                try:
                    name, value = self.output.get_nowait()
                except queue.Empty:
                    value = preview.tof.take() if preview else self.worker.latest.take()
                    if value is None:
                        break
                    name = "frame"
                if name == "ssh_prompt":
                    self.show_ssh_prompt(*value)
                elif name == "imu_log":
                    self.log_message(value)
                    if self.ssh_action == "release" and not self.restore_warnings:
                        self.notice.set(value)
                elif name == "imu_step":
                    self.imu.step(*value)
                elif name in ("port_log", "port_warning", "camera_log", "camera_warning"):
                    self.log_message(value)
                    if name.endswith("_warning"):
                        self.restore_warnings.append(value)
                    if self.ssh_action != "release" or name.startswith("camera_"):
                        if preview and self.active and preview.failures:
                            self.notice.set("  ".join([self.failure_text(preview), *self.restore_warnings]))
                        else:
                            self.notice.set(value)
                elif name == "resources_released":
                    self.busy = False
                    self.ssh_action = None
                    self.state.set(self.stop_reason)
                    if "imu" in self.modules():
                        self.imu.tell("未确认恢复，请查看日志" if self.restore_warnings else "已停止 · 暂无实时数据",
                                      "error" if self.restore_warnings else "info")
                    notes = self.restore_warnings or [self.notice.get()]
                    if value and value not in notes:
                        notes = [value, *notes]
                    self.notice.set(" · ".join(notes))
                    if self.close_after_preview:
                        self.close()
                elif name == "ssh_log":
                    if not (preview and self.active and preview.failures):
                        self.notice.set(value)
                    self.log_message(value)
                elif name == "ssh_done":
                    self.finish_ssh(*value)
                    # A failed camera may already have restored rkipc before
                    # this tick drains the remaining log messages.
                    preview = self.iic_preview
                elif name == "frequency":
                    job, event, data = value
                    if job is self.rate_job:
                        self.frequency_event(event, data)
                elif name == "rate_check_log":
                    self.log_message(self.rate_results.board_line(value) or value)
                    if "测试中" in value:
                        self.state.set(value)
                elif name == "rtsp_error":
                    if value is self.rtsp_worker.generation:
                        self.rgb_last = None
                        self.draw_rgb()
                        self.rgb_status.set("RTSP 连接失败或断流；检查地址、网络和相机服务，点击启动 RGB 重试")
                elif name == "rgb_error":
                    self.rgb_last = None
                    self.draw_rgb()
                    if self.active:
                        self.rgb_status.set("RGB 断流：" + value + " · ToF 独立运行")
                elif name == "frame":
                    if self.busy or not self.active:
                        continue
                    if preview and self.last is None:
                        cfg = value["config"]
                        for key in ("iterations", "short_iterations", "threshold", "period_ms"):
                            self.vars[key].set(str(cfg[key]))
                        self.readback_text.set(f"IPC v5 · 模块 {value['sensor_id']} · {cfg['resolution']} / {cfg['accuracy']}\n"
                                               "寄存器已读回 · 参数栏显示实际值")
                    self.last = value
                    if self.tof_pairs and self.tof_pairs[-1]["sensor_id"] != value["sensor_id"]:
                        self.tof_pairs.clear()
                    self.tof_pairs.append(value)
                    self.last_arrival = time.monotonic()
                    self.selected = min(self.selected, value["rows"]*value["cols"]-1)
                    valid = usable(value, value["config"]["threshold"])
                    i = self.selected
                    self.history.append(value["distance_mm"][i] if valid[i] else None)
                    self.history = self.history[-150:]
                    if self.capture:
                        try:
                            self.capture.add(value)
                            self.progress["value"] = self.capture.count
                            self.summary.set("采样 %d / %d 帧（原始距离）" % (self.capture.count, self.capture.target_count))
                            if self.capture.count >= self.capture.target_count:
                                self.completed, self.capture = self.capture, None
                                self.show_report()
                        except ValueError as error:
                            self.cancel_capture()
                            self.log_message(str(error))
                    self.state.set("%s%s · %s / %s · 帧 #%d · 有效率 %.1f%% · warning 0x%02x · 温度 %d°C" % (
                        "模拟数据 · " if value.get("demo") else "", value["sensor_id"],
                        value["config"]["resolution"], value["config"]["accuracy"], value["sequence"],
                        100*sum(valid)/len(valid), value["warning_flags"], value["temperature"]))
                    warnings = value["warning_flags"]
                    messages = [self.failure_text(preview), *self.restore_warnings] if preview and preview.failures else []
                    if value["temperature"] >= self.temperature_warning_c:
                        messages.append("温度偏高：%d°C（显示预警阈值 %.0f°C，不代表芯片已触发过热保护）" % (
                            value["temperature"], self.temperature_warning_c))
                    if warnings & 8:
                        messages.append("0x08 高压电荷泵过载：采集继续，告警帧不计入精度统计")
                    if warnings & ~8:
                        status = "采集继续" if preview else "等待板端停止/恢复结果"
                        messages.append("其他告警 0x%02x，%s" % (warnings & ~8, status))
                    if self.imu.stale:
                        messages.append("IMU 异常 · " + self.imu.status.get())
                    self.notice.set(" · ".join(messages) if messages else "ToF 采集中 · 温度正常（按显示阈值） · 无告警")
                    self.draw_frame()
                elif name == "interrupted":
                    self.cancel_capture()
                    self.active = False
                    self.busy = not value.get("inactive", value["stopped"])
                    self.stop_reason = value["reason"]
                    self.last = None
                    self.history = []
                    self.trend.delete("all")
                    for view in self.maps:
                        view.empty_message = "测量已停止" if value["stopped"] else "采集已中断 · 正在恢复"
                    self.draw_frame()
                    text = ("采集已停止，原中间件已恢复。可重新开始。" if value["stopped"] else
                            "采集已中断，板端正在停止测试并恢复中间件，请稍候。")
                    if value.get("inactive") and not value["stopped"]:
                        text = "采集已停止，但原中间件恢复未完成。请检查板端恢复记录及日志。"
                    self.state.set(text)
                    self.notice.set("停止原因：" + value["reason"] + "；当前没有实时数据，界面并非卡死。")
                    if not self.warning_notified:
                        self.log_message(text + " 原因：" + value["reason"])
                        self.warning_notified = True
                elif name == "error":
                    operation, message = value
                    self.busy = False
                    if operation == "connect":
                        self.connected = False
                        self.state.set("测距控制连接失败 · 当前没有实时数据")
                        self.notice.set(message)
                    if operation == "poll":
                        self.cancel_capture()
                        self.state.set("采集异常：" + message)
                        self.notice.set(message + "；停止状态未确认，请检查连接或点击停止并恢复。")
                        self.last = None
                        for view in self.maps:
                            view.empty_message = "连接异常 · 无实时数据"
                        self.draw_frame()
                        if not self.warning_notified:
                            self.log_message(message)
                            self.warning_notified = True
                    else:
                        self.log_message(message)
                        self._buttons()
                        if operation != "connect":
                            messagebox.showerror("操作失败", message)
                else:
                    self.busy = False
                    self.warning_notified = False
                    if name == "connect":
                        self.connected = True
                        cap = value["capabilities"]
                        self.demo = cap["demo"]
                        self.bus_note.set("I²C: %s   SPI: %s" % (
                            "就绪" if cap["buses"]["i2c"] else "未就绪", "就绪" if cap["buses"]["spi"] else "无节点，暂不可用"))
                        self.state.set("已连接" + (" · 演示模式（非实测）" if self.demo else " · 可开始或接管测量"))
                        self.log_message("连接成功；原中间件运行状态保持，接管按钮会暂停它。")
                    elif name in ("start", "apply"):
                        self.active = True
                        self.tof_pairs.clear()
                        self.stop_reason = None
                        self.last = self.completed = None
                        self.report_cache = None
                        self.history = []
                        self.last_ns = None
                        self.frame_intervals = []
                        self.last_arrival = time.monotonic()
                        for view in self.maps:
                            view.empty_message = "等待深度数据"
                        self.notice.set("测量已启动，正在等待实时数据。")
                        if value.get("rgb_error"):
                            self.rgb_status.set("摄像头异常：" + value["rgb_error"] + "；ToF 独立运行")
                        rb = value["readback"]
                        for k, v in value["config"].items():
                            self.vars[k].set(str(v))
                        self.readback_text.set("%s\n模块 %s · %d k / %d ms / 阈值 %d" % (
                            "模拟读回，非硬件" if rb.get("simulated") else (
                                "已读回；芯片对积分值作了量化" if rb.get("exact_match") is False else
                                "寄存器读回一致；实际帧尺寸已核对"),
                            rb["sensor_id"], rb["iterations"], rb["period_ms"], rb["threshold"]))
                        self.log_message("参数已生效：" + json.dumps(value["config"], ensure_ascii=False))
                        if value.get("requested_config") != value["config"]:
                            self.log_message("芯片量化，界面已更新为实际值；请求：" + json.dumps(value.get("requested_config"), ensure_ascii=False))
                    elif name in ("stop", "disconnect"):
                        self.active = False
                        self.stop_reason = "操作人员停止采集"
                        self.last = None
                        self.history = []
                        self.trend.delete("all")
                        for view in self.maps:
                            view.empty_message = "测量已停止"
                        self.draw_frame()
                        self.state.set("测试已停止，原中间件已恢复（如有接管）")
                        self.notice.set("操作人员已停止采集；当前没有实时数据，可重新开始测量。")
                        if name == "disconnect":
                            self.connected = False
                        self.log_message("测量停止 / 恢复完成")
                    elif name == "quit":
                        if getattr(self,"close_timer",None):
                            self.root.after_cancel(self.close_timer)
                            self.close_timer=None
                        self.root.destroy()
                        return
                self._buttons()
        except queue.Empty:
            pass
        if self.active and not self.busy and self.last_arrival and time.monotonic()-self.last_arrival > 3:
            self.layout.windows["tof"].show_rate("断流", live=True)
            self.state.set("数据超过 3 秒未更新；显示值已过期，请停止或检查板端")
            self.cancel_capture()
        self.root.after(5, self._drain)

    def select_zone(self, index):
        if index != self.selected:
            self.history = []
        self.selected = index
        self.draw_frame()

    def matching_calibration(self):
        if self.tri.enabled or self.iic_preview or not self.last or not self.calibration:
            return None
        try:
            validate_calibration(self.calibration, self.last)
            return self.calibration
        except (KeyError, TypeError, ValueError) as error:
            self.calibration_note.set("校正未应用：" + str(error))
            return None

    def draw_frame(self):
        if not self.last:
            if hasattr(self, "metrics"):
                self.update_metrics()
            for view in self.maps:
                view.frame = None
                view.bounds = None
                view.draw()
            return
        self.update_metrics()
        try:
            low, high = float(self.scale_min.get()), float(self.scale_max.get())
            if not math.isfinite(low) or not math.isfinite(high) or high <= low:
                return
        except ValueError:
            return
        f = self.last
        good = usable(f, f["config"]["threshold"])
        if self.tri.enabled:
            good = f["valid"]
        table = self.matching_calibration()
        if f["warning_flags"] == 8 and f["flags"] & 1:
            # Keep diagnostic raw pixels visible; Capture/exports still use strict usable().
            good = [v and s >= f["config"]["threshold"] and d > 0
                    for v, s, d in zip(f["valid"], f["snr"], f["distance_mm"])]
        corrected = corrected_distances(table, f) if table else list(f["distance_mm"])
        if table:
            covered = sum(v is not None for v in table["offset_mm"])
            self.calibration_note.set("校正表匹配 · %d/%d 区域%s" % (
                covered, len(good), " · 已启用" if self.use_calibration.get() else " · 未启用"))
        elif not self.calibration:
            self.calibration_note.set("未加载校正表")
        tab = self.tabs.index(self.tabs.select())
        if tab == 0:
            self.maps[0].set_frame(f, f["distance_mm"], good, low, high, self.selected)
        elif tab == 1:
            enabled = bool(table and self.use_calibration.get())
            self.maps[1].label = "校正距离 [mm]" if enabled else "未启用匹配校正表 · 当前为原始距离"
            self.maps[1].set_frame(f, corrected if enabled else f["distance_mm"], good, low, high, self.selected)
        elif tab == 2:
            self.maps[2].set_frame(f, f["snr"], good, 0, 40, self.selected)
        elif tab == 3:
            offsets = table["offset_mm"] if table else [None]*len(good)
            self.maps[3].set_frame(f, offsets, [v is not None for v in offsets], -50, 50, self.selected)
        else:
            signal = f.get("signal")
            available = bool(f.get("signal_present") and signal is not None and len(signal)==len(good))
            self.maps[4].label = "光子强度 signal（原始值，非 SNR）" if available else "当前驱动未提供 signal 强度"
            values = signal if available else [None]*len(good)
            peak = max((v for v in values if v is not None), default=1)
            self.maps[4].set_frame(f, values, [available and v for v in good], 0, max(1, peak), self.selected)
        i = self.selected
        row, col = divmod(i, f["cols"])
        offset = table["offset_mm"][i] if table else None
        raw_mm = "—" if self.tri.enabled and not good[i] else "%.2f mm" % f["distance_mm"][i]
        self.zone_text.set("区域 row=%d col=%d · 原始 %s · SNR=%d · %s · 偏移 %s · 校正 %s" % (
            row, col, raw_mm, f["snr"][i], "有效" if good[i] else "无效",
            "%.2f mm" % offset if offset is not None else "未校正",
            "%.2f mm" % corrected[i] if offset is not None else "—"))
        if self.report_cache and i < len(self.report_cache["zones"]):
            z = self.report_cache["zones"][i]
            self.zone_text.set(self.zone_text.get() + "\n采样统计：有效率 %.1f%% · 均值 %s mm · 标准差 %s mm" % (
                100*z["valid_fraction"], "%.2f" % z["mean_mm"] if z["mean_mm"] is not None else "—",
                "%.2f" % z["std_mm"] if z["std_mm"] is not None else "—"))
        signal = f.get("signal")
        if f.get("signal_present") and signal is not None:
            self.zone_text.set(self.zone_text.get()+f" · signal强度={signal[i]}")
        self.zone_text.set(self.zone_text.get()+" · 总线="+f["config"]["bus"].upper())
        self.draw_trend()

    def draw_trend(self):
        self.trend.delete("all")
        values = [v for v in self.history if v is not None]
        if not values:
            return
        w, h = self.trend.winfo_width(), self.trend.winfo_height()
        low, high = min(values)-2, max(values)+2
        pts = []
        for i, value in enumerate(self.history):
            if value is None:
                if len(pts) >= 4:
                    self.trend.create_line(*pts, fill="#40c6b1", width=2)
                pts = []
                continue
            pts.extend((10+i*(w-20)/max(len(self.history)-1, 1), h-8-(value-low)/(high-low)*(h-30)))
        if len(pts) >= 4:
            self.trend.create_line(*pts, fill="#40c6b1", width=2)
        self.trend.create_text(10, 10, anchor="w", text="所选区域原始距离趋势 · %.1f..%.1f mm" % (low, high), fill="#c4d9ed")

    def begin_capture(self):
        try:
            if not self.last or time.monotonic()-self.last_arrival > 3:
                raise ValueError("没有新鲜测量数据")
            fraction, std = float(self.min_valid.get())/100, float(self.max_std.get())
            if not math.isfinite(fraction) or not 0 < fraction <= 1 or not math.isfinite(std) or std <= 0:
                raise ValueError("有效率及标准差门限无效")
            geometry = "map" if self.geometry.get() == "导入参考距离矩阵" else "center"
            if geometry == "map" and self.reference_shape != (self.last["rows"], self.last["cols"]):
                raise ValueError("参考矩阵行列数与当前分辨率不匹配")
            self.capture = Capture(self.last["config"], self.last["sensor_id"], int(self.samples.get()),
                                   float(self.distance.get()), geometry, self.reference,
                                   min_valid_fraction=fraction, max_std_mm=std)
            self.completed = None
            self.report_cache = None
            self.progress.configure(maximum=self.capture.target_count, value=0)
            self.summary.set("采样开始，固定目标位置；完成后导出报告。")
            self._buttons()
        except ValueError as error:
            messagebox.showerror("采样参数", str(error))

    def cancel_capture(self):
        if self.capture:
            self.capture = None
            self.summary.set("采样已取消；请重新开始完整采样。")
        self._buttons()

    def toggle_calibration(self):
        self.draw_frame()
        if self.completed:
            self.show_report(log=False)

    def show_report(self, log=True):
        if not self.completed:
            return
        table = self.matching_calibration()
        report = self.completed.report(table if self.use_calibration.get() else None)
        self.report_cache = report
        def number(value):
            return "—" if value is None else "%.2f" % value
        stds = [z["std_mm"] for z in report["zones"] if z["reference_mm"] is not None and z["std_mm"] is not None]
        self.summary.set("完成 %d 帧 · ROI有效率 %.1f%% · 平均标准差 %s mm · 原始偏差 %s mm · 区域均值RMSE %s mm · 校正RMSE %s mm" % (
            report["frames"], 100*report["roi_valid_fraction"], number(statistics.mean(stds) if stds else None),
            number(report["roi_mean_bias_mm"]), number(report["roi_rmse_mm"]), number(report["corrected_roi_rmse_mm"])))
        if self.calibration_source is self.completed:
            self.summary.set(self.summary.get() + "\n当前为拟合用数据；请换一个已知距离进行独立验证。")
        if log:
            self.log_message("采样完成；在不同距离重新采样可独立评估校正效果。")

    def load_reference(self):
        path = filedialog.askopenfilename(title="选择各区域参考斜距矩阵（mm）", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            with open(path, newline="", encoding="utf-8-sig") as f:
                rows = [[float(v) for v in row] for row in csv.reader(f) if row]
            if not rows or any(len(row) != len(rows[0]) for row in rows):
                raise ValueError("CSV 必须是规则矩阵，无表头")
            self.reference = [v for row in rows for v in row]
            self.reference_shape = (len(rows), len(rows[0]))
            self.geometry.set("导入参考距离矩阵")
            self.reference_note.set("已导入 %d×%d 参考矩阵：%s" % (len(rows), len(rows[0]), Path(path).name))
        except (ValueError, OSError) as error:
            messagebox.showerror("参考矩阵", str(error))

    def build_calibration(self):
        try:
            self.calibration = self.completed.build_calibration()
            self.calibration_source = self.completed
            self.use_calibration.set(True)
            self.toggle_calibration()
            self.log_message("已生成软件偏移表；当前采样用于拟合，请另换距离验证。")
        except ValueError as error:
            messagebox.showerror("校正表", str(error))

    def load_calibration(self):
        path = filedialog.askopenfilename(filetypes=[("校正表 JSON", "*.json")])
        if path:
            try:
                candidate = json.loads(Path(path).read_text(encoding="utf-8"))
                if not self.last:
                    raise ValueError("请先开始测量，以核对模块和配置")
                validate_calibration(candidate, self.last)
                self.calibration = candidate
                self.calibration_source = None
                self.use_calibration.set(True)
                self.toggle_calibration()
            except (OSError, ValueError, KeyError, TypeError) as error:
                messagebox.showerror("校正表", str(error))

    def save_calibration(self):
        if not self.calibration:
            messagebox.showinfo("校正表", "尚未生成校正表")
            return
        path = filedialog.asksaveasfilename(defaultextension=".json", initialfile="tmf8829_offsets.json")
        if path:
            try:
                Path(path).write_text(json.dumps(self.calibration, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
                self.log_message("校正表已保存：" + path)
            except OSError as error:
                messagebox.showerror("保存失败", str(error))

    def export_report(self):
        if not self.completed:
            messagebox.showinfo("采样报告", "请先完成采样")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="distance_report.csv")
        if not path:
            return
        try:
            table = self.matching_calibration() if self.use_calibration.get() else None
            report = self.completed.report(table)
            target = Path(path)
            with target.open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=list(report["zones"][0]))
                writer.writeheader()
                writer.writerows(report["zones"])
            target.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            self.log_message("已导出采样报告：" + path)
        except (OSError, ValueError, KeyError) as error:
            messagebox.showerror("导出失败", str(error))

    def export_frame(self):
        if not self.last or time.monotonic()-self.last_arrival > 3:
            messagebox.showinfo("帧导出", "没有新鲜数据")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="tof_frame.csv")
        if not path:
            return
        try:
            frame = self.last
            table = self.matching_calibration() if self.use_calibration.get() else None
            corrected = corrected_distances(table, frame) if table else frame["distance_mm"]
            good = usable(frame, frame["config"]["threshold"])
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(["row", "col", "raw_mm", "corrected_mm", "valid_peak", "usable", "snr", "offset_mm", "correction_applied", "signal", "signal_present"])
                for i, raw in enumerate(frame["distance_mm"]):
                    offset = table["offset_mm"][i] if table else None
                    hide = self.tri.enabled and not frame["valid"][i]
                    writer.writerow([i//frame["cols"], i%frame["cols"], None if hide else raw, None if hide else corrected[i], int(frame["valid"][i]),
                                     int(good[i]), frame["snr"][i], offset, int(offset is not None),
                                     frame["signal"][i] if frame.get("signal_present") else None, bool(frame.get("signal_present"))])
            metadata = {k: v for k, v in frame.items() if k not in ("distance_mm", "range_uq2", "valid", "snr")}
            metadata.update(calibration_applied=bool(table), calibration=table,
                            display_rotation_clockwise_degrees=int(self.tof_rotation.get().rstrip("°")),
                            display_mirror_horizontal=self.tof_mirror_horizontal.get(),
                            display_transform_order="native horizontal mirror, then clockwise rotation",
                            exported_orientation="native sensor row/col")
            Path(path).with_suffix(".json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            self.log_message("已导出原始/校正距离和帧元数据：" + path)
        except (OSError, ValueError) as error:
            messagebox.showerror("导出失败", str(error))

    def toggle_iic_preview(self):
        if self.iic_preview:
            self.stop_iic_preview()
            return
        if self.busy or self.active or self.connected or (self.worker.client and self.worker.client.session) or self.rtsp_worker.generation is not None:
            messagebox.showinfo("连接所选模块", "请先断开测距控制或停止当前采集。", parent=self.root)
            return
        try:
            config = self.read_iic_config()
        except ValueError as error:
            messagebox.showerror("参数错误", str(error), parent=self.root)
            return
        self.start_iic_preview(config)

    def preview_maintenance_ready(self, action):
        if self.busy:
            message = "请等待当前操作完成。"
        elif self.iic_preview:
            message = "请先停止当前预览，等待板端恢复。"
        elif self.connected or (self.worker.client and self.worker.client.session):
            message = "请先点击「断开并恢复」，结束测距控制连接。"
        elif self.rtsp_worker.generation is not None:
            message = "请先点击「停止 RGB」，释放相机预览。"
        elif self.active:
            message = "请先停止当前采集。"
        else:
            return True
        messagebox.showinfo(action, message, parent=self.root)
        return False

    @staticmethod
    def parallel_summary(results):
        return "  ·  ".join(f"{parallel_rate.NAMES[key]} {row['hz']:.2f} Hz" for key, row in results.items())

    def clear_frequency(self):
        for window in self.layout.windows.values():
            window.show_rate()
            window.show_rate(live=True)
        self.frequency_label.configure(foreground=COLORS["text"])
        self.frequency_text.set("  ·  ".join(
            f"{name} ≥1600 Hz" if key == "imu" else f"{name} 15 Hz"
            for key, name in parallel_rate.NAMES.items() if key in self.modules()))
        self.frequency_time.set(f"{parallel_rate.SECONDS} 秒")
        self.frequency_progress["value"] = 0

    def start_parallel(self):
        if self.ssh_action == "parallel_rate" or self.rate_job:
            self.parallel_cancel.set()
            self.frequency_text.set("正在停止测试…")
            self._buttons()
            return
        if self.connection_mode.get() != SOC_V11 or not self.modules() or self.busy:
            return
        if not self.iic_preview and not self.preview_maintenance_ready("频率测试"):
            return
        try:
            config = self.iic_preview.config if self.iic_preview else self.read_iic_config()
        except ValueError as error:
            messagebox.showerror("参数错误", str(error), parent=self.root)
            return
        self.parallel_cancel = threading.Event()
        self.rate_autostop = self.iic_preview is None
        self.rate_errors = {}
        if self.rate_results.states:
            self.rate_results.states.clear()
            self.sidebar.event_generate("<<NotebookTabChanged>>")
        self.clear_frequency()
        self.frequency_text.set("正在启动 · " + self.selected_label())
        self.frequency_progress["maximum"] = parallel_rate.SECONDS
        details = []
        if "tof" in self.modules():
            details.append(f"SPI {config['resolution']} / {config['accuracy']} / {config['period_ms']} ms")
        if "rgb" in self.modules():
            details.append("H.265 2304×1296")
        if "imu" in self.modules():
            details.append("IIC3 400 kHz")
        self.log_message(f"频率测试开始 · {self.selected_label()} · {parallel_rate.SECONDS} 秒 · "
                         + " · ".join(details), "accent")
        if self.iic_preview:
            self.measure_preview()
        else:
            self.start_ssh_action("parallel_rate", config)

    def measure_preview(self):
        preview, modules = self.iic_preview, self.modules()
        job = self.rate_job = self.parallel_cancel
        self.frequency_text.set("等待首帧 · 预热 3 秒")
        self.frequency_time.set(f"0 / {parallel_rate.SECONDS} 秒")
        self._buttons()

        def report(event, value):
            self.output.put(("frequency", (job, event, value)))

        def measure():
            try:
                result = parallel_rate.run(preview, modules, report, job)
            except Exception as error:
                report("error", str(error) or "采集异常")
            else:
                report("result", result)

        threading.Thread(target=measure, daemon=True).start()

    def frequency_event(self, event, data):
        if event == "parallel_missing":
            key, error = data
            self.rate_errors[key] = error
            self.layout.windows[key].show_rate("未完成", COLORS["danger"])
            self.log_message(f"{parallel_rate.NAMES[key]} · {error} · 其余模块继续测试", "danger")
            self.frequency_text.set("部分模块未启动 · 其余模块重新计时")
            self.frequency_progress["value"] = 0
            self.frequency_time.set(f"0 / {parallel_rate.SECONDS} 秒")
            return
        if event == "parallel_progress":
            elapsed, seconds, rows = data
            self.frequency_progress["value"] = elapsed
            self.frequency_time.set(f"{int(elapsed)} / {seconds} 秒")
            self.frequency_text.set("部分测试中" if self.rate_errors else "频率测试中")
            for key, row in rows.items():
                self.layout.windows[key].show_rate(f"{row['hz']:.2f} Hz · 测试中", COLORS["accent"])
            self.log_message(f"{int(elapsed)} 秒 · " + self.parallel_summary(rows))
            return
        self.finish_frequency(data if event == "result" else {}, data if event == "error" else "")

    def finish_frequency(self, rows, error="", *, release=True):
        self.rate_job = None
        cancelled = self.parallel_cancel.is_set()
        complete = set(rows) == set(self.modules()) and not error and not self.rate_errors
        verdict = ("已取消" if cancelled else "未完成" if not complete else
                   "通过" if all(row["passed"] for row in rows.values()) else "未通过")
        tone = "success" if verdict == "通过" else "danger"
        self.frequency_label.configure(foreground=COLORS[tone])
        self.frequency_text.set(f"{self.selected_label()} · 频率测试{verdict}")
        if rows:
            self.frequency_progress["value"] = parallel_rate.SECONDS
            self.frequency_time.set(f"{parallel_rate.SECONDS} / {parallel_rate.SECONDS} 秒")
        for key, name in parallel_rate.NAMES.items():
            if key not in self.modules():
                continue
            row = rows.get(key)
            if not row:
                why = self.rate_errors.get(key) or error or "无完整数据"
                self.log_message(f"{name} · {verdict} · {why}", "danger")
                self.layout.windows[key].show_rate(verdict, COLORS["danger"])
                continue
            label = "通过" if row["passed"] else "未通过"
            tag = "success" if row["passed"] else "danger"
            target = "≥1600" if key == "imu" else "15"
            self.layout.windows[key].show_rate(f"{row['hz']:.2f} Hz · {label}", COLORS[tag])
            self.log_message(f"{name} · 接收 {row['hz']:.3f} Hz · 目标 {target} Hz · 板端 {row['board']:.3f} Hz · "
                             f"5 秒最低 {min(row['windows']):.2f} Hz · 跳变 {row['gaps']} · 告警 {row['warnings']} · {label}", tag)
        self.log_message(self.frequency_text.get() + (" · " + self.parallel_summary(rows) if rows else ""), tone)
        if release and self.rate_autostop and self.iic_preview and self.iic_preview.stopping is None:
            self.stop_iic_preview()
        else:
            self._buttons()

    def start_rate_check(self):
        mode = self.connection_mode.get()
        bus = PREVIEW_MODES.get(mode)
        if bus is None or self.modules() != VISION or not self.preview_maintenance_ready("帧率校验"):
            return
        label = "IIC" if bus == "i2c" else "SPI"
        host = self.host.get().strip()
        self.rate_results.begin(label, host)
        self.update_workspace()
        self.sidebar.select(self.test_page)
        self.sidebar.event_generate("<<NotebookTabChanged>>")
        signal = "关闭" if bus == "i2c" else "开启"
        self.log_message(f"{host} · {label} 帧率校验开始，光子强度{signal}，每档 120 秒。")
        self.start_ssh_action("rate", {"bus": bus})

    def remove_preview(self):
        if not self.preview_maintenance_ready("删除板端部署"):
            return
        from tools.iic_h265_preview.transport import BOARD_RUNTIME
        host = self.host.get().strip()
        if not host:
            self.notice.set("请先填写 RV1103 的 IP 地址。")
            return
        if self.modules() == {"imu"}:
            if messagebox.askyesno("删除 IMU 部署", f"只删除 {host} 上的 {BOARD_RUNTIME}/imu_stream.sh？",
                                   default=messagebox.NO, parent=self.root):
                self.start_ssh_action("imu_remove")
            return
        if not messagebox.askyesno("删除板端部署",
                f"确定删除 {host} 上的 {BOARD_RUNTIME}/ 及所有版本、IMU 脚本和报告吗？",
                default=messagebox.NO, parent=self.root):
            return
        self.start_ssh_action("remove")

    def forget_password(self):
        if not self.preview_maintenance_ready("忘记密码"):
            return
        host = self.host.get().strip()
        try:
            from tools.iic_h265_preview.ssh_dialog import ForgetPasswordDialog
            from tools.iic_h265_preview.ssh_setup import deployed_keys
            keys = deployed_keys(host)
            if not keys:
                self.notice.set("此地址没有已部署的开发板。仅验证过登录的密码可在 Windows 凭据管理器中移除。")
                return
            key = ForgetPasswordDialog(self.root, host, keys).result
            if key is None:
                return
            removed = ssh_credentials.forget(host, key)
            message = "已忘记此板密码" if removed else "本机未保存此板密码"
            self.notice.set(f"{message} · root@{host} · {key.fingerprint}")
            self.log_message(self.notice.get())
        except (ValueError, ImportError) as error:
            self.notice.set(str(error))
        except OSError:
            self.notice.set("无法删除此板密码，请检查 Windows 凭据管理器。")

    def verify_login(self):
        if self.preview_maintenance_ready("仅验证登录"):
            self.start_ssh_action("verify")

    def deploy_preview(self):
        if self.connection_mode.get() not in PREVIEW_MODES:
            self.notice.set("请先选择 SoC V1.1 或旧板预览模式。")
            return
        if not self.preview_maintenance_ready("一键部署并预览"):
            return
        try:
            config = self.read_iic_config()
        except ValueError as error:
            self.notice.set(str(error))
            return
        self.start_ssh_action("deploy", config)

    def start_iic_preview(self, config, session=None):
        explicit_mode = self.connection_mode.get() in PREVIEW_MODES
        if self.connection_mode.get() != SOC_V11:
            self.connection_mode.set(SPI_PREVIEW if config["bus"] == "spi" else IIC_PREVIEW)
        self.start_ssh_action("preview", config, session, explicit_mode=explicit_mode)

    def start_ssh_action(self, action, config=None, session=None, *, explicit_mode=True):
        host = self.host.get().strip()
        auto_port = self.auto_port.get()
        auto_camera = explicit_mode and self.auto_camera.get()
        self.restore_warnings = []
        self.ssh_action = action
        self.busy = True
        modules = self.modules() if self.connection_mode.get() == SOC_V11 and action in ("deploy", "preview", "rate", "parallel_rate") else None
        closing = self.parallel_cancel if action == "parallel_rate" else self.ssh_closing
        if action == "rate" and modules is not None:
            modules = VISION
        if modules and "imu" in modules and session is None:
            self.imu.reset()
        self.state.set(f"{SSH_ACTIONS[action]} · {host} · 正在连接…")
        self.notice.set("只验证 SSH 登录，不执行板端命令。" if action == "verify" else
                        "正在核对开发板身份。" if session is None else "正在复用已登录的 SSH 连接。")
        self._buttons()

        def report(name, value):
            self.output.put((name, value))

        def prompt(*details):
            reply = queue.Queue(maxsize=1)
            report("ssh_prompt", (details, reply))
            answer = reply.get()
            return None if self.ssh_closing.is_set() else answer

        def work():
            result, error, cancelled = None, None, False
            try:
                from tools.iic_h265_preview import ssh_setup
                try:
                    result = ssh_setup.perform(action, host, config, prompt, report, closing,
                                               session, auto_port=auto_port, auto_camera=auto_camera, modules=modules)
                except ssh_setup.Cancelled as exc:
                    error, cancelled = str(exc), True
            except (ImportError, ValueError, RuntimeError, FileNotFoundError) as exc:
                error = str(exc) or "SSH 操作未完成，请核对板卡状态。"
            except TimeoutError as exc:
                error = str(exc) if "超时" in str(exc) else "SSH 操作超时，请核对 IP、网络和板端状态。"
            except ConnectionRefusedError:
                error = "SSH 连接被拒绝，请核对 IP 和开发板的 22 端口。"
            except OSError as exc:
                error = f"连接或文件操作失败，请核对地址、网络和本机文件权限。{exc}"
            except Exception as exc:
                # A backend error must not strand the UI in the busy state or expose a secret.
                error = f"SSH 操作异常（{type(exc).__name__}），请核对连接后重试。"
            finally:
                report("ssh_done", (result, error, cancelled))

        threading.Thread(target=work, daemon=True).start()

    def show_ssh_prompt(self, details, reply):
        answer = None
        try:
            if not self.ssh_closing.is_set():
                from tools.iic_h265_preview.ssh_dialog import LoginDialog
                dialog = LoginDialog(self.root, SSH_ACTIONS[self.ssh_action], *details)
                answer, dialog.result = dialog.result, None
        finally:
            reply.put(answer)

    def finish_ssh(self, result, error, cancelled):
        action, self.ssh_action = self.ssh_action, None
        self.busy = False
        if action == "parallel_rate" and error:
            if cancelled:
                self.parallel_cancel.set()
            self.finish_frequency({}, error, release=False)
        if action == "rate":
            self.rate_results.finish(error)
            if not error and self.rate_results.states[0] != "通过":
                error = "未收到两档通过结果，请核对帧率校验卡片。"
        if error:
            suffix = "已取消" if cancelled else "未完成"
            self.state.set(SSH_ACTIONS[action] + " · " + suffix)
            self.notice.set(error)
            if action in ("deploy", "preview") and "imu" in self.modules():
                self.imu.reset()
                self.imu.tell("启动未完成，请查看上方提示。", "warn")
        elif action == "parallel_rate":
            self.show_iic_preview(result)
            self.measure_preview()
        elif action in ("deploy", "preview"):
            self.clear_frequency()
            self.show_iic_preview(result)
        elif action == "imu_remove":
            self.state.set("IMU 文件已删除" if result else "板端没有 IMU 部署")
            self.notice.set("RGB 和 ToF 部署保持不变。")
        elif action == "verify":
            self.state.set("SSH 登录验证通过")
            self.notice.set(result)
        elif action == "rate":
            self.state.set("帧率校验通过")
            self.notice.set("15 Hz 和 30 Hz 两档帧率校验均通过。")
        else:
            self.state.set("板端部署已删除" if result else "板端没有一键部署文件")
            self.notice.set("需要预览时，请点击「一键部署并预览」。")
        if self.restore_warnings:
            self.notice.set(" · ".join([self.notice.get(), *self.restore_warnings]))
        self.log_message(" · ".join(filter(None, (self.state.get(), self.notice.get()))))
        if self.close_after_preview:
            self.close()

    def show_iic_preview(self, preview):
        self.iic_preview = preview
        self.preview_state = None
        config = preview.config
        self.iic_previous_controls = (self.vars["bus"].get(), self.bus_note.get(), self.readback_text.get())
        selected = preview.modules
        if "tof" in selected:
            for key, value in self.iic_preview.config.items():
                self.vars[key].set(str(value))
        for widget in self.parameter_widgets:
            widget.configure(state="disabled")
        self.active = True
        self.stop_reason = None
        self.clear_iic_frames("等待 ToF 数据")
        self.tof_rotation.set(CURRENT_INSTALLATION["tof_rotation"])
        self.rgb_rotation.set(CURRENT_INSTALLATION["rgb_rotation"])
        self.tof_mirror_horizontal.set(CURRENT_INSTALLATION["tof_mirror"])
        self.rotate_tof()
        self.reset_rgb_view()
        bus = config["bus"].upper()
        signal = "开启" if config["bus"] == "spi" else "关闭"
        port_state = "临时启用" if preview.session.port else "沿用原端口"
        camera = preview.session.camera
        camera_note = (f"\n已接管 rkipc（原 PID {camera.pid}），断开后恢复"
                       if camera else "")
        if "imu" in selected:
            self.imu.attach(preview.session.imu)
        elif "imu" in preview.failures:
            self.imu.tell(preview.failures["imu"], "error")
        self.bus_note.set(f"{bus} ToF · {port_state} · signal {signal}{camera_note}")
        self.readback_text.set("等待 ToF 寄存器读回与 IPC 首帧")
        self.state.set(f"{self.selected_label(selected)} · 正在等待所选模块数据…")
        self.notice.set("")
        self.rgb_status.set("等待首帧 · 2304×1296 H.265")
        self.refresh_preview_state(preview)

    def refresh_preview_state(self, preview):
        """Keep failed tiles visible and judge readiness by the surviving streams."""
        if self.busy or not self.active:
            return
        ready = self.ready_modules() and not preview.recovering
        state = (preview.modules, ready, preview.recovering, tuple(preview.failures))
        if self.preview_state == state:
            return
        self.preview_state = state
        active = self.selected_label(preview.modules)
        if not preview.failures:
            if ready and "tof" not in preview.modules:
                self.state.set(active + " · 已连接")
            self._buttons()
            return
        if "rgb" in preview.failures:
            self.rgb_last = None
            self.rgb_arrivals.clear()
            self.rgb_presented_times.clear()
            self.rgb_status.set("RGB 未启动 · " + preview.failures["rgb"])
            self.draw_rgb()
        if "tof" in preview.failures:
            if self.capture:
                self.cancel_capture()
            self.last = self.last_ns = None
            self.last_arrival = 0
            self.tof_pairs.clear()
            self.history.clear()
            self.trend.delete("all")
            for view in self.maps:
                view.empty_message = "ToF 未启动"
                view.empty_reason = preview.failures["tof"]
            self.readback_text.set("ToF 未启动，未收到参数读回")
            self.bus_note.set("ToF · " + preview.failures["tof"])
            self.draw_frame()
        elif "tof" in preview.modules and not self.last:
            self.bus_note.set("SPI ToF · 等待独立采集")
        text = active + (" · 采集中" if ready else " · 等待首帧")
        self.state.set(text)
        self.notice.set("  ".join([self.failure_text(preview), *self.restore_warnings]))
        if ready:
            self.log_message(active + " 继续采集。")
        self._buttons()

    @staticmethod
    def failure_text(preview):
        return "  ".join(parallel_rate.NAMES[key] + " 未启动 · " + detail
                         for key, detail in preview.failures.items())

    def clear_iic_frames(self, text):
        for window in self.layout.windows.values():
            window.show_rate(live=True)
        self.last = self.rgb_last = None
        self.tof_pairs.clear()
        self.history = []
        self.last_ns = None
        self.last_arrival = 0
        self.frame_intervals = []
        self.rgb_arrivals = []
        self.rgb_presented_times.clear()
        self.trend.delete("all")
        for view in self.maps:
            view.empty_message = text
            view.empty_reason = ""
        self.draw_frame()
        self.draw_rgb()

    def stop_iic_preview(self):
        if self.iic_preview.stopping is None:
            if self.rate_job:
                self.parallel_cancel.set()
                self.finish_frequency({}, "操作员停止采集", release=False)
            self.iic_preview.request_stop()
            self.active = False
            self.busy = True
            if "imu" in self.modules() and not self.iic_next_config:
                self.imu.reset()
                self.imu.tell("正在停止 IMU，等待确认 IIC3 已恢复…")
            self.clear_iic_frames("正在停止预览")
            self.state.set("正在应用 ToF 参数，等待板端释放采集…" if self.iic_next_config else "正在停止所选模块，等待板端退出…")
            self._buttons()

    def poll_iic_preview(self):
        preview = self.iic_preview
        now = time.monotonic()
        status = preview.status
        if status is None:
            self.refresh_preview_state(preview)
            if preview.stopping is not None and now - preview.stopping > (55 if preview.recovering else 8):
                preview.last_error = "停止超时，已断开 SSH，请核对板端采集状态。"
                status = -1
            elif not self.ready_modules() and not self.busy and now - preview.started > 35:
                self.notice.set("首帧未就绪 · " + (preview.last_error or "请检查板端和网络"))
            if status is None:
                return
        if self.rate_job:
            self.finish_frequency({}, preview.last_error or "采集提前退出", release=False)
            self.parallel_cancel.set()
        preview.request_stop()
        self.iic_preview = None
        self.active = self.busy = False
        expected = status in (0, 143)
        next_config, self.iic_next_config = self.iic_next_config, None
        label = self.selected_label(preview.modules) if self.connection_mode.get() == SOC_V11 else "双路预览"
        self.stop_reason = label + (" 已停止" if expected else " 已退出（SSH %d）" % status)
        if "imu" in self.modules() and not (next_config and expected and not self.close_after_preview):
            self.imu.reset()
            self.imu.tell("已停止 · 暂无实时数据" if expected else (preview.last_error or "采集中断"), "info" if expected else "error")
        self.notice.set("当前无实时画面。" if expected else (preview.last_error or "请检查板卡地址、SSH 和采集设备占用状态。"))
        self.state.set(self.stop_reason)
        self.log_message(self.stop_reason + " · " + self.notice.get())
        bus, bus_note, readback = self.iic_previous_controls
        self.vars["bus"].set(bus)
        if preview.readback:
            from tools.iic_h265_preview.transport import MEASUREMENT_FIELDS
            for key in MEASUREMENT_FIELDS:
                if self.vars[key].get() == str(preview.readback[key]):
                    self.vars[key].set(str(preview.config[key]))
        for widget in self.parameter_widgets:
            widget.configure(state="readonly" if isinstance(widget, ttk.Combobox) else "normal")
        self.bus_note.set(bus_note)
        self.readback_text.set(readback)
        self.clear_iic_frames("预览已停止")
        self._buttons()
        if next_config and expected and not self.close_after_preview:
            self.start_iic_preview(next_config, preview.session)
        elif preview.session.port is not None or preview.session.camera is not None or preview.session.imu is not None:
            self.busy = True
            self.ssh_action = "release"
            exit_error = "" if expected else self.notice.get()
            self.state.set("预览已退出，正在恢复采集前的状态…")
            self._buttons()

            def release():
                try:
                    preview.session.close()
                finally:
                    self.output.put(("resources_released", exit_error))

            threading.Thread(target=release, daemon=True).start()
        else:
            threading.Thread(target=preview.session.close, daemon=True).start()
            if self.close_after_preview:
                self.close()

    def close(self):
        if self.tri.job:
            self.tri.closing = True
            self.tri.stop()
            return
        if self.tri.enabled:
            self.tri.cancel_scan()
        self.ssh_closing.set()
        self.parallel_cancel.set()
        if self.ssh_action:
            self.close_after_preview = True
            self.state.set("等待板端操作结束后关闭…")
            return
        if self.iic_preview:
            self.close_after_preview = True
            self.stop_iic_preview()
            return
        if self.close_after_preview and self.restore_warnings:
            messagebox.showwarning("未确认恢复", "\n".join(self.restore_warnings), parent=self.root)
        self.rtsp_worker.stop()
        self.cancel_capture()
        self.busy = True
        self._buttons()
        self.state.set("正在停止测量并恢复中间件…")
        self.worker.commands.put(("quit", ()))
        if getattr(self,"close_timer",None):
            self.root.after_cancel(self.close_timer)
        self.close_timer=self.root.after(30000, self.close_timeout)

    def open_sync_startup(self):
        import subprocess
        import sys
        if self.active or self.busy or self.rtsp_worker.generation is not None:
            messagebox.showinfo("同步采集", "请先停止当前采集和 RGB 预览。", parent=self.root)
            return
        dialog = Path(__file__).resolve().parents[1] / "自研RV1103/08_同步中间件交付/RV1103_RGB_TOF_SYNC_V1.3.1_20261117/host/startup_dialog.py"
        if not dialog.is_file():
            messagebox.showinfo("同步采集", "请从同步中间件交付包打开重新标定工具。", parent=self.root)
            return
        subprocess.Popen([sys.executable, str(dialog)])

    def start_rtsp_rgb(self):
        if self.active and self.worker.rgb_available:
            messagebox.showinfo('RGB', '当前原生 RGB 已运行，请先停止该采集，再启动独立 RTSP 预览')
            return
        self.rgb_last = None
        self.rgb_arrivals = []
        self.draw_rgb()
        self.rgb_status.set("正在连接 RTSP，相机预览独立于 ToF")
        self.rtsp_worker.start(self.rtsp_url.get().strip())

    def stop_rtsp_rgb(self):
        self.rtsp_worker.stop()
        self.rgb_last = None
        self.draw_rgb()
        self.rgb_status.set("RGB 预览已停止；ToF 状态保持不变")

    def close_timeout(self):
        self.close_timer=None
        if self.root.winfo_exists():
            self.log_message("恢复请求尚未完成；网络中断时板端会话超时会执行恢复。")
            self.busy = False
            self._buttons()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--settings", default=str(Path(__file__).with_name("connection.json")))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--iic-h265-preview", action="store_true", help="在原工作台启动 RV1103 双路预览")
    modes.add_argument("--imu", action="store_true", help="只勾选 IMU，不自动连接开发板")
    args = parser.parse_args()
    settings_path = Path(args.settings)
    settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    if not args.imu and not args.iic_h265_preview:
        settings.setdefault("profile", TRI)
    root = tk.Tk()
    app = App(root, settings)
    if args.iic_h265_preview:
        app.connection_mode.set(IIC_PREVIEW)
        app._buttons()
        root.after_idle(app.toggle_iic_preview)
    if args.imu:
        app.connection_mode.set(SOC_V11)
        for key, var in app.module_vars.items():
            var.set(key == "imu")
        app._buttons()
    root.mainloop()


if __name__ == "__main__":
    main()
