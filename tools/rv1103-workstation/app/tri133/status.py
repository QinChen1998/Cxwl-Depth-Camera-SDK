"""Compact V1.3.3 live telemetry. Keep timed results distinct from current samples."""
import tkinter as tk
from tkinter import ttk

from . import FRAME, TEST_SECONDS
from theme import COLORS

WHITE = COLORS["surface"]
MUTED = "#53677f"
INK = COLORS["text"]
BLUE = "#155ab9"
GREEN = "#087257"
AMBER = "#a45306"
RED = "#b3263c"


class StatusStrip(tk.Frame):
    def __init__(self, app):
        super().__init__(app.connection.master, bg=COLORS["background"])
        self.app = app
        self.columnconfigure(0, weight=1)
        self.live = tk.Frame(self, bg=WHITE)
        self.live.grid(row=0, column=0, sticky="ew")
        self.metrics = tk.Frame(self.live, bg=WHITE)
        self.metrics.grid(row=0, column=0, sticky="ew")
        self.live.columnconfigure(0, weight=1)
        self.values = {}
        self.headings = {}
        for i, (key, title) in enumerate((
            ("tof", "ToF 实时 · Hz"), ("rgb", "RGB 实时 · Hz"), ("imu", "IMU 实时 · Hz"),
            ("out", "同步输出 · Hz"), ("limit", "同步误差上界 · ms"),
        )):
            self.metrics.columnconfigure(i, weight=1, uniform="metrics")
            self.headings[key] = self.label(self.metrics, title, MUTED)
            self.headings[key].grid(row=0, column=i, sticky="w", padx=10, pady=(4, 0))
            value = self.label(self.metrics, "—", INK, size=14, bold=True)
            value.grid(row=1, column=i, sticky="w", padx=10, pady=(0, 3))
            self.values[key] = value
        self.events = tk.Frame(self.live, bg=WHITE)
        self.events.grid(row=0, column=1, sticky="nsew")
        self.events.columnconfigure(0, weight=1)
        self.events.rowconfigure(0, weight=1)
        self.events.rowconfigure(1, weight=1)
        self.event_title = self.label(self.events, "本次采集累计", MUTED)
        self.event_title.grid(row=0, column=0, sticky="w", padx=8, pady=(3, 0))
        counters = self.counter_row = tk.Frame(self.events, bg=WHITE)
        counters.grid(row=1, column=0, sticky="w")
        self.counters = []
        for title in ("帧号跳变", "IMU 断档", "发送溢出"):
            label = self.label(counters, title, MUTED, bold=True)
            label.pack(side="left", padx=8, pady=(0, 4))
            self.counters.append((title,label))
        self.toggle = ttk.Button(self.events, text="帧详情 ▾", style="Layout.TButton", command=self.expand)
        self.toggle.grid(row=0, rowspan=2, column=1, padx=8)
        self.details = ttk.Label(self, textvariable=app.state, style="Muted.TLabel")
        self.details.grid(row=2, column=0, sticky="ew", padx=8, pady=2)
        self.details.grid_remove()
        self.banner = tk.Frame(self)
        self.banner.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self.banner.columnconfigure(1, weight=1)
        self.badge = self.label(self.banner, "", BLUE, bold=True)
        self.badge.grid(row=0, column=0, sticky="w", padx=10, pady=5)
        self.caption = self.label(self.banner, "", MUTED)
        self.caption.grid(row=0, column=1, sticky="w", padx=8)
        self.progress = ttk.Progressbar(self.banner, maximum=TEST_SECONDS, length=50)
        self.banner.grid_remove()
        self.report = tk.Frame(self,bg=WHITE)
        self.report.grid(row=1,column=0,sticky="ew",pady=(4,0))
        self.summary = tk.Frame(self.report)
        self.summary.grid(row=0,column=0,sticky="nsew")
        self.test_title = self.label(self.summary,"",MUTED)
        self.test_title.pack(padx=12,pady=(4,0))
        self.verdict = self.label(self.summary,"",GREEN,14,True)
        self.verdict.pack(padx=12,pady=(0,4))
        self.results = {}
        for i,name in enumerate(("ToF","RGB","IMU"),1):
            cell = tk.Frame(self.report,bg=WHITE,highlightthickness=1,highlightbackground=COLORS["border"])
            cell.grid(row=0,column=i,sticky="nsew",padx=(4,0))
            self.report.columnconfigure(i,weight=1,uniform="results")
            line = tk.Frame(cell,bg=WHITE)
            line.pack(anchor="w",padx=8,pady=(4,0))
            reading = self.label(line,"",INK,11,True)
            reading.grid(row=0,column=0,sticky="w")
            verdict = self.label(line,"",GREEN,9,True)
            verdict.grid(row=0,column=1,sticky="w",padx=(8,0))
            rule = self.label(cell,"",MUTED)
            rule.pack(anchor="w",padx=8,pady=(0,4))
            self.results[name]=(cell,reading,verdict,rule)
        self.reason = self.label(self.report,"",RED)
        self.reason.configure(anchor="w",justify="left",bg="#ffedef")
        self.reason.grid(row=1,column=0,columnspan=4,sticky="ew",ipadx=8,ipady=3)
        self.report.grid_remove()
        self.compact = None
        self.tight = False
        self.target = 15
        self.preset = None
        self.bind("<Configure>", self.arrange)

    @staticmethod
    def label(parent, text, color, size=9, bold=False):
        return tk.Label(parent, text=text, fg=color, bg=WHITE, bd=0, padx=0, pady=0,
                        font=("Microsoft YaHei UI",size,"bold" if bold else "normal"))

    def arrange(self, event):
        self.details.configure(wraplength=max(140,event.width-24))
        self.reason.configure(wraplength=max(140,event.width-24))
        self.caption.configure(wraplength=max(120,event.width-self.badge.winfo_reqwidth()-55))
        width = event.width / self.app.dpi
        compact, tight = width < 1050, width < 710
        if (compact,tight) == (self.compact,self.tight):
            return
        self.compact, self.tight = compact, tight
        self.events.grid_configure(row=int(compact),column=int(not compact))
        self.event_title.grid_configure(column=0, rowspan=2 if compact else 1, pady=0)
        self.counter_row.grid_configure(row=0 if compact else 1,column=int(compact),rowspan=2 if compact else 1)
        self.toggle.grid_configure(column=2 if compact else 1)
        self.events.columnconfigure(0,weight=int(not compact))
        self.events.columnconfigure(1,weight=int(compact))
        self.headings["limit"].configure(text="误差上界 · ms" if compact else "同步误差上界 · ms")
        for key,label in self.headings.items():
            label.configure(font=("Microsoft YaHei UI",8 if tight else 9))
        for value in self.values.values():
            value.configure(font=("Microsoft YaHei UI",12 if compact else 14,"bold"))
        for _, reading, verdict, _ in self.results.values():
            reading.configure(font=("Microsoft YaHei UI",9 if tight else 10 if compact else 11,"bold"))
            verdict.grid_configure(row=int(tight),column=int(not tight),padx=0 if tight else (8,0))
        self.criteria()

    def criteria(self):
        target=self.target
        preset=f" · ID {self.preset}" if self.preset is not None and not self.compact else ""
        self.test_title.configure(text=f"{TEST_SECONDS} 秒测频"+("" if self.tight else f" · {target} Hz")+preset)
        for name,(_,_,_,rule) in self.results.items():
            standard="≥ 1704 Hz" if name=="IMU" else f"{target*.97:.2f} – {target*1.03:.2f} Hz"
            rule.configure(text=("" if self.tight else "标准 ")+standard,
                           font=("Microsoft YaHei UI",8 if self.tight else 9))

    def expand(self):
        if self.details.winfo_manager():
            self.details.grid_remove()
            self.toggle.configure(text="帧详情 ▾")
        else:
            self.details.grid()
            self.toggle.configure(text="收起 ▴")

    def reset(self, imu, phase):
        self.imu, self.phase = imu, phase
        self.banner.grid_remove()
        self.report.grid_remove()
        self.clear_rates()
        self.counts(0,0,0)

    def clear_rates(self):
        for key,label in self.values.items():
            disabled = (key=="imu" and not self.imu) or (key in ("out","limit") and not self.phase)
            label.configure(text="未启用" if disabled else "—",fg=MUTED)

    def counts(self, gaps, breaks, drops):
        for i, ((title,label), n) in enumerate(zip(self.counters, (gaps,breaks,drops))):
            value = "—" if i==1 and not self.imu else str(n)
            label.configure(text=f"{title} {value}",fg=(RED if i else AMBER) if n else MUTED)

    def rates(self, tof, rgb, imu, output, kind, meta):
        self.values["tof"].configure(text=f"{tof:.2f}",fg=INK)
        self.values["rgb"].configure(text=f"{rgb:.2f}",fg=INK)
        if self.imu:
            self.values["imu"].configure(text=imu or "—",fg=INK)
        if self.phase:
            self.values["out"].configure(text=f"{output:.2f}",fg=BLUE)
            if kind==FRAME:
                self.values["limit"].configure(text=f"{meta.bound/1e6:.3f} / 5",fg=GREEN)
            else:
                self.values["limit"].configure(text="未同步",fg=AMBER)

    def test_state(self, test):
        result = test.result
        if result:
            self.banner.grid_remove()
            passed = result["status"]=="RATE_PASS"
            bg,fg = ("#d9f6ec",GREEN) if passed else ("#ffe9ec",RED)
            self.target=result["target_hz"]
            self.preset=result.get("preset")
            self.criteria()
            self.summary.configure(bg=bg)
            self.test_title.configure(fg=fg,bg=bg)
            self.verdict.configure(text="通过" if passed else "未通过",fg=fg,bg=bg)
            for i,(name,(cell,reading,verdict,rule)) in enumerate(self.results.items(),1):
                hz=result[name.lower()+"_hz"]
                if hz is None:
                    cell.grid_remove()
                    self.report.columnconfigure(i,weight=0,uniform="")
                    continue
                self.report.columnconfigure(i,weight=1,uniform="results")
                cell.grid()
                ok=not result["issues"][name]
                digits=2 if name=="IMU" else 3
                reading.configure(text=f"{name}  {hz:.{digits}f} Hz")
                verdict.configure(text="达标" if ok else "未达标",fg=GREEN if ok else RED)
            reasons=[name+" "+"、".join(notes) for name,notes in result["issues"].items() if notes]
            if reasons:
                self.reason.configure(text="    ".join(reasons))
                self.reason.grid()
            else:
                self.reason.grid_remove()
            self.report.grid()
        else:
            self.message("频率测试", "", BLUE, "#e5f0ff")
            self.caption.grid_remove()
            self.progress.grid(row=0,column=1,sticky="ew",padx=12)
            self.tick(test,0)

    def tick(self,test,seconds):
        self.progress.configure(value=seconds)
        clock = f"{seconds} / {TEST_SECONDS} 秒" if test.started else "等待有效画面"
        self.badge.configure(text="频率测试    "+clock)

    def message(self, title, detail, fg=AMBER, bg="#fff2dc"):
        self.report.grid_remove()
        self.progress.grid_remove()
        self.banner.configure(bg=bg)
        self.badge.configure(text=title,fg=fg,bg=bg)
        self.caption.configure(text=detail,fg=fg,bg=bg)
        self.caption.grid()
        self.banner.grid()
