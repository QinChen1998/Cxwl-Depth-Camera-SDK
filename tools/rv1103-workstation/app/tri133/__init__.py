"""V1.3.3 workstation receiver. No PC-side temporal matching or sensor writes."""
import csv
import hashlib
import json
import queue
import re
import shutil
import struct
import subprocess as sp
import threading
import time
from collections import deque, namedtuple
from dataclasses import dataclass
from pathlib import Path

from .deployment import BOOT, IDLE, OWNER, Deployment

ROOT = Path(__file__).resolve().parent
UART_GUARD = ROOT.parent / "tools" / "iic_h265_preview" / "imu_uart.sh"
FLAGS = getattr(sp, "CREATE_NO_WINDOW", 0)
IMU, FRAME, DIAG, END, PREVIEW = range(1, 6)
META = struct.Struct("<9Q8I6hI")
Meta = namedtuple("Meta", "rgb center publish imu imu_seq sof0 sof span bound rgb_id seq frame epoch warning reason streak drops gx gy gz ax ay az tick")
BATCH = struct.Struct("<4Q4I")
RAW = struct.Struct("<6hI")
HEADER = struct.Struct("<4I")
FIELDS = "seq,rgb_id,frame,rgb_ns,center_ns,imu_ns,imu_seq,span_ns,bound_ns,flags,warning,epoch,delivered,gx,gy,gz,ax,ay,az,sof0,sof,publish_ns,host_us"
LIMIT = 5_000_000
TEST_SECONDS = 120

# UI index and independent command readback check. The bridge uses Config::set_mode.
PRESETS = (
    ("8x8","standard",0x40), ("8x8","long-range",0x41), ("8x8","high",0x42),
    ("8x8","dual",0x40), ("8x8","long-range-dual",0x41),
    ("16x16","standard",0x43), ("16x16","high",0x44), ("16x16","dual",0x43),
    ("32x32","standard",0x45), ("32x32","high",0x46), ("32x32","dual",0x45),
    ("48x32","standard",0x47), ("48x32","high",0x48), ("48x32","dual",0x47),
)


@dataclass(frozen=True)
class Settings:
    hz: int = 15
    high: bool = False
    imu: bool = True
    iq: int = 0
    frames: int | None = None  # Only offline engineering audits specify a frame budget.
    take: bool = True
    h265: bool = False
    sync: str = ""
    preset: int | None = None
    signal: bool = True

    def __post_init__(self):
        if type(self.preset) is int and 0<=self.preset<len(PRESETS):
            object.__setattr__(self,"high",self.accuracy=="high")

    @property
    def mode_id(self):
        if self.preset is None:
            return (11 if self.hz==15 else 5)+int(self.high)
        if type(self.preset) is not int or not 0<=self.preset<len(PRESETS):
            raise ValueError("ToF 预设编号应为 0～13")
        return self.preset

    @property
    def accuracy(self):
        return PRESETS[self.mode_id][1]

    @property
    def resolution(self):
        return PRESETS[self.mode_id][0]

    @property
    def sync_mode(self):
        return self.sync or ("phase" if self.hz==15 and self.accuracy in ("standard","high") else "int")

    @property
    def phase(self):
        return self.sync_mode == "phase"

    def bridge(self, port=0):
        return [str(ROOT / "bridge.exe"), str(port), str(self.hz), str(int(self.high)),
                str(int(self.imu)), str(self.iq), "live" if self.frames is None else str(self.frames), str(int(self.take)),
                str(int(self.h265)), str(("phase","int","off").index(self.sync_mode)),
                "auto" if self.preset is None else str(self.mode_id), str(int(self.signal))]

    def configure(self):
        result = sp.run(self.bridge(), capture_output=True, timeout=6, creationflags=FLAGS)
        if result.returncode:
            raise ValueError("配置无效。phase 仅用于 15 Hz 普通或高精度，H.265 仅支持 15 Hz。")
        *numbers, args = result.stdout.decode("ascii").strip().split(" ", 7)
        if len(numbers)!=7 or not re.fullmatch(r"[a-z0-9 -]+", args):
            raise ValueError("C++ 配置输出异常")
        config=dict(zip(("profile","mode","rows","cols","period_ms","step","signal"),map(int,numbers)),args=args)
        if (config["mode"]!=self.mode_id or config["signal"]!=self.signal or
            f"{config['cols']}x{config['rows']}"!=self.resolution or
            f"--tof-accuracy {self.accuracy} " not in args):
            raise ValueError("C++ 配置与所选 ToF 预设不符")
        return config


def rate(n, first, last, step=1):
    return (n-step)*1e9/(last-first) if last > first else 0.


