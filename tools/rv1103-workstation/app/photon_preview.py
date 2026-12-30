"""User-triggered, preview-first registration for the V1.3.3 workstation."""
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from alignment import DEFAULTS, project, validate
from photon_alignment import area, contours, estimate, overlap
from theme import COLORS
from tri133 import FRAME
from tri133.panel import decode

CYAN = "#42e6fa"
YELLOW = "#ffcf49"


def _snapshot(job, context, old):
    stream = job.stream
    with stream.lock:
        items = tuple(stream.matched)[-5:]
    if len(items)!=5:
        raise ValueError("等待连续 5 帧已同步画面后再试")
    meta = [item[0] for item in items]
    if (any(m.warning or m.reason or m.bound>=5_000_000 for m in meta)
            or any(b.epoch!=a.epoch or b.seq!=a.seq+1 or not 0<b.rgb-a.rgb<150_000_000
                   for a,b in zip(meta,meta[1:]))):
        raise ValueError("同步帧不连续或有告警，请待画面稳定后重试")
    pairs = [decode(job,FRAME,*item) for item in items]
    return estimate(pairs,context,old),meta[-1].epoch


def _render(image, polygon, segments, parameters, box):
    from PIL import Image, ImageDraw, ImageTk
    ratio = min(box[0]/image.width,box[1]/image.height)
    w,h = max(1,round(image.width*ratio)),max(1,round(image.height*ratio))
    img = image.resize((w,h),Image.Resampling.NEAREST if parameters is None
                       else Image.Resampling.BILINEAR).convert("RGB")
    draw = ImageDraw.Draw(img,"RGBA")
    if len(polygon)>=3:
        points = [(max(1,min(w-2,x*w)),max(1,min(h-2,y*h))) for x,y in polygon]
        draw.polygon(points,fill=(27,214,238,34),outline=CYAN,width=2)
    for segment in segments:
        xy = project(segment,(w,h),parameters or DEFAULTS)
        draw.line(xy,fill=YELLOW,width=2)
    return ImageTk.PhotoImage(img)


