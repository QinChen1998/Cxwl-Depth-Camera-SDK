"""Exercise the actual V1.3.3 Winsock bridge with extended wire profiles."""
from pathlib import Path
from types import SimpleNamespace
import io
import sys
import unittest

import tri133 as tri
import test_tri133 as fixtures
from tri133.panel import decode
from protocol import usable


def raw_image(cfg):
    raw=bytearray(fixtures.image())
    if not cfg.signal:
        raw[129144:132216]=bytes(3072)
    return bytes(raw)


class Modes(unittest.TestCase):
    @unittest.skipUnless(sys.platform=="win32","VS2022 x64 bridge")
    def test_wire_matrix(self):
        for hz in (15,30):
            for preset,(size,accuracy,_) in enumerate(tri.PRESETS):
                for signal in (True,False):
                    with self.subTest(hz=hz,preset=preset,signal=signal):
                        cfg=tri.Settings(hz=hz,preset=preset,signal=signal,h265=hz==15)
                        c=cfg.configure()
                        self.assertEqual(c["mode"],preset)
                        self.assertEqual(c["step"],2 if size in ("32x32","48x32") else 1)
                        self.assertEqual(c["signal"],signal)
                        self.assertEqual((c["cols"],c["rows"]),tuple(map(int,size.split("x"))))
                        self.assertEqual(cfg.phase,hz==15 and accuracy in ("standard","high"))
                        for arg in (f"--tof-resolution {size}",f"--tof-accuracy {accuracy}",
                                    "--tof-signal "+("on" if signal else "off")):
                            self.assertIn(arg,c["args"])
                        self.assertEqual("--h265" in c["args"],hz==15)
                        self.assertNotIn("--frames",c["args"])
                        kind=tri.FRAME if cfg.phase else tri.PREVIEW
                        profile=c["profile"]
                        self.assertEqual(bool(profile & 1024),not signal)
                        self.assertEqual(bool(profile & 2),accuracy=="high")
                        legacy=preset in ((11,12) if hz==15 else (5,6))
                        self.assertEqual((profile>>6)&15,0 if legacy else preset+1)
                        wire=(fixtures.packet(tri.IMU,fixtures.batch(),1,profile)+
                              fixtures.packet(kind,raw_image(cfg),2,profile)+
                              fixtures.packet(tri.END,b"",3,profile))
                        rc,out,err=fixtures.BridgeTests.send(self,wire,cfg)
                        self.assertEqual(rc,0,err)
                        stream=tri.Stream(cfg,Path("."),lambda _:None)
                        stream.read(io.BytesIO(out))
                        self.assertEqual(stream.frames,int(cfg.phase))
                        self.assertEqual(stream.previews,int(not cfg.phase))
                        self.assertEqual(stream.samples,24)
                        self.assertEqual(bool(stream.signal),signal)
                        self.assertTrue(stream.ended)

    @unittest.skipUnless(sys.platform=="win32","VS2022 x64 bridge")
    def test_illegal_presets_and_signal_profile_mismatch(self):
        for c in (tri.Settings(preset=-1),tri.Settings(preset=14),
                  tri.Settings(preset=3,sync="phase"),tri.Settings(preset=1,sync="phase"),
                  tri.Settings(preset=10,hz=30,h265=True)):
            with self.assertRaises(ValueError):
                c.configure()
        cfg=tri.Settings(preset=9,signal=False,imu=False)
        profile=cfg.configure()["profile"]
        for bad in (profile^1024,profile^2,profile|2048):
            wire=fixtures.packet(tri.END,b"",1,bad)
            self.assertNotEqual(fixtures.BridgeTests.send(self,wire,cfg)[0],0)

    def test_pixel_arrays_and_frame_step(self):
        for i,(size,_,_) in enumerate(tri.PRESETS):
            cols,rows=map(int,size.split("x"))
            step=2 if cols>=32 else 1
            for hz in (15,30):
                for signal in (True,False):
                    cfg=tri.Settings(preset=i,hz=hz,signal=signal,sync="int")
                    job=SimpleNamespace(config=dict(cols=cols,rows=rows,period_ms=1000//hz,signal=signal),
                                        cfg=cfg,serial="unit")
                    data=raw_image(cfg)
                    m=tri.Meta(*tri.META.unpack_from(data))
                    frame,_=decode(job,tri.PREVIEW,m,data)
                    self.assertTrue(usable(frame,6)[0])
                    self.assertEqual(frame["distance_mm"][0],149.75)
                    self.assertEqual(frame["snr"][0],32)
                    self.assertEqual(len(frame["valid"]),cols*rows)
                    self.assertEqual(frame["signal_present"],signal)
                    if signal:
                        self.assertEqual(len(frame["signal"]),cols*rows)
                    else:
                        self.assertIsNone(frame["signal"])
                    stream=tri.Stream(cfg,Path("."),lambda _:None)
                    for n in (0,1,2):
                        msg=m._replace(frame=m.frame+n*step,rgb=m.rgb+n*1000,seq=m.seq+n,rgb_id=m.rgb_id+n)
                        stream.image(tri.PREVIEW,tri.META.pack(*msg)+data[120:],n)
                    self.assertEqual(stream.gaps,0)
                    self.assertEqual(tri.info(list(stream.rows),True,False,hz,step)["tof_lost"],0)

    def test_reject_signal_when_disabled(self):
        cfg=tri.Settings(preset=13,signal=False)
        stream=tri.Stream(cfg,Path("."),lambda _:None)
        with self.assertRaisesRegex(ValueError,"光子"):
            stream.image(tri.PREVIEW,fixtures.image(),1)

    def test_board_readback(self):
        for i,(size,accuracy,cmd) in enumerate(tri.PRESETS):
            cfg=tri.Settings(preset=i,signal=False)
            job=tri.Session("unit",cfg,"unused",lambda _:None)
            job.log=lambda _:None
            job.config=dict(mode=i,period_ms=66,profile=123)
            job.readback=dict(verified=True,result_format=1,period_ms=66,dual_mode=2 if i==4 else int(i in (3,7,10,13)))
            text=(f"TOF_PRESET mode={i} command=0x{cmd:02x}\nPROFILE spi hz=15 preset={i} imu_i2c=1 "
                  f"sync={cfg.sync_mode} iq=saved accuracy={accuracy} period_ms=66 h265=0 "
                  f"resolution={size} signal=off step={job.stream.step} profile=123")
            job.check_tof(text)
            job.readback["result_format"]=9
            with self.assertRaises(RuntimeError):
                job.check_tof(text)
