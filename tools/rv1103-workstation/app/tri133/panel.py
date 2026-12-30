"""ADB controls and latest-frame presentation inside the existing workstation."""
import datetime
import queue
import struct
import threading
import time
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import messagebox, ttk
from types import SimpleNamespace

from theme import COLORS
from tools.iic_h265_preview.imu import Sample
from . import DIAG, FRAME, PREVIEW, PRESETS, Session, Settings, TEST_SECONDS, adb_states, rate
from .status import StatusStrip

TRI = "V1.3.3 · ADB"
MODES = ("15 Hz", "30 Hz")
SIZES = ("自动","8x8","16x16","32x32","48x32")
NAMES = {"standard":"普通精度", "high":"高精度", "dual":"双模式",
         "long-range":"长距", "long-range-dual":"长距双模式"}
VIDEO = ("预览 384×216", "H.265 2304×1296")
SYNCS = ("phase","int","off")
LEVELS = tuple(NAMES.values())
IQ = ("使用已保存 IQ", "标定试拍", "重新标定并保存")
REASONS = ("缺相位", "帧号或 SOF 异常", "缺 IMU", "上界超限", "序号变化", "等待锁定", "像素异常")


def decode(job, kind, meta, payload, video=None):
    """Both panes refer to exactly one board image. A diagnostic has no pixels."""
    if kind not in (FRAME, PREVIEW):
        raise ValueError("诊断包无图像")
    import av
    cfg = job.config
    rows, cols = cfg["rows"], cfg["cols"]
    n = rows*cols
    if job.cfg.h265:
        if not video or video["monotonic_ns"]!=meta.rgb or video["image"].size!=(2304,1296):
            raise ValueError("全分辨率图像与本帧不匹配")
        picture = video["image"]
    else:
        yuv = av.VideoFrame(384, 216, "nv12")
        yuv.planes[0].update(payload[120:83064])
        yuv.planes[1].update(payload[83064:124536])
        picture = yuv.to_image()
    ranges = struct.unpack_from(f"<{n}H", payload, 124536)
    mask = int.from_bytes(payload[132216:132216+n//8], "little")
    sync = "FRAME" if kind == FRAME else "PREVIEW"
    signal=bool(cfg.get("signal",job.cfg.signal))
    params = dict(resolution=f"{cols}x{rows}", accuracy=job.cfg.accuracy, preset=job.cfg.mode_id,signal=signal,
                  bus="spi", threshold=6, period_ms=cfg["period_ms"], iterations=600, short_iterations=100)
    tof = dict(sensor_id=job.serial, rows=rows, cols=cols, sequence=meta.seq,
               monotonic_ns=meta.center or meta.publish, flags=1, config=params, temperature="—",
               warning_flags=meta.warning, signal_present=signal, range_uq2=ranges,
               distance_mm=[v/4 for v in ranges], valid=[bool(mask & (1<<i)) for i in range(n)],
               snr=list(payload[127608:127608+n]), signal=struct.unpack_from(f"<{n}H",payload,129144) if signal else None,
               kind=sync, meta=meta._asdict(), fov_correction=None)
    rgb = dict(image=picture, arrival=time.monotonic(), sequence=meta.rgb_id,
               monotonic_ns=meta.rgb, kind=sync, meta=meta._asdict(), format="H.265" if job.cfg.h265 else "NV12", size=list(picture.size))
    return tof, rgb


class TriPanel:
    def __init__(self, app, control):
        self.app, self.control = app, control
        self.strip = StatusStrip(app)
        self.job = self.pending = self.previous = None
        self.enabled = self.closing = False
        self.legacy = None
        self.selection = True
        self.scan_timer = None
        self.scan_cancel = None
        self.checking = False
        self.picked = ""
        self.last_devices = None
        self.device_notice = ""
        self.output = Path.home() / "Documents" / "RV1103" / "V1.3.3"
        self.serial = tk.StringVar()
        self.mode = tk.StringVar(value=MODES[0])
        self.video = tk.StringVar(value=VIDEO[0])
        self.sync = tk.StringVar(value=SYNCS[0])
        self.last_mode = MODES[0]
        self.size = tk.StringVar(value=SIZES[0])
        self.signal = tk.BooleanVar(value=True)
        self.last_phase_capable = True
        self.accuracy = tk.StringVar(value=LEVELS[0])
        self.iq = tk.StringVar(value=IQ[0])
        self.bar = ttk.Frame(app.connection, style="Card.TFrame")
        self.device = ttk.Combobox(self.bar, width=19, textvariable=self.serial, state="readonly")
        self.device.bind("<<ComboboxSelected>>", self.pick_device)
        self.refresh = ttk.Button(self.bar, text="刷新设备", command=self.scan)
        self.options = ttk.Frame(app.connection, style="Card.TFrame")
        self.format = ttk.Combobox(self.bar,width=18,values=VIDEO,textvariable=self.video,state="readonly")
        self.policy = ttk.Combobox(self.options,width=7,values=SYNCS,textvariable=self.sync,state="readonly")
        self.hz = ttk.Combobox(self.options, width=6, values=MODES, textvariable=self.mode, state="readonly")
        self.dimensions = ttk.Combobox(self.options,width=7,values=SIZES,textvariable=self.size,state="readonly")
        self.photons = ttk.Checkbutton(self.options,text="光子强度",variable=self.signal,command=self.sync_fields)
        self.level = ttk.Combobox(self.options, width=10, values=LEVELS, textvariable=self.accuracy, state="readonly")
        self.actions=ttk.Frame(self.options,style="Card.TFrame")
        self.deploy = ttk.Button(self.actions, text="一键部署并预览", command=self.start, style="Primary.TButton")
        self.test = ttk.Button(self.actions, text="频率测试", command=self.test_rate)
        self.end = ttk.Button(self.actions, text="停止并恢复", command=self.stop, style="Danger.TButton")
        for item in (self.device, self.refresh, self.format, self.hz,self.dimensions,self.level,self.photons,
                     self.policy,self.deploy,self.test,self.end):
            item.pack(side="left", padx=(0,5))
        self.actions.pack(side="left")
        self.extra = ttk.Frame(control, style="Card.TFrame")
        ttk.Label(self.extra, text="相机 IQ", style="Card.TLabel").grid(row=1,column=0,sticky="w")
        self.startup = ttk.Combobox(self.extra, values=IQ, textvariable=self.iq,width=15,state="readonly")
        self.startup.grid(row=1,column=1,padx=10,pady=3)
        self.camera = ttk.Checkbutton(self.extra, text="临时接管原厂 rkipc",variable=app.auto_camera)
        self.camera.grid(row=2,columnspan=2,sticky="w",pady=4)
        ttk.Label(self.extra, text="SPI0 · 10 MHz    /    IMU · IIC3 400 kHz\n单模块或自定义参数请切换到 SoC V1.1",
                  style="MetricCaption.TLabel").grid(row=3,columnspan=2,sticky="w")
        self.hz.bind("<<ComboboxSelected>>", self.sync_fields)
        for picker in (self.dimensions, self.level, self.policy, self.format):
            picker.bind("<<ComboboxSelected>>", self.sync_fields)
        for w in app.parameter_widgets[:2]:
            w.bind("<<ComboboxSelected>>", self.from_sidebar, add="+")
        self.scanning = False

    def cancel_scan(self):
        # A detached worker can only write its private queue, never a later scan.
        if self.scan_cancel is not None:
            self.scan_cancel.set()
            self.scan_cancel=None
        if self.scan_timer is not None:
            self.app.root.after_cancel(self.scan_timer)
        self.scan_timer=None
        self.scanning=self.checking=False

    def watch(self,delay=2000):
        if self.enabled and not self.closing and not self.job and self.scan_timer is None:
            self.scan_timer=self.app.root.after(delay,self._idle_scan)

    def _idle_scan(self):
        self.scan_timer=None
        self.scan(False)

    def scan(self,manual=True,request=None):
        if not self.enabled or self.closing or self.job or self.checking:
            return
        self.cancel_scan()
        self.scanning=True
        self.checking=request is not None
        if self.checking:
            self.app.notice.set("正在重新识别 ADB 设备，等待 USB 就绪…")
            self.buttons()
        self.refresh.configure(state="disabled")
        results=queue.SimpleQueue()
        cancelled=self.scan_cancel=threading.Event()
        def fetch():
            deadline=time.monotonic()+6
            while not cancelled.is_set():
                try:
                    states=adb_states(timeout=4)
                    error=""
                except Exception as exc:
                    states,error={},f"ADB 设备列表读取失败 · {exc}"
                # USB enumeration and a freshly started ADB server can take a moment.
                if (request is None or any(s!="offline" for s in states.values())
                        or time.monotonic()>=deadline or "未找到系统 ADB" in error):
                    results.put((states,error))
                    return
                cancelled.wait(.5)
        threading.Thread(target=fetch,daemon=True).start()
        self.scan_timer=self.app.root.after(70,self.scanned,results,manual,request)

    def pick_device(self,event=None):
        serial=self.serial.get()
        if event is not None:
            self.picked=serial
        if self.previous and serial and self.previous.serial!=serial:
            self.previous=None
            self.idle()
        if serial and self.app.notice.get()==self.device_notice:
            self.app.notice.set(self.profile_hint(self.selected_settings()))
            self.device_notice=""

    def scanned(self,results,manual,request):
        self.scan_timer=None
        try:
            states,error=results.get_nowait()
        except queue.Empty:
            self.scan_timer=self.app.root.after(70,self.scanned,results,manual,request)
            return
        self.scan_cancel=None
        self.scanning=self.checking=False
        a=self.app
        if not self.enabled or self.job or self.closing:
            return
        self.refresh.configure(state="normal")
        if request is not None:
            self.buttons()
        if a.busy:
            self.watch()
            return
        snapshot=(states,error)
        if not manual and snapshot==self.last_devices:
            self.watch()
            return
        self.last_devices=snapshot
        available=[s for s,state in states.items() if state=="device"]
        old=self.serial.get()
        explicit=self.picked
        if self.picked not in available:
            self.picked=""
        target=available[0] if len(available)==1 else self.picked
        self.device.configure(values=available)
        self.serial.set(target)
        if old!=target:
            if old and old not in available and not error:
                a.log_message(f"ADB · {old} 已从在线列表移除")
            if target:
                self.pick_device()
                a.log_message(f"ADB · 已选中在线设备 {target}","accent")
        if not target:
            labels={"offline":"离线（offline）","unauthorized":"未授权（unauthorized）","duplicate":"板号重复"}
            details="，".join(f"{s} {labels.get(state,state)}" for s,state in states.items())
            hint=error or ("多台 ADB 设备在线，请选择板号" if available else
                           f"ADB · {details}" if details else "未发现 ADB 设备，请检查 USB 数据线和板端启动状态")
            self.device_notice=hint
            a.notice.set(hint)
            a.log_message(hint,"danger" if request is not None or error else "accent")
        elif request is not None:
            cfg,timed=request
            if explicit and target!=explicit:
                self.device_notice=f"原选设备 {explicit} 已离线，已选中 {target}。请核对后再次点击。"
                a.notice.set(self.device_notice)
                a.log_message(self.device_notice,"danger")
            else:
                a.notice.set(self.profile_hint(cfg))
                if cfg.iq!=2 or messagebox.askyesno("写入相机 IQ",f"设备 {target}。请对准均匀明亮的白墙并固定设备。确认通过检查后写入持久 IQ？",parent=a.root):
                    self.launch(cfg,timed=timed)
                    return
        elif manual and old==target:
            a.log_message(f"ADB · {target} 在线")
        self.watch()

    def arrange(self, width):
        side = "bottom" if width<1490 else "left"
        action_side="bottom" if width<890 else "left"
        if self.actions.pack_info()["side"]!=action_side:
            self.actions.pack_forget()
            if action_side=="bottom":
                self.actions.pack(side="bottom",before=self.hz,anchor="w",pady=(4,0))
            else:
                self.actions.pack(side="left")
        self.device.configure(width=12 if width<620 else 19)
        self.format.configure(width=13 if width<620 else 18)
        if not self.options.winfo_manager() or self.options.pack_info()["side"]!=side:
            self.options.pack_forget()
            if side=="bottom":
                self.options.pack(side=side,before=self.app.mode_widget,fill="x",pady=(4,0))
            else:
                self.options.pack(side=side,padx=(6,0))

    def switch(self, enabled):
        if self.enabled == enabled:
            return
        a=self.app
        self.enabled=enabled
        self.cancel_scan()
        self.last_devices=None
        self.picked=""
        self.previous=None
        a.notice_label.pack_forget()
        if enabled:
            a.state_label.pack_forget()
            self.strip.pack(after=a.connection,fill="x",pady=(5,2))
            self.legacy=({k:v.get() for k,v in a.vars.items()}, {k:v.get() for k,v in a.module_vars.items()})
            for k,v in a.module_vars.items():
                v.set(self.selection if k=="imu" else True)
            for w in (a.ip_label,a.host_entry,a.actions):
                w.pack_forget()
            self.bar.pack(side="left")
            a.parameter_widgets[0].configure(values=SIZES[1:])
            self.control.configure(text="V1.3.3 · ToF 采集参数")
            a.preview_options.grid_remove()
            a.bus_label.grid_remove()
            self.extra.grid(row=7,columnspan=2,sticky="ew",pady=5)
            self.sync_fields()
            self.scan(False)
        else:
            self.strip.pack_forget()
            self.signal_tab(True)
            a.state_label.pack(after=a.connection,anchor="w",pady=(2,1))
            self.selection=a.module_vars["imu"].get()
            for w in (self.options,self.bar):
                w.pack_forget()
            self.extra.grid_remove()
            self.control.configure(text="测量参数（写入并读回）")
            a.ip_label.pack(side="left",padx=(0,5))
            a.host_entry.pack(side="left",padx=(0,12))
            a.actions.pack(side="left")
            for mapping, prior in zip((a.vars,a.module_vars),self.legacy):
                for key,val in prior.items():
                    mapping[key].set(val)
            a.parameter_widgets[0].configure(values=("8x8","16x16","32x32","48x32"))
            a.parameter_widgets[1].configure(values=("standard","high"))
            for w in a.parameter_widgets:
                w.configure(state="readonly" if isinstance(w,ttk.Combobox) else "normal")
            a.apply_btn.configure(text="应用参数 / 切换模式")
            a.readback_text.set("尚未读回")
            a.summary.set("尚未采样。校正效果须在另一已知距离下独立验证。")
            a.layout.windows["rgb"].annotate("")
            a.layout.windows["tof"].annotate("")
            a.clear_iic_frames("等待深度数据")
            a.rate_check_btn.pack(fill="x",before=a.test_page.pack_slaves()[0],pady=(8,0))

    def from_sidebar(self, event):
        if self.enabled:
            self.size.set(self.app.vars["resolution"].get())
            self.accuracy.set(NAMES[self.app.vars["accuracy"].get()])
            self.sync_fields()

    def signal_tab(self,show):
        tabs=self.app.tabs
        if not show and tabs.select() and tabs.index(tabs.select())==4:
            tabs.select(0)
        tabs.tab(4,state="normal" if show else "hidden")

    def selected_settings(self):
        hz=15 if self.mode.get()==MODES[0] else 30
        size=self.size.get()
        if size==SIZES[0]:
            size="48x32" if hz==15 else "16x16"
        mode=next(i for i,(dims,kind,_) in enumerate(PRESETS)
                  if dims==size and NAMES[kind]==self.accuracy.get())
        return Settings(hz=hz, high=self.accuracy.get()==LEVELS[1],imu="imu" in self.app.modules(),
                        iq=IQ.index(self.iq.get()),take=self.app.auto_camera.get(),h265=self.video.get()==VIDEO[1],
                        sync=self.sync.get(),preset=mode,signal=self.signal.get())

    def sync_fields(self, event=None):
        a=self.app
        preview=self.mode.get()==MODES[1]
        if self.last_mode!=self.mode.get():
            self.last_mode=self.mode.get()
            self.size.set(SIZES[0])
        choices=tuple(NAMES) if self.size.get()=="8x8" else tuple(NAMES)[:3]
        self.level.configure(values=tuple(NAMES[k] for k in choices))
        a.parameter_widgets[1].configure(values=choices)
        if self.accuracy.get() not in (NAMES[k] for k in choices):
            self.accuracy.set(LEVELS[0])
        capable=not preview and self.accuracy.get() in LEVELS[:2]
        if capable!=self.last_phase_capable:
            self.sync.set("phase" if capable else "int")
        self.last_phase_capable=capable
        if not capable and self.sync.get()=="phase":
            self.sync.set("int")
        if preview:
            self.video.set(VIDEO[0])
        self.policy.configure(values=SYNCS if capable else SYNCS[1:])
        self.format.configure(state="disabled" if preview else "readonly")
        cfg=self.selected_settings()
        for key,val in dict(resolution=cfg.resolution,bus="spi",period_ms=33 if preview else 66,
                            accuracy=cfg.accuracy,
                            iterations=600,short_iterations=100,threshold=6).items():
            a.vars[key].set(str(val))
        if self.job:
            a.notice.set("选项已修改 · 点「切换配置」停止当前轮并重新采集")
        else:
            self.idle()

    def idle(self):
        a=self.app
        cfg=self.selected_settings()
        self.signal_tab(cfg.signal)
        self.strip.reset("imu" in a.modules(),self.sync.get()=="phase")
        a.state.set(f"{self.mode.get()}  ·  {self.accuracy.get()}  ·  {self.sync.get()}  ·  {a.selected_label()}")
        a.phase.set("●  未连接")
        a.notice.set(self.profile_hint(cfg))
        a.frequency_text.set("非同步预览" if self.sync.get()!="phase" else "同步上界 < 5 ms")
        a.frequency_time.set("IMU ≥ 1704 Hz" if "imu" in a.modules() else "IMU 未启用")
        a.summary.set("TRI1 · 仅同步帧可用于配对分析")
        a.readback_text.set(f"请求 {cfg.hz} Hz · ID {cfg.mode_id} · {cfg.resolution} · {NAMES[cfg.accuracy]}")
        a.layout.windows["tof"].annotate(f"{cfg.resolution} · ID {cfg.mode_id}")
        a.imu.tell("IMU · 等待全速数据")
        a.layout.windows["rgb"].annotate("H.265" if self.full_video() else "NV12")
        a.png_btn.configure(text="保存原图 PNG" if self.full_video() else "保存预览 PNG")
        a.clear_iic_frames("等待板端数据")

    @staticmethod
    def profile_hint(cfg):
        if cfg.accuracy not in ("standard","high") or (cfg.hz==30 and cfg.resolution in ("32x32","48x32")):
            return f"ID {cfg.mode_id} · {cfg.resolution} · {NAMES[cfg.accuracy]} · 请求 {cfg.hz} Hz，实际频率可能较低。仅预览，不判定同步。"
        return ""

    def full_video(self):
        return self.job.cfg.h265 if self.job else self.video.get()==VIDEO[1]

    def buttons(self):
        a=self.app
        job=self.job
        busy=job is not None
        locked=busy or self.checking
        testing=busy and job.stream.test is not None and not job.stream.test.result
        lock=self.checking or (busy and (testing or not job.validated or job.stop.is_set() or job.stream.ended))
        for key,w in a.module_checks.items():
            w.configure(state="disabled" if locked or key!="imu" else "normal")
        for w in (a.select_all,a.imu.example,self.refresh,self.camera):
            w.configure(state="disabled" if locked or (w==self.refresh and self.scanning) else "normal")
        for w in (a.mode_widget,self.device,self.startup):
            w.configure(state="disabled" if locked else "readonly")
        self.format.configure(state="disabled" if lock or self.mode.get()==MODES[1] else "readonly")
        self.photons.configure(state="disabled" if lock else "normal")
        for w in (self.dimensions,self.level,self.hz,self.policy,*a.parameter_widgets[:2]):
            w.configure(state="disabled" if lock else "readonly")
        for w in (*a.parameter_widgets[2:],a.capture_btn,a.cancel_btn,a.build_btn):
            w.configure(state="disabled")
        self.deploy.configure(text="切换配置" if busy else "一键部署并预览",state="disabled" if lock else "normal")
        self.end.configure(state="normal" if self.checking or (busy and not job.stop.is_set()) else "disabled")
        self.test.configure(text="测试中" if testing else "频率测试",state="disabled" if lock else "normal")
        a.apply_btn.configure(text="切换配置" if busy else "一键部署并预览",state="disabled" if lock else "normal")
        a.rate_check_btn.pack_forget()

    def test_rate(self):
        if self.job:
            self.job.start_test()
            self.shown_test=None
            self.strip.test_state(self.job.stream.test)
            self.buttons()
        else:
            self.start(timed=True)

    def start(self,timed=False):
        a=self.app
        if self.checking or self.closing:
            return
        cfg=self.selected_settings()
        if self.job:
            if cfg==self.job.cfg:
                a.notice.set("当前已在使用此配置")
                return
            self.pending=cfg
            self.stop(restart=True)
            return
        # A manual start must use a fresh USB snapshot, even during an idle scan.
        self.scan(request=(cfg,timed))

    def launch(self,cfg,retry=False,timed=False):
        self.cancel_scan()
        self.retry=retry
        self.shown_test=None
        a=self.app
        self.iq.set(IQ[0])
        self.last_host=self.imu_stamp=self.last_refresh=self.last_status=0
        self.phase=None
        self.traces=deque(maxlen=400)
        self.draws=deque(maxlen=76)
        self.messages=queue.SimpleQueue()
        a.imu.reset()
        a.imu.tell("等待 IIC3 全速数据" if cfg.imu else "IMU 未启用")
        a.selected=0
        a.report_cache=None
        a.clear_frequency()
        a.clear_iic_frames("等待三路锁定" if cfg.phase and cfg.imu else "等待首帧")
        a.active=True
        a.state.set("启动中 · 正在核对板号和部署版本")
        a.phase.set("●  启动中")
        a.notice.set(self.profile_hint(cfg))
        self.strip.reset(cfg.imu,cfg.phase)
        self.signal_tab(cfg.signal)
        a.layout.windows["tof"].annotate(f"{cfg.resolution} · ID {cfg.mode_id} · 请求 {cfg.hz} Hz")
        a.frequency_time.set("等待有效画面" if timed else "持续预览")
        a.frequency_text.set(f"{cfg.hz} Hz · {self.accuracy.get()} · {'同步采集' if cfg.phase else '非同步预览'}")
        a.readback_text.set("正在检查实际配置…")
        name=datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.job=Session(self.serial.get(),cfg,self.output/self.serial.get()/name,self.messages.put)
        if timed:
            self.job.start_test(standalone=True)
            self.strip.test_state(self.job.stream.test)
        a.png_btn.configure(text="保存原图 PNG" if cfg.h265 else "保存预览 PNG")
        a.layout.windows["rgb"].annotate("H.265" if cfg.h265 else "NV12")
        self.buttons()
        threading.Thread(target=self.job.run,daemon=True).start()

    def stop(self,restart=False):
        if not restart:
            self.pending=None
        if not self.job:
            if self.checking:
                self.cancel_scan()
                self.app.notice.set("已取消 ADB 设备识别，未部署。")
                self.buttons()
                self.watch()
            return
        self.job.stop.set()
        self.app.phase.set("●  停止中")
        self.app.notice.set("正在等待本轮退出和资源恢复…")
        self.buttons()

    def update_imu(self, stream, now):
        with stream.lock:
            batches=tuple(stream.batches)
        panel=self.app.imu
        if not batches or now-batches[-1][3]>2_000_000_000:
            if self.traces:
                self.traces.clear()
                panel.clear()
                panel.tell("IMU 数据中断，等待新批次","error")
                self.app.layout.windows["imu"].show_rate("断流", live=True)
            return
        if batches[-1][3]==self.imu_stamp:
            return
        for first,epoch,done,host,values in batches:
            if host<=self.imu_stamp:
                continue
            if self.traces and (first!=self.traces[-1].sequence+1 or epoch!=self.traces[-1].batch.epoch):
                self.traces.clear()
            extrema=tuple((min(v),max(v)) for v in zip(*values))[0:6]
            self.traces.append(Sample(first+23,done/1e9,3,(None,*values[-1][:6]),
                                      SimpleNamespace(received=host/1e9,epoch=epoch),extrema))
            self.imu_stamp=host
        while self.traces[-1].uptime-self.traces[0].uptime>5:
            self.traces.popleft()
        panel.frames=tuple(self.traces)
        panel.render()
        hz=panel.metrics["rate"].get()
        self.app.layout.windows["imu"].show_rate(hz+" Hz",live=True)

    def update_view(self, kind, m, data, stamp, video=None):
        a=self.app
        s=self.job.stream
        if stamp==self.last_host:
            return
        self.last_host=stamp
        label={DIAG:"等待锁定",FRAME:"已同步",PREVIEW:"非同步预览"}[kind]
        if self.phase!=label:
            self.phase=label
            a.log_message(f"{label} · #{m.seq} · 诊断 0x{m.reason:02X}")
            if kind==DIAG:
                a.clear_iic_frames("等待锁定")
                a.rgb_status.set("等待板端同步帧 · 已清除上一帧")
                a.zone_text.set("诊断包无像素")
        a.phase.set("●  "+label)
        cfg=self.job.cfg
        quality=f"ID {cfg.mode_id} · {cfg.resolution} · {NAMES[cfg.accuracy]} · 光强{'开' if cfg.signal else '关'}"
        a.readback_text.set(f"TRI1 · profile {self.job.config['profile']} · {quality} · {self.job.config['period_ms']} ms")
        extra=f" · 告警 0x{m.warning:02X}" if m.warning else ""
        if kind==DIAG:
            reason="、".join(t for i,t in enumerate(REASONS) if m.reason & (1<<i))
            a.state.set(f"{label} · {reason} · 连续合格 {m.streak}/15 · 诊断 0x{m.reason:02X}"+extra)
            return
        a.last,a.rgb_last=decode(self.job,kind,m,data,video)
        a.last_arrival=time.monotonic()
        value=a.last["distance_mm"][a.selected] if a.last["valid"][a.selected] else None
        a.history=(a.history+[value])[-180:]
        a.draw_frame()
        a.draw_rgb()
        if a.rgb_stage.winfo_viewable() and a.rgb_photo:
            s.paints+=1
            self.draws.append(time.perf_counter_ns())
        fmt=a.rgb_last["format"]
        w,h=a.rgb_last["size"]
        display=""
        if len(self.draws)>2:
            display=f"  ·  绘制 {rate(len(self.draws),self.draws[0],self.draws[-1]):.2f} Hz"
        a.rgb_status.set(f"{w} × {h}  ·  {fmt}  ·  #{m.rgb_id}  ·  {label}"+display)
        a.layout.windows["rgb"].annotate(fmt)
        text=f"{quality} · ToF #{m.seq} · RGB #{m.rgb_id}"
        if kind==FRAME:
            text+=f" · 跨度 {m.span/1e6:.3f} ms · 上界 {m.bound/1e6:.3f} ms"
            if self.job.cfg.imu:
                text+=f" · IMU #{m.imu_seq}"
                axes="  ".join(f"{v*.000061:+.3f}" for v in (m.ax,m.ay,m.az))
                gyro="  ".join(f"{v*.00875:+.2f}" for v in (m.gx,m.gy,m.gz))
                a.summary.set(f"配对 #{m.imu_seq} · g  {axes}  ·  °/s  {gyro}")
            else:
                a.summary.set("RGB + ToF 双路同步 · IMU 未启用")
        else:
            text+=f" · {self.job.cfg.sync_mode} 非同步预览"
            a.summary.set("PREVIEW · 不参与同步判定")
        a.state.set(text+extra)

    def poll(self):
        a=self.app
        job=self.job
        stream=job.stream
        now=time.perf_counter_ns()
        # Drain the final log lines before switching to the next session.
        finished=job.finished.is_set()
        while not self.messages.empty():
            line=self.messages.get()
            if line.startswith("板端部署 · "):
                # Show this once, after the frame statistics in finish().
                continue
            if line.startswith("上轮残留 · "):
                a.log_message(line,"success" if "已回读确认目录不存在" in line else "danger")
            else:
                a.log_message(line)
            if line.startswith("IMU · ") and self.phase is None and not job.stop.is_set():
                a.state.set(line)
            if line.startswith("IQ_") or line=="标定未生效，沿用原 IQ":
                a.notice.set(job.iq or line)
        if finished:
            self.finish()
            return
        if now-self.last_status>250_000_000:
            self.last_status=now
            self.buttons()
            test=stream.test
            if test and not test.result:
                seconds=int(test.elapsed(now))
                self.strip.tick(test,seconds)
                a.frequency_time.set(f"{seconds} / {TEST_SECONDS} 秒" if test.started else "等待有效画面")
            elif test and self.shown_test is not test:
                self.shown_test=test
                self.strip.test_state(test)
                a.frequency_time.set("恢复中" if job.test_only else "持续预览")
            self.strip.counts(stream.gaps,stream.breaks,stream.drops)
            with stream.lock:
                group=tuple(stream.measured)
                latest=stream.latest
            if len(group)>1 and latest and now-latest[3]<2_000_000_000 and not job.stop.is_set():
                lo,hi=group[0][0],group[-1][0]
                rgb=rate(len(group),lo.rgb,hi.rgb)
                tof=rate(len(group),lo.center,hi.center) if job.cfg.phase and lo.center and hi.center else rate(len(group),lo.publish,hi.publish)
                a.layout.windows["tof"].show_rate(f"{tof:.2f} Hz · {job.cfg.resolution} · ID {job.cfg.mode_id}",live=True)
                a.layout.windows["rgb"].show_rate(f"{rgb:.2f} Hz",live=True)
                counts=f"ToF {tof:.2f} · RGB {rgb:.2f} Hz"
                hz=None
                if job.cfg.phase:
                    accepted=sum(k==FRAME for _,k in group[1:])
                    hz=rate(accepted+1,lo.rgb,hi.rgb)
                    counts+=f" · 放行 {hz:.2f} Hz"
                else:
                    counts+=" · 非同步"
                a.frequency_text.set(counts+f" · 跳变 {stream.gaps} · 断档 {stream.breaks} · 溢出 {stream.drops}")
                imu=a.imu.metrics["rate"].get() if now-self.imu_stamp<2_000_000_000 else "—"
                self.strip.rates(tof,rgb,imu,hz,latest[0],latest[1])
            else:
                self.strip.clear_rates()
        if job.stop.is_set() or stream.ended:
            a.phase.set("●  停止中")
            return
        if job.cfg.imu and now-self.last_refresh>75_000_000:
            self.last_refresh=now
            self.update_imu(stream,now)
        with stream.lock:
            current=stream.latest
        if current and now-current[3]<2_000_000_000:
            self.update_view(*current)
        elif self.last_host and self.phase!="断流":
            self.phase="断流"
            a.clear_iic_frames("数据中断")
            a.phase.set("●  断流")
            a.state.set("等待新数据 · 已清除旧画面")
            a.log_message(a.state.get())

    def finish(self):
        a=self.app
        job,self.job=self.job,None
        self.previous=job
        a.active=False
        a.imu.reset()
        a.clear_iic_frames("采集已结束")
        a.zone_text.set("无实时数据")
        a.summary.set("采集已结束")
        status=job.result.get("status","ERROR")
        verdict={"ERROR":"异常","FAIL":"未通过","PASS":"本轮通过","FUNCTION_ONLY":"功能测试完成",
                 "STOPPED":"预览已停止","CANCELLED":"测试已取消","RATE_PASS":"频率通过","RATE_FAIL":"频率未通过"}[status]
        a.phase.set("●  "+verdict)
        tone="danger" if status in ("ERROR","FAIL","RATE_FAIL") else "accent" if status=="CANCELLED" else "success"
        a.frequency_label.configure(foreground=COLORS[tone])
        done=status in ("RATE_PASS","RATE_FAIL")
        self.strip.clear_rates()
        self.signal_tab(self.signal.get())
        a.layout.windows["tof"].annotate(f"{self.selected_settings().resolution} · ID {self.selected_settings().mode_id}")
        self.strip.counts(job.stream.gaps,job.stream.breaks,job.stream.drops)
        test=job.stream.test
        if test and test.result:
            self.strip.test_state(test)
        elif test:
            self.strip.message("频率测试未完成","本次没有有效的 120 秒测试结果")
        a.frequency_time.set(f"{TEST_SECONDS} / {TEST_SECONDS} 秒" if done else "已停止")
        result=job.result
        a.state.set(f"{verdict} · {job.cfg.hz} Hz · {job.cfg.resolution} · {NAMES[job.cfg.accuracy]} · "+str(job.directory))
        a.notice.set(job.error or job.iq or ("非同步预览，无同步判定" if not job.cfg.phase else ""))
        a.log_message(a.state.get(),tone)
        a.frequency_text.set(job.completed if done else verdict)
        if result.get("all",{}).get("n",0)>1:
            all_rows=result["all"]
            summary=f"ToF {all_rows['tof_hz']:.3f} · RGB {all_rows['rgb_hz']:.3f} Hz"
            if job.cfg.imu:
                summary+=f" · IMU {result['imu_hz']:.2f} Hz"
                a.log_message(f"IMU 接收 {result['host_hz']:.2f} Hz · 板端整批读出稳态 1 秒最低 {result['minimum'] or '—'} Hz · 断档 {result['breaks']}")
            a.frequency_text.set(verdict+" · "+summary)
            a.log_message(summary+f" · 跳变 {all_rows['gaps']} · 告警 {all_rows['warnings']} · 溢出 {result['drops']}",tone)
            a.log_message(f"源编号缺失 · RGB {all_rows['rgb_lost']} · ToF {all_rows['tof_lost']} · 界面绘制 {result['paints']} 次")
            if result.get("rate_ok") is not None:
                a.log_message(f"30 Hz 频率{'达标' if result['rate_ok'] else '未达标'} · 窗口最低 RGB {all_rows['rgb_min_hz']:.3f} Hz · ToF {all_rows['tof_min_hz']:.3f} Hz · 不判同步",tone)
            if result.get("video"):
                v=result["video"]
                a.log_message(f"H.265 2304×1296 · 解码 {v['decoded']} 帧 · {v['hz']:.3f} Hz · 同源显示候选 {v['joined']}/{v['expected']} · UI 绘制 {result['paints']} 次",tone)
            if job.cfg.phase:
                start=result["boot"]
                a.log_message(f"启动窗口 {start['n']} 帧 · 上界或跨度 ≥5 ms {start['over']} · 跳变 {start['gaps']} · 告警 {start['warnings']}",tone)
                steady=result["steady"]
                if steady.get("n"):
                    a.log_message(f"稳态放行 {steady['delivered']}/{steady['n']} · 最大跨度 {steady['peak_ms']} ms · 最大上界 {steady['bound_ms']} ms",tone)
        cleanup=result.get("deployment_cleanup",{}) if result else job.deployment.report
        if cleanup.get("detail"):
            color="success" if cleanup["status"]=="verified_absent" else "danger"
            a.log_message(f"板端部署 · {cleanup['detail']} · {cleanup['path']}",color)
        self.buttons()
        pending,self.pending=self.pending,None
        if self.closing:
            a.close()
        elif pending and status in ("STOPPED","CANCELLED") and not job.error:
            self.launch(pending)
        elif (job.recoverable and not self.retry and not job.stop.is_set() and
              job.cfg.iq==0 and self.serial.get()==job.serial):
            a.log_message("断线轮次已结束，按原配置重新部署一次。两轮统计分开记录。")
            self.launch(job.cfg,retry=True,timed=job.test_only)
        else:
            self.watch(100)
