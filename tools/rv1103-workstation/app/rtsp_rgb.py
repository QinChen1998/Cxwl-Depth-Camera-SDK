"""Independent RTSP viewer; no ToF control or camera configuration writes."""
from pathlib import Path
import sys
import threading
import time
from urllib.parse import urlsplit
sys.path.insert(0,str(Path(__file__).resolve().parent/'vendor'))

def frames(url, stopped):
    import av
    if urlsplit(url).scheme not in ('rtsp','rtsps'):
        raise ValueError('请输入 rtsp:// 或 rtsps:// 视频地址')
    with av.open(url,options={'rtsp_transport':'tcp','fflags':'nobuffer'},timeout=(5,5)) as stream:
        video=stream.streams.video[0]
        video.thread_type='SLICE'
        for sequence,im in enumerate(stream.decode(video)):
            if stopped.is_set(): break
            yield dict(image=im.to_image(),width=im.width,height=im.height,sequence=sequence,
                       arrival=time.monotonic(),monotonic_ns=time.monotonic_ns(),
                       transport='RTSP / TCP',pixel_format='RGB24',raw_sensor_data=False,
                       independent_rtsp=True,timestamp_basis='host decode arrival; NOT board capture clock')

class RtspWorker:
    def __init__(self,latest,output):
        self.latest,self.output=latest,output
        self.generation=None
        self.event=None

    def stop(self):
        if self.event: self.event.set()
        self.generation=None

    def start(self,url):
        self.stop()
        event=threading.Event(); self.event=event
        generation=object(); self.generation=generation
        def run():
            try:
                for f in frames(url,event):
                    if event.is_set(): break
                    f['rtsp_generation']=generation
                    try: self.latest.get_nowait()
                    except __import__('queue').Empty: pass
                    self.latest.put_nowait(f)
            except Exception:
                if not event.is_set():
                    self.output.put(('rtsp_error',generation))
        threading.Thread(target=run,daemon=True).start()
