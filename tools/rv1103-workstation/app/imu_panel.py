"""Six-axis IMU panel for the shared RV1103 workstation."""
import csv
import math
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk

from theme import COLORS
from tools.iic_h265_preview.imu import CLOCK, TARGET, Sample


AXES = (("X", "#1766ce", "#62b5ff"), ("Y", "#008671", "#38d5b9"), ("Z", "#b56107", "#ffc36c"))

SAMPLE_PATH = Path(__file__).with_name("imu_example.csv")


def example_samples():
    with SAMPLE_PATH.open(encoding="ascii", newline="") as stream:
        return tuple(Sample(int(i), float(up), int(status, 16), tuple(map(int, raw)))
                     for i, up, status, *raw in list(csv.reader(stream))[1:])


def frequencies(frames):
    """Average six-axis samples per second on each clock, independent of FIFO batching."""
    first, last = frames[0], frames[-1]
    samples = last.sequence - first.sequence

    def hz(seconds):
        return f"{samples / seconds:.2f}" if seconds >= .5 else "—"

    board = hz(last.uptime - first.uptime)
    host = hz(last.batch.received - first.batch.received) if first.batch and last.batch else "—"
    return board, host


class AxisGraph(ttk.Frame):
    def __init__(self, parent, gyro, select):
        super().__init__(parent, style="Card.TFrame", padding=12)
        self.gyro, self.select = gyro, select
        self.dpi = max(1.0, float(self.tk.call("tk", "scaling")) * .75)
        self.side = side = ttk.Frame(self, style="Card.TFrame", padding=(4, 2, 16, 2))
        side.pack(side="left", fill="y")
        title = "角速度  ·  °/s" if gyro else "加速度  ·  g"
        ttk.Label(side, text=title, style="Card.TLabel",
                  font=("Microsoft YaHei UI", 12, "bold")).grid(row=0, columnspan=2, sticky="w")
        self.values = []
        for i, (axis, ink, _) in enumerate(AXES, 1):
            side.rowconfigure(i, weight=1)
            ttk.Label(side, text=axis, foreground=ink, style="Card.TLabel",
                      font=("Segoe UI", 12, "bold")).grid(row=i, column=0, sticky="w")
            v = tk.StringVar(value="—")
            self.values.append(v)
            ttk.Label(side, textvariable=v, style="Card.TLabel", width=9, anchor="e",
                      font=("Consolas", 16, "bold")).grid(row=i, column=1, sticky="e")
        self.compact = False
        self.strip = ttk.Frame(self, style="Card.TFrame")
        ttk.Label(self.strip, text=title, style="Card.TLabel",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(side="left", padx=(0, 6))
        for (axis, ink, _), v in zip(AXES, self.values):
            item = ttk.Frame(self.strip, style="Card.TFrame")
            item.pack(side="left", expand=True)
            ttk.Label(item, text=axis, foreground=ink, style="Card.TLabel",
                      font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 3))
            ttk.Label(item, textvariable=v, style="Card.TLabel", foreground=ink,
                      font=("Consolas", 11, "bold")).pack(side="left")
        self.canvas = tk.Canvas(self, highlightthickness=0, background=COLORS["plot"], width=100, height=100)
        self.canvas.pack(fill="both", expand=True)
        self.data = self.points = ()
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Map>", lambda _: self.draw())
        self.canvas.bind("<Button-1>", self.pick)
        self.canvas.bind("<B1-Motion>", self.pick)
        self.update_samples((), False, None)

    def layout(self, solo, strip=True):
        self.compact = not solo
        self.configure(padding=12 if solo else (8, 4))
        self.strip.pack_forget()
        self.side.pack_forget()
        if solo:
            self.side.pack(before=self.canvas, side="left", fill="y")
        elif strip:
            self.strip.pack(before=self.canvas, fill="x", pady=(0, 3))

    def pick(self, event):
        if self.marker is not None and self.data and len(self.points) == len(self.data):
            self.select(min(range(len(self.points)), key=lambda n: abs(self.points[n] - event.x)))

    def update_samples(self, frames, delta, marker):
        self.data, self.delta, self.marker = frames, delta, marker
        self.canvas.configure(cursor="crosshair" if marker is not None else "")
        chosen = frames[marker if marker is not None else -1] if frames else None
        for i, value in enumerate(self.values):
            value.set("—" if not chosen else (f"{chosen.gyro[i]:+.3f}" if self.gyro else f"{chosen.accel[i]:+.4f}"))
        self.draw()

    def draw(self):
        c = self.canvas
        if not c.winfo_viewable():
            return
        w, h = c.winfo_width(), c.winfo_height()
        c.delete("all")
        self.points = ()
        if w < 65 or h < 26:
            return
        left, right, top, bottom = 78, w - 24, 31, h - 27
        if self.compact:
            left, right, top, bottom = 65, w - 24, 12, h - 22
        left, right = round(left * self.dpi), w - round(24 * self.dpi)
        top, bottom = round(top * self.dpi), h - round((22 if self.compact else 27) * self.dpi)
        short = h < 86 * self.dpi or w < 210 * self.dpi
        if short:
            left, right, top, bottom = 5, w - 5, round(16 * self.dpi), h - 4
        if not self.data:
            for j in range(5):
                y = top + j * (bottom - top) / 4
                c.create_line(left, y, right, y, fill="#22364d")
            c.create_text(w / 2, h / 2, text=("角速度" if self.gyro else "加速度") + " · 暂无数据", fill="#9eb4cf", font=("Microsoft YaHei UI", 11))
            return
        series = list(zip(*(s.gyro if self.gyro else s.accel for s in self.data)))
        # Min/max envelopes keep short peaks visible without sending every raw
        # point to Tk. The value labels and cursor always use actual readings.
        offsets = [row[0] if self.delta else 0 for row in series]
        series = [tuple(x - offset for x in row) for row, offset in zip(series, offsets)]
        extent = max(max(map(abs, row)) for row in series)
        envelopes = []
        if self.data[0].extrema:
            start, factor = (0, .00875) if self.gyro else (3, .000061)
            for i, offset in enumerate(offsets, start):
                limits = [(s.extrema[i][0] * factor - offset, s.extrema[i][1] * factor - offset)
                          for s in self.data]
                extent = max(extent, -min(a for a, _ in limits), max(b for _, b in limits))
                envelopes.append(limits)
        lower = (0.1 if self.gyro else .001) if self.delta else (2.0 if self.gyro else 1.0)
        step = 10 ** math.floor(math.log10(max(lower, extent))) / 2
        scale = max(lower, math.ceil(extent * 1.08 / step) * step)
        span = max(5.0, self.data[-1].uptime - self.data[0].uptime)
        self.points = [right + (s.uptime - self.data[-1].uptime) * (right - left) / span for s in self.data]
        fg = "#a9bed6"
        if not self.compact and not short:
            c.create_text(13, 14, anchor="w", fill=fg, font=("Microsoft YaHei UI", 9),
                          text="相对首点的变化量" if self.delta else "三轴实测值")
            c.create_text(right, 14, anchor="e", text=f"{span:.1f} s", fill=fg, font=("Consolas", 10))
        if (self.compact and not self.strip.winfo_manager()) or (short and not self.compact):
            c.create_text(7, 2, anchor="nw", fill=fg, font=("Microsoft YaHei UI", 8),
                          text="角速度 °/s" if self.gyro else "加速度 g")
            top = max(top, round(20 * self.dpi))
        for j in range(0, 0 if short else 5, 2 if self.compact else 1):
            y = top + j * (bottom - top) / 4
            c.create_line(left, y, right, y, fill="#455e78" if j == 2 else "#253950")
            c.create_text(left - 8, y, anchor="e", fill=fg, text=f"{scale*(1-j/2):.4g}", font=("Consolas", 9))
        for j in range(0 if short else 6):
            x = left + j * (right - left) / 5
            c.create_line(x, top, x, bottom, fill="#253950", dash=(2, 5))
            c.create_text(x, h - 13, fill=fg, font=("Consolas", 8 if self.compact else 9), text=f"{(j-5)*span/5:.1f}")
        k = self.marker if self.marker is not None else -1
        if self.marker is not None:
            c.create_line(self.points[k], top, self.points[k], bottom, fill="#b4c6de", dash=(4, 3))
        center, unit = (top+bottom)/2, (bottom-top)/(2*scale)
        for i, (row, (_, _, color)) in enumerate(zip(series, AXES)):
            coords = [(x, center - v * unit) for x, v in zip(self.points, row)]
            if envelopes:
                trace = []
                for (x, y), (a, b) in zip(coords, envelopes[i]):
                    trace.extend((x, center - a * unit, x, center - b * unit, x, y))
                c.create_line(*trace, width=1.5, fill=color)
            elif len(coords) > 1:
                c.create_line(*coords, width=2, fill=color)
            x, y = coords[k]
            c.create_oval(x-4, y-4, x+4, y+4, fill=color, outline=COLORS["plot"])