class PhotonTool:
    def __init__(self, app, page):
        self.app = app
        self.dialog = None
        self.pending = False
        self.show = tk.BooleanVar(app.root,value=False)
        self.message = tk.StringVar(app.root,value="15 Hz · phase · 开启光子强度。请先统一方向并保持目标静止。")
        self.button = ttk.Button(page,text="光强估算与预览",style="Primary.TButton",command=self.start)
        self.button.pack(fill="x")
        ttk.Label(page,textvariable=self.message,wraplength=275,justify="left").pack(anchor="w",pady=(4,6))
        ttk.Checkbutton(page,text="叠加光强轮廓与重叠范围",variable=self.show,
                        command=app.draw_rgb).pack(anchor="w")

    def current(self):
        a = self.app
        job = a.tri.job
        if not a.tri.enabled or not job or job.stop.is_set() or job.finished.is_set():
            raise ValueError("请先在 V1.3.3 · ADB 启动同步采集")
        if not job.cfg.phase or not job.cfg.signal:
            raise ValueError("请选择 15 Hz 普通或高精度、phase 和光子强度，再点「切换配置」")
        with job.stream.lock:
            latest = job.stream.latest
        if (not latest or latest[0]!=FRAME or time.perf_counter_ns()-latest[3]>2_000_000_000
                or not a.last or not a.rgb_last or a.last.get("kind")!="FRAME"
                or a.rgb_last.get("kind")!="FRAME" or time.monotonic()-a.last_arrival>2
                or a.last["meta"]["rgb"]!=a.rgb_last["monotonic_ns"]):
            raise ValueError("请等到「已同步」且两路画面更新后重试")
        return job,a.current_alignment_context(),latest[1].epoch

    def start(self):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        if self.pending:
            return
        a = self.app
        try:
            job,context,epoch = self.current()
            previous = validate({k:v.get() for k,v in a.alignment_vars.items()})
            if a.alignment_context and context!=a.alignment_context:
                previous = dict(DEFAULTS)
        except (ValueError,TypeError) as exc:
            self.message.set(str(exc))
            return
        self.pending = True
        self.button.configure(state="disabled",text="正在估算…")
        self.message.set("正在从同步帧提取光强轮廓，当前参数保持不变。")
        result = queue.SimpleQueue()

        def run():
            try:
                result.put(_snapshot(job,context,previous))
            except Exception as exc:
                result.put(str(exc) or "未得到候选变换")

        def receive():
            try:
                value = result.get_nowait()
            except queue.Empty:
                a.root.after(70,receive)
                return
            self.pending = False
            self.button.configure(state="normal",text="光强估算与预览")
            try:
                if isinstance(value,str):
                    raise ValueError(value)
                proposal,source_epoch = value
                if source_epoch!=epoch or self.current()!=(job,context,epoch):
                    raise ValueError("采集或方向已改变，请重新估算")
                self.preview(proposal,previous,(job,context,epoch))
            except ValueError as exc:
                self.message.set(str(exc))
                a.log_message("光强对齐 · "+str(exc))

        threading.Thread(target=run,daemon=True,name="tof-registration").start()
        a.root.after(70,receive)

    def preview(self, proposal, previous, source):
        a = self.app
        p = proposal.parameters
        dlg = self.dialog = tk.Toplevel(a.root)
        dlg.title("光强对齐 · 同步快照")
        dlg.transient(a.root)
        dlg.configure(background=COLORS["background"])
        width = min(round(1000*a.dpi),dlg.winfo_screenwidth()-60)
        height = min(round(700*a.dpi),dlg.winfo_screenheight()-90)
        dlg.geometry(f"{width}x{height}")
        dlg.minsize(min(620,width),min(450,height))
        main = ttk.Frame(dlg,padding=14)
        main.pack(fill="both",expand=True)
        self.message.set("候选正在预览，未改变当前对齐。")
        title = ttk.Label(main,text="光强与 RGB 共同视场",font=("Microsoft YaHei UI",13,"bold"))
        title.pack(anchor="w")
        ttk.Label(main,text=f"同步快照 · 5 帧    有效距离中位数 {proposal.distance:.0f} mm    "
                            f"匹配轮廓段 {proposal.hits} / {proposal.count}").pack(anchor="w",pady=(2,6))
        actions = ttk.Frame(main)
        actions.pack(side="bottom",fill="x",pady=(8,0))
        note = tk.StringVar(dlg)
        compare = tk.BooleanVar(dlg,value=False)
        details = tk.StringVar(dlg)
        ttk.Label(main,textvariable=note,foreground="#a56208",wraplength=width-50).pack(side="bottom",anchor="w")
        ttk.Label(main,textvariable=details,wraplength=width-50).pack(side="bottom",anchor="w",pady=(5,2))
        ttk.Label(main,text="青色区域为估算重叠范围，黄色为 ToF 光强轮廓。请核对四周边缘。").pack(anchor="w")
        canvas = tk.Canvas(main,background=COLORS["plot"],highlightthickness=0,width=1,height=1)
        canvas.pack(fill="both",expand=True,pady=(6,0))
        warning = ("有多个接近的解，请仔细核对或换用不对称图案。" if proposal.ambiguous else "")
        if min(source[1]["cols"],source[1]["rows"])<=16:
            warning += "当前 ToF 网格较粗，推荐用 48×32 估算。"
        note.set(warning or "仅适用于当前安装和相近距离。确认后可继续手动微调。")

        def close():
            self.dialog = None
            self.message.set("已取消，保留原对齐。")
            dlg.destroy()

        def apply():
            try:
                if self.current()!=source:
                    raise ValueError("板卡、会话或方向已改变，请取消并重新估算")
            except ValueError as exc:
                note.set(str(exc))
                return
            for key in ("scale_x","scale_y","offset_x","offset_y","angle"):
                a.alignment_vars[key].set(str(p[key]))
            if a.alignment_vars["opacity"].get() in ("0","0.0"):
                a.alignment_vars["opacity"].set(str(DEFAULTS["opacity"]))
            a.alignment_context = source[1]
            self.show.set(True)
            self.dialog = None
            dlg.destroy()
            self.message.set("已应用，可微调或保存安装与对齐 JSON。")
            a.log_message("已应用光强对齐 · "+details.get())
            a.draw_rgb()

        def draw(event=None):
            w,h = canvas.winfo_width(),canvas.winfo_height()
            if w<100 or h<70:
                return
            canvas.delete("all")
            q = previous if compare.get() else p
            rgb_poly,tof_poly = overlap(q,proposal.rgb.size)
            split = int(w*.43)
            canvas.create_line(split,0,split,h,fill="#324762")
            canvas.images = []
            for left,right,name,image,poly,params in (
                    (0,split,"ToF 光强",proposal.signal,tof_poly,None),
                    (split,w,"RGB · "+("原参数" if compare.get() else "候选"),proposal.rgb,rgb_poly,q)):
                canvas.create_text((left+right)//2,17,text=f"{name}    覆盖 {area(poly)*100:.1f}%",
                                   fill="#dbedff",font=("Microsoft YaHei UI",10,"bold"))
                photo = _render(image,poly,proposal.segments,params,(right-left-18,h-45))
                canvas.images.append(photo)
                canvas.create_image((left+right)//2,(h+29)//2,image=photo)
            label = "原参数" if compare.get() else "候选"
            details.set(f"{label} · 缩放 X {q['scale_x']:.3f} / Y {q['scale_y']:.3f}    "
                        f"平移 X {q['offset_x']:+.1f}% / Y {q['offset_y']:+.1f}%    旋转 {q['angle']:+.1f}°")
            confirm.configure(state="disabled" if compare.get() else "normal")

        ttk.Checkbutton(actions,text="对比原参数",variable=compare,command=draw).pack(side="left")
        confirm = ttk.Button(actions,text="确认应用",style="Primary.TButton",state="disabled",command=apply)
        confirm.pack(side="right")
        ttk.Button(actions,text="取消",command=close).pack(side="right",padx=8)
        canvas.bind("<Configure>",draw)
        dlg.protocol("WM_DELETE_WINDOW",close)
        dlg.bind("<Escape>",lambda event:close())

    def draw(self, frame, size, parameters, degrees, mirror, stipple):
        canvas = self.app.rgb_canvas
        rgb_poly,_ = overlap(parameters,size)
        w,h = size
        if len(rgb_poly)>=3:
            coords = [(max(1,min(w-2,x*w)),max(1,min(h-2,y*h))) for x,y in rgb_poly]
            canvas.create_polygon(coords,fill="",outline=CYAN,width=2,tags="alignment")
        if not frame.get("signal_present"):
            return f"RGB 覆盖 {area(rgb_poly)*100:.1f}% · 光强关闭，仅显示范围"
        segments = contours(frame,degrees,mirror)
        for seg in segments:
            canvas.create_line(*project(seg,size,parameters),fill=YELLOW,width=2,
                               stipple=stipple,tags="alignment")
        return f"RGB 覆盖 {area(rgb_poly)*100:.1f}% · 光强边缘 {len(segments)} 段"