def info(rows, imu=True, synced=True, hz=15, step=None):
    if step is None:
        step=2 if hz==15 else 1  # legacy Auto callers
    if not rows:
        return {"n": 0}
    a, b = rows[0][0], rows[-1][0]
    valid = [m for m, _, _ in rows if synced and m.center and m.rgb and (m.imu or not imu)]
    spans = sorted(m.span for m in valid)
    # Measure output cadence in non-overlapping groups of 5 nominal seconds.
    # Use delivered frames, never make up missing frames from source counters.
    intervals=5*hz
    windows=[]
    for i in range(intervals,len(rows),intervals):
        x,y=rows[i-intervals][0],rows[i][0]
        tof=(x.center,y.center) if synced and x.center and y.center else (x.publish,y.publish)
        windows.append((rate(intervals+1,x.rgb,y.rgb),rate(intervals+1,*tof)))
    rgb_gaps=tof_gaps=rgb_lost=tof_lost=0
    prev=a
    for m,_,_ in rows[1:]:
        rgb_gaps+=m.rgb_id!=prev.rgb_id+1
        tof_gaps+=m.seq!=prev.seq+1 or m.frame!=prev.frame+step
        rgb_lost+=max(0,m.rgb_id-prev.rgb_id-1)
        tof_lost+=max(0,m.seq-prev.seq-1,(m.frame-prev.frame)//step-1)
        prev=m
    return dict(n=len(rows), seconds=(b.rgb-a.rgb)/1e9, delivered=sum(k==FRAME for m,k,g in rows),
                rgb_gaps=rgb_gaps,tof_gaps=tof_gaps,rgb_lost=rgb_lost,tof_lost=tof_lost,
                rate_windows=len(windows),outside_3pct=sum(any(abs(v-hz)>hz*.03 for v in w) for w in windows),
                rgb_outside=sum(abs(w[0]-hz)>hz*.03 for w in windows),
                tof_outside=sum(abs(w[1]-hz)>hz*.03 for w in windows),
                rgb_min_hz=min((w[0] for w in windows),default=None),tof_min_hz=min((w[1] for w in windows),default=None),
                previews=sum(k==PREVIEW for m,k,g in rows), gaps=sum(g for m,k,g in rows),
                warnings=sum(bool(m.warning) for m,k,g in rows), missing=len(rows)-len(valid) if synced else None,
                over=sum(m.bound >= LIMIT or m.span >= LIMIT for m in valid) if synced else None,
                p99_ms=spans[(len(spans)*99-1)//100]/1e6 if spans else None,
                peak_ms=max(spans)/1e6 if spans else None,
                bound_ms=max((m.bound for m in valid),default=0)/1e6 if valid else None,
                rgb_hz=rate(len(rows),a.rgb,b.rgb), tof_hz=rate(len(rows),a.center,b.center)
                if synced and a.center and b.center else rate(len(rows),a.publish,b.publish))


class Frequency:
    """Monotonic host clock defines the interval only. Rates use board timestamps."""
    def __init__(self):
        self.lock=threading.Lock()
        self.started=None
        self.result=None
        self.rows=[]
        self.batches=0
        self.first=self.last=0
        self.breaks=self.drops=0

    def observe(self, stream, host, row=None):
        with self.lock:
            if self.started is None:
                # Exclude deployment, warmup and the initial synchronization lock.
                if row is None or row[1]==DIAG or (stream.cfg.imu and not stream.samples):
                    return
                if stream.video and not stream.video.joined:
                    return
                self.started=host
                self.breaks,self.drops=stream.breaks,stream.drops
            if self.result or host>=self.started+TEST_SECONDS*1_000_000_000:
                return
            if row is None:
                if not self.batches:
                    self.first=stream.done
                self.last=stream.done
                self.batches+=1
            else:
                self.rows.append(row)

    def elapsed(self, now):
        return 0 if self.started is None else max(0,min(TEST_SECONDS,(now-self.started)/1e9))

    def complete(self, stream, now):
        if self.elapsed(now)<TEST_SECONDS or self.result:
            return False
        with self.lock:
            cfg=stream.cfg
            stats=info(self.rows,cfg.imu,cfg.phase,cfg.hz,stream.step)
            imu=rate(self.batches*24,self.first,self.last,24)
            # Use the same checks for the overall verdict and the per-sensor results.
            issues={"ToF":[], "RGB":[]}
            for label, key in (("ToF","tof"),("RGB","rgb")):
                if abs(stats[key+"_hz"]-cfg.hz)>cfg.hz*.03:
                    issues[label].append("平均频率超出范围")
                if stats[key+"_outside"]:
                    issues[label].append(f"{stats[key+'_outside']} 个分段超出范围")
                if stats["seconds"]<TEST_SECONDS-1:
                    issues[label].append("有效时长不足")
            if cfg.imu:
                issues["IMU"]=[]
                if imu<1704:
                    issues["IMU"].append("平均频率低于 1704 Hz")
                if self.last-self.first<(TEST_SECONDS-1)*1e9:
                    issues["IMU"].append("有效时长不足")
                if stream.breaks!=self.breaks:
                    issues["IMU"].append(f"断档 {stream.breaks-self.breaks} 次")
            if stream.drops!=self.drops:
                issues["传输"]=[f"发送溢出 {stream.drops-self.drops} 次"]
            good=not any(issues.values())
            self.result=dict(status="RATE_PASS" if good else "RATE_FAIL",seconds=TEST_SECONDS,
                             target_hz=cfg.hz,issues=issues,preset=cfg.mode_id,resolution=cfg.resolution,
                             accuracy=cfg.accuracy,signal=cfg.signal,sync=cfg.sync_mode,h265=cfg.h265,
                             rgb_hz=stats["rgb_hz"],tof_hz=stats["tof_hz"],imu_hz=imu if cfg.imu else None,
                             breaks=stream.breaks-self.breaks,drops=stream.drops-self.drops,details=stats)
            self.rows.clear()
            return True


class Stream:
    def __init__(self, cfg, directory, log):
        self.cfg, self.directory, self.log = cfg, directory, log
        self.live=cfg.frames is None
        cols,rows=map(int,cfg.resolution.split("x"))
        self.zones=cols*rows
        self.step=2 if cols>=32 else 1
        self.rows=deque(maxlen=76) if self.live else []
        self.history=deque(maxlen=400)
        self.test=None
        self.total=0
        self.matched = deque(maxlen=8)  # Only validated FRAMEs, independent of display.
        self.latest = None
        self.batches = deque(maxlen=400)
        self.lock = threading.Lock()
        self.boot = self.first = self.done = self.host0 = self.host1 = 0
        self.samples = self.breaks = self.gaps = self.drops = self.frames = self.previews = 0
        self.minimum = self.host_min = None
        self.stamps, self.arrivals = deque(), deque()
        self.last_seq = self.last_epoch = None
        self.ended = False
        self.paints = 0
        self.valid = self.signal = 0
        self.measured = deque(maxlen=76)
        self.epoch_start = 0
        self.last_match = 0
        self.steady_first = self.steady_done = self.steady_samples = 0
        self.generation = 0
        self.video = None
        if cfg.h265:
            from .video import Video
            self.video = Video(self)

    def reset_live(self):
        with self.lock:
            self.batches.clear()
            self.matched.clear()
            self.latest = None
            self.generation += 1
            if self.video and not self.ended:
                self.video.clear()

    def batch(self, data, host):
        first, lo, hi, done, timer, epoch, words, flags = BATCH.unpack_from(data)
        gap = (flags or words >= 2048 or done <= self.done or not done <= lo < hi or
               (self.samples and (first != self.last_seq or epoch != self.last_epoch)))
        if gap:
            self.breaks += 1
            self.history.clear()
            self.last_match = 0
            self.stamps.clear()
            self.arrivals.clear()
            self.reset_live()
            self.log(f"IMU 断档 · epoch {epoch} · 首样本 {first} · flags {flags}")
        if not self.samples:
            self.first, self.host0 = done, host
        self.done, self.host1 = done, host
        self.samples += 24
        self.last_seq, self.last_epoch = first+24, epoch
        samples = tuple(RAW.iter_unpack(data[BATCH.size:]))
        self.history.append((first, epoch, samples))
        with self.lock:
            self.batches.append((first, epoch, done, host, samples))
        if self.test:
            self.test.observe(self,host)
        if self.boot and done >= self.boot + 30_000_000_000:
            if not self.steady_first:
                self.steady_first = done
            self.steady_samples += 24
            self.steady_done = done
            if not self.epoch_start or gap:
                self.epoch_start = done
            for window, now, field in ((self.stamps,done,"minimum"),(self.arrivals,host,"host_min")):
                while window and now-window[0]>1_000_000_000:
                    window.popleft()
                if done-self.epoch_start>=1_000_000_000:
                    value = len(window)*24
                    if getattr(self,field) is None or value < getattr(self,field):
                        setattr(self,field,value)
                window.append(now)

    def image(self, kind, data, host):
        m = Meta(*META.unpack_from(data))
        prev = self.rows[-1][0] if self.rows else None
        if not self.rows:
            self.boot = m.sof0
        gap = bool(prev and (m.rgb_id != prev.rgb_id+1 or m.seq != prev.seq+1 or
                   m.frame != prev.frame+self.step or m.rgb <= prev.rgb or
                   (self.cfg.phase and m.epoch != prev.epoch)))
        self.gaps += int(gap)
        if m.warning:
            self.log(f"ToF 告警 0x{m.warning:02X} · #{m.seq} · 采集继续")
        self.drops = max(self.drops,m.drops)
        self.rows.append((m,kind,gap))
        self.total+=1
        with self.lock:
            self.measured.append((m,kind))
        if kind == FRAME:
            if gap or m.drops or m.reason or m.streak<15 or m.bound >= LIMIT:
                raise ValueError("未通过同步连续性检查")
            if not self.boot or m.sof0 != self.boot or not m.sof or abs(m.rgb-m.sof)>=1_000_000:
                raise ValueError("FRAME SOF 异常")
            if self.cfg.imu:
                matched = next((values[m.imu_seq-start] for start,epoch,values in reversed(self.history)
                                if epoch==m.epoch and start<=m.imu_seq<start+24), None)
                if matched != m[17:] or m.imu_seq<=self.last_match or abs(m.imu-m.rgb)>=1_000_000:
                    raise ValueError("同步帧与全速六轴样本不匹配")
                self.last_match = m.imu_seq
            self.frames += 1
        elif kind == PREVIEW:
            self.previews += 1
        if kind != DIAG:
            count = self.zones
            if not self.cfg.signal and any(data[129144:132216]):
                raise ValueError("光子关闭时收到非零光强数据")
            self.signal += sum(struct.unpack_from(f"<{count}H",data,129144))
            self.valid += int.from_bytes(data[132216:132216+count//8],"little").bit_count()
        with self.lock:
            item = (kind,m,data if kind!=DIAG else None,host)
            if kind==DIAG:
                self.latest = item
                self.matched.clear()
                if self.video:
                    self.video.pending.clear()
            elif self.video:
                self.video.offer(m.rgb,item,rgb=False)
            else:
                self.latest = item
                if kind==FRAME:
                    self.matched.append((m,data))
        if self.test:
            self.test.observe(self,host,self.rows[-1])
        if not self.live and len(self.rows)%150==0:
            self.log(f"{len(self.rows)}/{self.cfg.frames} · 放行 {self.frames} · 预览 {self.previews} · IMU {self.samples} 样本")

    def record(self, records, errors):
        try:
            self.write_records(records)
        except Exception as exc:
            errors.append(exc)

    def write_records(self, records):
        with (self.directory/'triplets.csv').open('w',newline='',encoding='ascii') as f, \
             (self.directory/'imu.bin').open('wb') as wire:
            f.write(FIELDS+"\n")
            writer=csv.writer(f,lineterminator="\n")
            for record in iter(records.get,None):
                if isinstance(record,bytes):
                    wire.write(record)
                else:
                    writer.writerow(record)

    def read(self, pipe):
        records, errors=queue.Queue(maxsize=2048), []
        recorder=threading.Thread(target=self.record,args=(records,errors),daemon=True)
        if not self.live:
            recorder.start()
        try:
            while True:
                if errors:
                    raise errors[0]
                block = pipe.read(16)
                if len(block)!=16:
                    raise RuntimeError("未收到 END，检查 client.err 和 board.log")
                magic,kind,n,index=HEADER.unpack(block)
                if magic!=0x31495254 or {1:432,2:132408,3:120,4:0,5:132408}.get(kind)!=n:
                    raise ValueError("桥接数据格式异常")
                data=pipe.read(n)
                host=time.perf_counter_ns()
                if len(data)!=n:
                    raise RuntimeError("接收短包")
                if kind==END:
                    self.ended=True
                    return
                if kind==IMU:
                    self.batch(data,host)
                    if not self.live:
                        records.put_nowait(data)
                elif self.live:
                    self.image(kind,data,host)
                else:
                    m=Meta(*META.unpack_from(data))
                    records.put_nowait([m.seq,m.rgb_id,m.frame,m.rgb,m.center,m.imu,m.imu_seq,m.span,m.bound,
                                     m.reason,m.warning,m.epoch,int(kind==FRAME),*m[17:23],m.sof0,m.sof,m.publish,host//1000])
                    self.image(kind,data,host)
        except queue.Full as exc:
            raise RuntimeError("本机记录队列已满，停止本轮") from exc
        finally:
            self.reset_live()
            if recorder.is_alive():
                records.put(None,timeout=3)
                recorder.join(4)
            if errors:
                raise errors[0]
            if recorder.is_alive():
                raise RuntimeError("文件写入超时")

    def stats(self):
        if self.live:
            return dict(total=self.total,delivered=self.frames,previews=self.previews,
                        samples=self.samples,imu_hz=rate(self.samples,self.first,self.done,24),
                        gaps=self.gaps,breaks=self.breaks,drops=self.drops,paints=self.paints,
                        decoded=self.video.count if self.video else None,
                        frequency=self.test.result if self.test else None)
        boot=[r for r in self.rows if r[0].rgb<self.boot+30_000_000_000]
        steady=[r for r in self.rows if r[0].rgb>=self.boot+30_000_000_000]
        def summarize(group):
            return info(group,self.cfg.imu,self.cfg.phase,self.cfg.hz,self.step)
        return dict(boot=summarize(boot),steady=summarize(steady),all=summarize(self.rows),samples=self.samples,
                    steady_imu_hz=rate(self.steady_samples,self.steady_first,self.steady_done,24),
                    imu_hz=rate(self.samples,self.first,self.done,24),host_hz=rate(self.samples,self.host0,self.host1,24),
                    minimum=self.minimum,host_min=self.host_min,breaks=self.breaks,drops=self.drops,
                    video=self.video.stats() if self.video else None,
                    valid=self.valid,signal=self.signal,paints=self.paints,end=self.ended)

def imu_windows(directory,start,end):
    result=sp.run([str(ROOT/"imu_windows.exe"),str(start),str(end)],cwd=directory,
                  capture_output=True,timeout=60,creationflags=FLAGS)
    if result.returncode:
        raise ValueError("IMU 采样窗口复核失败 · "+result.stderr.decode("utf8","replace"))
    return json.loads(result.stdout)


def adb(*args,timeout=15):
    exe=shutil.which("adb")
    if not exe:
        raise RuntimeError("未找到系统 ADB，请安装 Android platform-tools 并加入 PATH")
    result=sp.run([exe,*args],capture_output=True,timeout=timeout,creationflags=FLAGS)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).decode("utf8","replace").strip() or f"ADB {result.returncode}")
    return result.stdout.decode("utf8","replace").strip()


def adb_states(*,timeout=15):
    """Keep offline states for the UI, but never target an ambiguous serial."""
    states={}
    for line in adb("devices","-l",timeout=timeout).splitlines():
        fields=line.split()
        if len(fields)<2 or line.startswith("List of devices") or not re.fullmatch(r"[a-zA-Z0-9_-]+",fields[0]):
            continue
        serial,state=fields[:2]
        states[serial]="duplicate" if serial in states else state
    return states


def devices():
    return [serial for serial,state in adb_states().items() if state=="device"]


class Session:
    def __init__(self,serial,cfg,directory,notify=print):
        if not re.fullmatch("[a-zA-Z0-9_-]+",serial):
            raise ValueError("请选择 ADB 设备")
        self.serial,self.cfg,self.directory,self.notify=serial,cfg,Path(directory),notify
        self.stop=threading.Event()
        self.finished=threading.Event()
        self.stream=Stream(cfg,self.directory,self.log)
        self.result={}
        self.pid=self.remote=self.port=self.error=self.iq=""
        self.proc=self.rx=self.vrx=None
        self.video_port=""
        self.lines=deque(maxlen=1024)
        self.test_only=False
        self.test_index=0
        self.completed=None
        self.logs=threading.Lock()
        self.validated=False
        self.recoverable=False
        self.link_lost=False
        self.readback=None
        self.uart2="not_checked" if cfg.imu else "skipped"
        self.deployment=Deployment(self)

    def log(self,line):
        with self.logs:
            with (self.directory/'monitor.log').open('a',encoding='utf8') as f:
                print(time.strftime("%H:%M:%S"),line,file=f)
        self.notify(line)

    def shell(self,cmd):
        return adb("-s",self.serial,"shell",cmd)

    def start_test(self, *, standalone=False):
        if self.stop.is_set() or self.finished.is_set() or (self.stream.test and not self.stream.test.result):
            return
        self.test_only=standalone
        self.test_index+=1
        self.completed=None
        self.stream.test=Frequency()
        self.notify(f"频率测试 · 从有效画面开始计时 {TEST_SECONDS} 秒")

    def check_timer(self):
        test=self.stream.test
        if test and test.complete(self.stream,time.perf_counter_ns()):
            r=test.result
            if self.test_only:
                self.stop.set()
            label="通过" if r["status"]=="RATE_PASS" else "未通过"
            imu=f" · IMU {r['imu_hz']:.2f} Hz" if self.cfg.imu else ""
            summary=(f"ID {r['preset']} · {r['resolution']} · {r['accuracy']} · 请求 {r['target_hz']} Hz · "
                     f"{TEST_SECONDS} 秒频率测试{label} · ToF {r['tof_hz']:.3f} Hz · RGB {r['rgb_hz']:.3f} Hz"+imu)
            self.completed=summary
            self.log(summary+(" · 正在恢复" if self.test_only else " · 持续预览中"))
            path=self.directory/f"frequency_{self.test_index:03d}.json"
            path.write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding="utf8")

    def prepare(self):
        self.config=self.cfg.configure()
        self.stream.step=self.config["step"]
        self.stream.zones=self.config["cols"]*self.config["rows"]
        self.log(f"{self.serial} · V1.3.3 · {self.config}")
        self.initial_devices=set(devices())
        if self.serial not in self.initial_devices:
            raise RuntimeError(f"ADB · {self.serial} 已离线或板号不唯一，未部署。请核对最新设备列表。")
        identity=self.shell("grep Serial /proc/cpuinfo; cat /proc/sys/kernel/random/boot_id; tr '\\000' ' ' </proc/device-tree/compatible;echo; pidof rkipc || :")
        self.log(identity)
        lines=[s.strip() for s in identity.splitlines() if s.strip()]
        if (len(lines)<3 or lines[0].split()[-1]!=self.serial or 'rockchip,rv1103' not in lines[2].split()
                or not BOOT.fullmatch(lines[1])):
            raise RuntimeError("RV1103 板号、板型或启动标识不符")
        self.boot_id=lines[1]
        self.had_camera=len(lines)>3
        self.deployment.acquire()
        self.deployment.retry_pending()
        if self.stop.is_set():
            return
        idle=self.shell(IDLE+" && echo IDLE || exit 1")
        if idle!="IDLE":
            raise RuntimeError("板端已有采集或无法确认空闲，未部署")
        if self.had_camera and not self.cfg.take:
            raise RuntimeError("rkipc 正在使用相机，未允许接管，未部署")
        path,owner_digest=self.deployment.allocate()
        adb("-s",self.serial,"push",str(ROOT/"board")+"/.",path+"/",timeout=30)
        version=self.shell("cd "+path+" && chmod 700 bin/* && cat VERSION")
        if version!="V1.3.3":
            raise RuntimeError("部署版本不匹配")
        files=[f for f in (ROOT/"board").rglob("*") if f.is_file()]
        digests={f.relative_to(ROOT/"board").as_posix():hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
        digests[OWNER]=owner_digest
        if self.cfg.imu:
            if not UART_GUARD.is_file():
                raise RuntimeError("缺少 imu_uart.sh，请完整解压工作台")
            digests[UART_GUARD.name]=hashlib.sha256(UART_GUARD.read_bytes()).hexdigest()
            adb("-s",self.serial,"push",str(UART_GUARD),path+"/"+UART_GUARD.name)
        actual=self.shell("cd "+path+" && find . -type f -exec sha256sum {} \\;")
        if {s.split()[1][2:]:s.split()[0] for s in actual.splitlines() if s.strip()}!=digests:
            raise RuntimeError("板端部署摘要不匹配")
        self.port=self.forward(18862)
        if self.cfg.h265:
            self.video_port=self.forward(8840)
        self.log("完整 board 部署校验通过")
        if self.cfg.imu and not self.stop.is_set():
            self.prepare_int1()

    def prepare_int1(self):
        """Source the verified guard directly under adbd, before run.sh takes the camera."""
        self.log("IMU · 正在检查 GPIO42，只有确认 UART2_M1 调试占用才临时释放引脚…")
        # This BSP uses legacy ADB shell. Require the guard verdict AND lock cleanup
        # marker because a successful adb process alone does not confirm shell success.
        cmd=f"""set -eu
cd {self.remote}
fail() {{ echo "IMU ERROR $*"; exit 1; }}
test "$(cat /proc/sys/kernel/random/boot_id)" = "{self.boot_id}" &&
test "$(awk '/^Serial/ {{print $NF}}' /proc/cpuinfo)" = "{self.serial}" || fail "板号或启动标识变化"
lock=/run/rv1103_imu_workstation.lock
mkdir "$lock" || fail "IMU 正在使用或部署"
trap 'rmdir "$lock" && echo UART_GUARD_DONE' EXIT
trap 'exit 1' HUP TERM INT PIPE
test ! -e /run/tri_middleware.lock && ! pidof tri_imu tri_consumer >/dev/null || fail "三路采集正在使用"
. ./imu_uart.sh"""
        self.uart2="unconfirmed"
        try:
            reply=self.shell(cmd)
        except (RuntimeError, OSError, sp.TimeoutExpired) as exc:
            raise RuntimeError(f"GPIO42 检查未确认，未启动采集 · {exc}") from exc
        lines=[s.strip() for s in reply.splitlines() if s.strip()]
        if lines==["IMU UART READY","UART_GUARD_DONE"]:
            self.uart2="ready"
            self.log("IMU · GPIO42 已是输入，未切换 UART2。")
        elif lines==["IMU UART RELEASED","UART_GUARD_DONE"]:
            self.uart2="released"
            self.log("IMU · 已临时释放 UART2 调试引脚，GPIO42/43 已读回为输入。停止后保持释放，重启后重新检查。")
        else:
            reason=next((x.removeprefix("IMU ERROR ") for x in lines if x.startswith("IMU ERROR ")),
                        "未确认 GPIO42 状态或 IMU 锁清理 · "+reply[-200:])
            raise RuntimeError("IMU · "+reason+"，未启动采集")

    def forward(self, remote):
        port=adb("-s",self.serial,"forward","tcp:0",f"tcp:{remote}")
        if not port.isdecimal() or not 1<=int(port)<=65535:
            raise RuntimeError("转发端口无效")
        self.log(f"localhost:{port} → {remote}")
        return port

    def terminate_owned(self,reconnect=False):
        if not self.pid or (not reconnect and self.proc.poll() is not None):
            return
        proc=f"/proc/{self.pid}"
        cmd=(f'test "$(readlink {proc}/cwd)" = "{self.remote}" && '
             f'test "$(tr \'\\000\' \' \' <{proc}/cmdline)" = "sh run.sh {self.config["args"]} " && '
             f'kill -TERM {self.pid}')
        try:
            self.shell(cmd)
        except Exception as exc:
            if reconnect or self.proc.poll() is None:
                raise RuntimeError("未能核验本轮启动进程或发送停止请求，请核对设备连接") from exc

    def board_log(self):
        with (self.directory/"board.log").open("w",encoding="utf8") as file:
            for data in self.proc.stdout:
                s=data.decode("utf8","replace").strip()
                if not s:
                    continue
                print(s,file=file,flush=True)
                self.lines.append(s)
                if s.startswith('{"verified":'):
                    try:
                        self.readback=json.loads(s)
                    except ValueError:
                        self.log("ToF 读回格式异常")
                if re.fullmatch(r"APP_PID=[1-9]\d*",s):
                    self.pid=s.split("=")[1]
                if s.startswith(("CONTINUOUS","PROFILE ","H265_STATS","RKMPI H265","PROFILE_STATS","TOF_PRESET","IMU ","IQ_","SUMMARY ","RUN_RESTORED","TRI_STOPPED")) or "error" in s.lower():
                    self.log(s)
                if s.startswith("IQ_FALLBACK"):
                    self.iq="标定未生效，沿用原 IQ"
                    self.log(self.iq)
                elif s.startswith("IQ_VERIFIED"):
                    self.iq="试拍验证完成"
                elif s.startswith("IQ_INSTALLED"):
                    self.iq="已保存 IQ"
                elif s.startswith("RUN_DIR="):
                    self.validated=True

    def receive_video(self, failures):
        try:
            self.stream.video.receive(self.vrx.stdout)
            if self.vrx.wait(4):
                raise RuntimeError("H.265 连接异常，见 h265.err")
            if self.stream.live:
                if not self.stop.is_set():
                    raise RuntimeError("H.265 预览中断")
            elif len(self.stream.video.points)!=self.cfg.frames:
                raise RuntimeError("H.265 未收到预计的全部帧")
        except Exception as exc:
            failures.append("H.265 · "+str(exc))

    def collect(self):
        failures=[]
        def consume():
            try:
                self.stream.read(self.rx.stdout)
            except Exception as exc:
                failures.append(str(exc))
        with (self.directory/"client.err").open("wb") as err:
            self.rx=sp.Popen(self.cfg.bridge(self.port),stdout=sp.PIPE,stderr=err,
                             creationflags=FLAGS,bufsize=262144)
            receiver=threading.Thread(target=consume,daemon=True)
            receiver.start()
            try:
                if self.cfg.h265:
                    with (self.directory/"h265.err").open("wb") as error:
                        self.vrx=sp.Popen([str(ROOT/"bridge.exe"),"--video",self.video_port],
                                          stdout=sp.PIPE,stderr=error,creationflags=FLAGS,bufsize=262144)
                    video_thread=threading.Thread(target=self.receive_video,args=(failures,),daemon=True)
                    video_thread.start()
                cmd=f'cd {self.remote} && echo "APP_PID=$$" && exec sh run.sh {self.config["args"]}'
                self.proc=sp.Popen([shutil.which("adb"),"-s",self.serial,"shell",cmd],stdout=sp.PIPE,
                                   stderr=sp.STDOUT,creationflags=FLAGS)
                board=threading.Thread(target=self.board_log,daemon=True)
                board.start()
                sent=False
                start=time.monotonic()
                while self.proc.poll() is None:
                    if not failures and not self.stop.is_set():
                        self.check_timer()
                    if (failures or self.stop.is_set()) and not sent and self.pid:
                        if self.validated or (not self.cfg.iq and time.monotonic()-start>38):
                            self.terminate_owned()
                            sent=True
                    if not self.stream.live and time.monotonic()-start > self.cfg.frames/5+180:
                        raise TimeoutError("等待板端结束超时")
                    time.sleep(.08)
                board.join(5)
                receiver.join(8 if self.stream.samples or self.stream.rows else 1)
                if self.stream.ended:
                    self.rx.wait(4)
                if self.vrx and not self.stop.is_set() and self.stream.ended:
                    video_thread.join(10)
                    if video_thread.is_alive():
                        failures.append("H.265 解码未结束")
            finally:
                try:
                    if self.proc and self.proc.poll() is None:
                        self.terminate_owned()
                        self.proc.wait(40)
                finally:
                    if self.vrx:
                        if self.vrx.poll() is None:
                            self.vrx.terminate()
                            self.vrx.wait(4)
                        video_thread.join(4)
                        self.vrx.stdout.close()
                    if self.rx.poll() is None:
                        self.rx.terminate()
                        self.rx.wait(4)
                    receiver.join(3)
                    self.rx.stdout.close()
                    if self.proc and self.proc.poll() is not None:
                        self.proc.stdout.close()
        text="\n".join(self.lines)
        # A full board queue closes the socket before its final counter can arrive.
        summary=re.search(r"^SUMMARY frames=.*?\bdrops=(\d+)",text,re.M)
        if summary:
            self.stream.drops=max(self.stream.drops,int(summary[1]))
        markers=["TRI_STOPPED"]
        if self.validated:
            markers.append("RUN_RESTORED")
        if "IMU INT1" in text or (self.validated and self.cfg.imu):
            markers.append("IMU RESTORED")
        self.link_lost=bool(self.stream.rows and not self.stop.is_set() and not self.stream.ended)
        if any(m not in text for m in markers) or re.search(r"restore error|IMU WARNING|exit error",text,re.I):
            cause=next((s for s in self.lines if "ERROR" in s or "restore error" in s),"")
            raise RuntimeError("未确认板端恢复 · "+(cause or " ".join(list(self.lines)[-3:])))
        if self.stream.total and (self.stop.is_set() or self.stream.ended):
            self.check_tof(text)
        if self.stop.is_set():
            return
        if failures or self.proc.returncode or self.rx.returncode or not self.stream.ended:
            detail=(self.directory/"client.err").read_text(errors="replace").strip()
            cause=next((l for l in self.lines if "ERROR" in l or "busy" in l or "Unknown camera" in l),"")
            self.recoverable=(self.link_lost and not cause and not self.cfg.iq and
                              ("incomplete stream" in detail or
                               (not detail and failures and "未收到 END" in failures[0])))
            if self.link_lost and self.stream.drops and not cause:
                raise RuntimeError(f"板端发送队列溢出 {self.stream.drops} 次，数据流中断，本轮未完成")
            raise RuntimeError(cause or detail or (failures[0] if failures else "采集异常 · "+" ".join(list(self.lines)[-5:])))
        if self.stream.live:
            raise RuntimeError("持续预览意外结束")
        if ("RUN_RESTORED" not in text or (self.cfg.imu and "IMU RESTORED" not in text) or
            not re.search(rf"SUMMARY frames={self.cfg.frames} .* imu_errors=0 drops=0",text) or
            not re.search(r"PROFILE_STATS .* invalid=0 .*signal_sum="+(r"[1-9]" if self.cfg.signal else r"0\b"),text) or
            len(self.stream.rows)!=self.cfg.frames):
            raise RuntimeError("计数、SUMMARY 或资源恢复校验失败")
        if self.cfg.h265:
            n=self.cfg.frames
            with (self.directory/"h265_audit.log").open("wb") as f:
                check=sp.run([str(ROOT/"h265_check.exe"),"--audit"],cwd=self.directory,
                             stdout=f,stderr=sp.STDOUT,timeout=45,creationflags=FLAGS)
            self.log((self.directory/"h265_audit.log").read_text().strip())
            v=self.stream.video.stats()
            if (check.returncode or v["decoded"]!=n or v["missing"] or v["joined"]!=v["expected"] or
                f"H265_STATS submitted={n} rejected=0 encoded={n} sent={n} failed=0" not in text):
                raise RuntimeError("H.265 编码、解码或同源 PTS 完整性校验未通过")
        if self.cfg.iq and not ("IQ_FALLBACK " in text or
                ("IQ_VERIFIED " if self.cfg.iq==1 else "IQ_INSTALLED ") in text):
            raise RuntimeError("缺少 IQ 处理结果")

    def check_tof(self,text):
        cfg=self.cfg
        mode=self.config["mode"]
        command=f"{PRESETS[mode][2]:02x}"
        if f"TOF_PRESET mode={mode} command=0x{command}" not in text:
            raise RuntimeError("ToF 预设命令与 C++ 配置不一致")
        flags=f"resolution={cfg.resolution} signal={'on' if cfg.signal else 'off'} step={self.stream.step} profile={self.config['profile']}"
        if not re.search(rf"PROFILE spi hz={cfg.hz} preset={mode} .*sync={cfg.sync_mode} .*h265={int(cfg.h265)} {flags}\b",text):
            raise RuntimeError("板端启动配置与请求不符")
        expected={"verified":True, "result_format":9 if cfg.signal else 1,
                  "dual_mode":{"dual":1,"long-range-dual":2}.get(cfg.accuracy,0),
                  "period_ms":self.config["period_ms"]}
        if not self.readback or any(self.readback.get(k)!=v for k,v in expected.items()):
            raise RuntimeError("ToF 预设、双模式、光强或周期未通过板端读回核验")
        self.log(f"ToF 读回通过 · ID {mode} · {cfg.resolution} · {cfg.accuracy} · 光强{'开' if cfg.signal else '关'}")

    def recover_link(self):
        # A USB disconnect may close adb shell before run.sh reports its traps.
        # A new boot invalidates ALL old PIDs and directories. Never replay IQ.
        self.log("ADB 连接中断，等待原设备重新上线并核对资源，最长 45 秒…")
        requested=False
        deadline=time.monotonic()+45
        while time.monotonic()<deadline and not self.stop.wait(1):
            try:
                online=set(devices())
                if self.serial in online:
                    identity=self.shell("awk '/Serial/{print $NF}' /proc/cpuinfo; cat /proc/sys/kernel/random/boot_id")
            except (RuntimeError,sp.TimeoutExpired):
                continue
            if self.serial not in online:
                # Never transfer the old session's PID, cleanup or retry to a new board.
                replacement=online-self.initial_devices
                if replacement:
                    raise RuntimeError(f"原板 {self.serial} 已离线，发现新设备 {', '.join(sorted(replacement))}，"
                                       "已结束原板重连等待。请核对板号后重新部署。")
                continue
            serial,boot=identity.split()
            if serial!=self.serial:
                raise RuntimeError("重连板号不符")
            if boot!=self.boot_id:
                self.log("检测到重新上电，旧 PID 和目录失效，请重新核对硬件状态")
                self.remote=""
                return
            if self.pid and self.shell(f"test ! -d /proc/{self.pid} || echo alive"):
                if not requested and self.validated:
                    self.terminate_owned(reconnect=True)
                    requested=True
                continue
            if self.shell("test ! -e /run/tri_middleware.lock && test ! -e /run/rv1103_rgb_tof_v1_3.lock && "
                          "test ! -e /run/rv1103_imu_workstation.lock && ! pidof tri_imu tri_consumer tof_sync_driver >/dev/null "
                          "&& echo free || :")!="free":
                continue
            if self.had_camera and not self.shell("pidof rkipc || :"):
                continue
            self.log("同板已重连，进程和锁已释放。断线轮次不计入验收。")
            self.recoverable=not self.cfg.iq
            return
        raise RuntimeError("连接中断，未确认板端退出，保留本轮目录 "+self.remote)

    def release_forwards(self):
        if self.port or self.video_port:
            forwards={tuple(row.split()[:3]) for row in adb("forward","--list").splitlines()}
            for port,target in ((self.video_port,8840),(self.port,18862)):
                if port and (self.serial,"tcp:"+port,f"tcp:{target}") in forwards:
                    adb("-s",self.serial,"forward","--remove","tcp:"+port)

    def cleanup(self):
        try:
            try:
                if self.proc and "TRI_STOPPED" not in self.lines and self.link_lost:
                    self.recover_link()
                if self.deployment.path:
                    if not self.remote:
                        raise RuntimeError("开发板已重启，不删除其他启动周期的目录")
                    if self.proc and "TRI_STOPPED" not in self.lines and not self.link_lost:
                        raise RuntimeError("未确认 TRI_STOPPED，保留本轮目录 "+self.remote)
                    if not self.deployment.ticket:
                        raise RuntimeError("未能建立本机部署记录，未上传程序")
                    self.deployment.remove(self.deployment.ticket)
            finally:
                self.release_forwards()
        except Exception as exc:
            self.deployment.unconfirmed(str(exc))
            raise
        finally:
            self.deployment.close()

    def run(self):
        try:
            self.directory.mkdir(parents=True,exist_ok=False)
        except OSError as exc:
            self.error=str(exc)
            self.finished.set()
            return
        try:
            try:
                self.prepare()
                if not self.stop.is_set():
                    self.collect()
            except Exception as exc:
                self.error=str(exc)
            self.cleanup()
        except Exception as exc:
            self.recoverable=False
            self.error=(self.error+" · " if self.error else "")+"清理未确认 · "+str(exc)
        try:
            stats=self.stream.stats()
            steady=stats.get("steady",{})
            status="ERROR" if self.error else "CANCELLED" if self.stop.is_set() else "FUNCTION_ONLY"
            if self.stream.live and not self.error:
                if self.test_only and stats["frequency"]:
                    status=stats["frequency"]["status"]
                elif not self.stream.test or stats["frequency"]:
                    status="STOPPED"
                else:
                    self.log("频率测试提前结束，未满 120 秒，不作判定")
            if status=="FUNCTION_ONLY" and self.cfg.imu and steady.get("seconds",0)>1 and not stats["breaks"]:
                model=imu_windows(self.directory,self.stream.boot+30_000_000_000,self.stream.rows[-1][0].rgb)
                stats["sample_windows"]=model
                self.log(f"IMU 样本时间模型 · 稳态 {model['windows']} 个滑窗 · 最低 {model['min_hz']} Hz · 低于 1704 Hz {model['below_1704']}")
            if status=="FUNCTION_ONLY":
                good=(self.stream.frames if self.cfg.phase else self.stream.previews)
                if self.cfg.hz==30 and stats["all"]["rate_windows"]:
                    rates=stats["all"]
                    stats["rate_ok"]=(not rates["outside_3pct"] and
                                      all(abs(rates[key]-30)<=.9 for key in ("rgb_hz","tof_hz")))
                    self.log(f"30 Hz 预览 · {rates['rate_windows']} 个 150 周期窗口，偏离 ±3% {rates['outside_3pct']} 个 · 不判同步")
                    if not stats["rate_ok"]:
                        status="FAIL"
                if (not good or bool(stats["signal"])!=self.cfg.signal or not stats["valid"] or stats["breaks"] or stats["drops"] or
                    self.cfg.imu and (not stats["samples"] or stats["imu_hz"]<1704)):
                    status="FAIL"
                if self.cfg.phase and self.cfg.imu and self.cfg.frames>=4500:
                    with (self.directory/"audit.log").open("wb") as f:
                        audit=sp.run([str(ROOT/"audit.exe"),"."],cwd=self.directory,stdout=f,
                                     stderr=sp.STDOUT,timeout=45,creationflags=FLAGS)
                    passed=(not audit.returncode and status!="FAIL" and steady["n"]>=4500 and
                            steady["seconds"]>=300 and steady["delivered"]==steady["n"] and
                            not steady["gaps"] and not steady["over"] and not steady["missing"] and
                            stats.get("sample_windows",{}).get("min_hz",0)>=1704 and stats["host_hz"]>=1704 and stats["steady_imu_hz"]>=1704 and
                            all(14.55<=steady[key]<=15.45 for key in ("rgb_hz","tof_hz")) and
                            any(l.startswith("SUMMARY ") and " rejected=0 " in l for l in self.lines))
                    status="PASS" if passed else "FAIL"
            if self.stream.video:
                self.stream.video.clear()
            self.result=dict(status=status,serial=self.serial,settings=vars(self.cfg),uart2=self.uart2,
                             deployment_cleanup=self.deployment.report,
                             config=getattr(self,"config",{}),readback=self.readback,error=self.error,**stats)
            (self.directory/"result.json").write_text(json.dumps(self.result,ensure_ascii=False,indent=2),encoding="utf8")
            self.log(f"{status} · {self.error or self.directory}")
        except Exception as exc:
            self.error=str(exc)
        finally:
            self.finished.set()