class ImuPanel(ttk.Frame):
    """The same plots and data model expand into free space during an IMU-only test."""
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.stream = app, None
        self.refresh_id = None
        self.frames, self.marker, self.last_draw = (), None, 0
        self.delta = tk.BooleanVar(value=False)
        self.status = tk.StringVar()
        self.stale = self.failed = False
        self.columnconfigure(0, weight=1)
        bar = self.bar = ttk.Frame(self, style="Card.TFrame", padding=(7, 2))
        bar.grid(row=0, column=0, sticky="ew")
        self.example = ttk.Button(bar, text="查看样例", style="Layout.TButton", width=8, command=self.toggle_example)
        self.example.pack(side="right", padx=(5, 0))
        self.delta_btn = ttk.Checkbutton(bar, text="相对变化", variable=self.delta, command=self.render)
        self.delta_btn.pack(side="right")
        self.info = ttk.Label(bar, textvariable=self.status, style="Card.TLabel", width=1)
        self.info.pack(side="left", fill="x", expand=True)
        self.size_class = None
        self.bind("<Configure>", self.resize)
        self.cards = cards = ttk.Frame(self)
        self.metrics = {}
        for i, (name, title) in enumerate((("rate", "板端采样  ·  Hz"), ("received", "电脑接收  ·  Hz"),
                                          ("accel", "加速度合量  ·  g"), ("gyro", "角速度合量  ·  °/s"),
                                          ("temp", "芯片温度  ·  °C"))):
            cards.columnconfigure(i, weight=1, uniform="imu")
            box = ttk.Frame(cards, style="Card.TFrame", padding=(14, 8))
            box.grid(row=0, column=i, sticky="ew", padx=(0 if not i else 5, 0 if i == 4 else 5))
            ttk.Label(box, text=title, style="MetricCaption.TLabel").pack(anchor="w")
            value = self.metrics[name] = tk.StringVar(value="—")
            ttk.Label(box, textvariable=value, style="MetricValue.TLabel").pack(anchor="w")
        self.body = body = ttk.Frame(self)
        body.grid(row=2, column=0, sticky="nsew", pady=(5, 0))
        self.rowconfigure(2, weight=1)
        self.plots = [AxisGraph(body, gyro, self.pick) for gyro in (False, True)]
        self.reset()

    def resize(self, event):
        w, h = event.width / self.app.dpi, event.height / self.app.dpi
        # The same IMU can be a strip, a tall column or a full-size inspector.
        details = w >= 845 and h >= 450
        stacked = details or (w < 745 and h >= 240)
        cls = details, stacked, w >= 600, h >= 94, h >= 106, w >= 370, w >= 710
        if cls == self.size_class:
            return
        self.size_class = cls
        self.info.pack_forget()
        self.bar.grid_remove()
        self.delta_btn.pack_forget()
        self.example.pack_forget()
        if h >= 94:
            self.bar.grid()
            if w >= 370:
                self.example.pack(side="right", padx=(5, 0))
            if w >= 600:
                self.delta_btn.pack(side="right")
            self.info.pack(side="left", fill="x", expand=True)
        if details:
            self.cards.grid(row=1, column=0, sticky="ew", pady=(5, 0))
        else:
            self.cards.grid_remove()
        for i, plot in enumerate(self.plots):
            self.body.rowconfigure(i, weight=int(stacked or not i), uniform="r" if stacked else "")
            self.body.columnconfigure(i, weight=int(not stacked or not i), uniform="" if stacked else "c")
            plot.layout(details, h >= 106 and (w >= 370 if stacked else w >= 710))
            plot.grid(row=i if stacked else 0, column=0 if stacked else i, sticky="nsew",
                      padx=(4 if i and not stacked else 0, 0), pady=(4 if i and stacked else 0, 0))
        self.render()

    def tell(self, text, tone="info"):
        self.app.layout.windows["imu"].annotate(
            "历史样例" if self.marker is not None else "异常" if tone == "error" else "")
        self.info.configure(foreground={"ok": "#047b66", "warn": "#9b5800", "error": "#b32b3c",
                                        "info": "#47617f"}[tone])
        self.status.set(text)

    def reset(self):
        if self.refresh_id is not None:
            self.after_cancel(self.refresh_id)
            self.refresh_id = None
        self.stream = None
        if self.marker is not None:
            self.delta.set(False)
        self.clear()
        self.example.configure(text="查看样例")
        self.tell(f"目标采样频率 {TARGET} Hz  ·  IIC3 {CLOCK // 1000} kHz")

    def step(self, key, value):
        if key == "chip":
            value = f"{value} · WHO_AM_I = 0x6A，等待采样数据…"
        elif key == "port":
            value = "IIC3 " + value
        self.app.log_message("IMU · " + value)
        self.tell(value)

    def clear(self):
        self.frames, self.marker, self.last_draw = (), None, 0
        self.stale = self.failed = False
        for var in self.metrics.values():
            var.set("—")
        self.render()

    def toggle_example(self):
        if self.app.busy or self.app.active:
            return
        if self.marker is not None:
            self.reset()
            return
        try:
            self.frames = example_samples()
            if not self.frames:
                raise ValueError
        except (OSError, ValueError):
            self.tell("无法载入本机样例，请检查交付文件。", "error")
            return
        self.delta.set(True)
        self.example.configure(text="退出样例")
        self.app.log_message("IMU 历史样例 · 拖动曲线查看实测数据，未连接开发板。")
        self.pick(len(self.frames) - 1)

    def pick(self, index):
        self.marker = index
        self.render()

    def attach(self, stream):
        if self.stream is stream:
            return
        self.stream = stream
        self.refresh(stream)

    def refresh(self, stream):
        self.refresh_id = None
        if stream is not self.stream or stream.stop.is_set():
            return
        frames, arrival = stream.snapshot()
        if stream.done.is_set() or (frames and time.monotonic() - arrival > 2):
            if not self.stale or stream.done.is_set():
                self.clear()
                self.stale = True
                self.failed = stream.done.is_set()
                self.tell(stream.error or "超过 2 秒未收到新数据，已清空显示。", "error")
                self.app.log_message("IMU · " + self.status.get())
                self.app._buttons()
            if self.failed:
                return
        elif frames and arrival != self.last_draw:
            was_stale = self.stale
            self.stale = False
            self.last_draw = arrival
            self.frames = tuple(s for s in frames if frames[-1].uptime - s.uptime <= 5)
            self.render()
            if was_stale:
                self.app.log_message("IMU 数据已恢复。")
                self.app._buttons()
        self.refresh_id = self.after(40, self.refresh, stream)

    def render(self):
        if self.frames:
            s = self.frames[-1 if self.marker is None else self.marker]
            rate, received = frequencies(self.frames)
            if self.stream is not None:
                self.app.layout.windows["imu"].show_rate(received + " Hz", live=True)
            self.metrics["rate"].set(rate)
            self.metrics["received"].set(received)
            self.metrics["accel"].set(f"{math.hypot(*s.accel):.4f}")
            self.metrics["gyro"].set(f"{math.hypot(*s.gyro):.3f}")
            self.metrics["temp"].set("—" if s.raw[0] is None else f"{s.temperature:.1f}")
            if s.batch:
                info = f"板端 {rate} Hz  ·  电脑 {received} Hz"
                if s.raw[0] is not None:
                    info += f"  ·  {s.temperature:.1f} °C"
                low = False
                if self.stream:
                    board, host = self.stream.board_window, self.stream.host_window
                    low = board.low or host.low
                    if board.minimum is not None and host.minimum is not None:
                        info += f"  ·  1 秒最低（板端 / 电脑） {board.minimum} Hz / {host.minimum} Hz"
                self.tell(info, "warn" if low else "ok")
            else:
                prefix = "历史样例 · 未连接" if self.marker is not None else "IIC3 · 已上拉"
                position = f"  ·  {s.uptime - self.frames[0].uptime:.2f} s" if self.marker is not None else ""
                self.tell(f"{prefix}  ·  板端 {rate} Hz  ·  {s.temperature:.1f} °C{position}",
                          "warn" if self.marker is not None else "ok")
        for plot in self.plots:
            plot.update_samples(self.frames, self.delta.get(), self.marker)
