"""Join the two board transports by VI PTS only. Never pair by arrival time."""
from . import FRAME, PREVIEW
from contextlib import nullcontext

from h265 import WIRE, parse_header


class Video:
    def __init__(self, stream):
        self.stream = stream
        self.pending = {}
        self.decoded = {}
        self.points = []
        self.count = 0
        self.joined = 0
        self.first = self.last = self.bytes = self.gaps = 0
        self.prev_seq = None

    # Call these two methods while holding stream.lock.
    def offer(self, pts, value, *, rgb):
        own, other = (self.decoded, self.pending) if rgb else (self.pending, self.decoded)
        if pts in other:
            partner = other.pop(pts)
            video, item = (value, partner) if rgb else (partner, value)
            self.joined += 1
            if not self.stream.ended:
                kind, m, payload, host = item
                if not self.stream.latest or self.stream.latest[1].rgb < pts:
                    self.stream.latest = (*item, video)
                if kind == FRAME:
                    self.stream.matched.append((m,payload,video))
        else:
            if len(own) >= 10:
                own.pop(next(iter(own)))
            own[pts] = value

    def clear(self):
        self.pending.clear()
        self.decoded.clear()

    def accept(self, frame):
        pts, seq = frame["monotonic_ns"], frame["sequence"]
        if pts <= self.last or frame["image"].size != (2304,1296):
            raise ValueError("H.265 源时间戳倒退或分辨率异常")
        if self.prev_seq is not None and seq != (self.prev_seq+1)&0xffffffff:
            self.gaps += 1
        self.prev_seq = seq
        self.bytes += frame["encoded_bytes"]
        if not self.first:
            self.first = pts
            self.stream.log(f"H.265 首帧 · 2304 × 1296 · PTS {pts}")
        self.last = pts
        self.count+=1
        if not self.stream.live:
            self.points.append(pts)
        with self.stream.lock:
            self.offer(pts, frame, rgb=True)

    def receive(self, pipe):
        # C++ validated the header and Annex B. Preserve every PTS through FFmpeg,
        # even when TRI1 is still sending diagnostics. Never infer a missing PTS.
        import av
        from fractions import Fraction
        decoder = av.CodecContext.create("hevc", "r")
        decoder.thread_count = 2
        decoder.thread_type = "SLICE"
        scale = Fraction(1,1_000_000_000)
        packets = {}
        def deliver(images):
            for picture in images:
                if not picture.pts or picture.time_base != scale or picture.is_corrupt:
                    raise ValueError("H.265 源时间戳缺失或视频帧损坏")
                seq, size = packets.pop(picture.pts)
                self.accept(dict(monotonic_ns=picture.pts, sequence=seq, encoded_bytes=size,
                                 image=picture.to_image()))
        with (nullcontext() if self.stream.live else (self.stream.directory/"h265.csv").open("w",encoding="ascii")) as f:
            if f:
                print("sequence,rgb_ns,bytes", file=f)
            while header:=pipe.read(WIRE.size):
                size,seq,pts=parse_header(header)
                data=pipe.read(size)
                if len(data)!=size or len(packets)>=16:
                    raise ValueError("视频短包或解码器未及时输出")
                packets[pts]=(seq,size)
                if f:
                    print(seq,pts,size,sep=",",file=f)
                packet=av.Packet(data)
                packet.pts=packet.dts=pts
                packet.time_base=scale
                deliver(decoder.decode(packet))
            deliver(decoder.decode(None))
            if packets:
                raise ValueError("解码器存在未交付的 PTS")

    def stats(self):
        pts = set(self.points)
        expected = [m.rgb for m,k,_ in self.stream.rows if k in (FRAME,PREVIEW)]
        missing = [v for v in expected if v not in pts]
        steady = [v for v in self.points if v >= self.stream.boot+30_000_000_000]
        def hz(values):
            return (len(values)-1)*1e9/(values[-1]-values[0]) if len(values)>1 else 0
        return dict(width=2304,height=1296,decoded=len(pts),bytes=self.bytes,sequence_gaps=self.gaps,
                    hz=hz(self.points),steady_hz=hz(steady),joined=self.joined,expected=len(expected),
                    missing=len(missing),first_missing_ns=missing[:5],
                    steady_missing=sum(v>=self.stream.boot+30_000_000_000 for v in missing))
