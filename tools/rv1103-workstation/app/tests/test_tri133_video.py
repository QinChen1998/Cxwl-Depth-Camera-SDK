"""Exercise both official readers, independent transport order and safe reconnect."""
import socket
import subprocess as sp
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import tri133 as tri
from h265 import WIRE
from test_tri133 import batch, image, packet
import test_tri133
from tri133.panel import decode


@unittest.skipUnless(sys.platform=="win32","Windows Winsock")
class VideoTests(unittest.TestCase):
    def test_config(self):
        for hz in (15,30):
            for high in (True,False):
                for sync in ("phase","int","off"):
                    for hevc in (True,False):
                        c=tri.Settings(hz=hz,sync=sync,h265=hevc,high=high)
                        if hz==30 and (hevc or sync=="phase"):
                            with self.assertRaises(ValueError):
                                c.configure()
                            continue
                        config=c.configure()
                        self.assertEqual(config["profile"],(hz==30)+2*high+8*("phase","int","off").index(sync))
                        self.assertEqual("--h265" in config["args"],hevc)
                        self.assertIn("--sync-mode "+sync,config["args"])
                        self.assertEqual(config["mode"],(11 if hz==15 else 5)+high)

    def test_preview_gate_15(self):
        cfg=tri.Settings(sync="off")
        for kind in (tri.FRAME,tri.PREVIEW):
            code,_,_=test_tri133.BridgeTests.send(self,packet(kind,image(),0,16)+packet(tri.END,b"",1,16),cfg)
            self.assertEqual(code==0,kind==tri.PREVIEW)

    def test_hevc_reader(self):
        def wire(pts):
            return WIRE.pack(0x35363248,1,24,7,5,pts)+bytes([0,0,1,38,1,2,3])
        for data,good in ((wire(7)+wire(8),True),(wire(8)+wire(8),False),(wire(0),False),
                          (wire(7)[:-1],False),(wire(7)[:24]+b"1234567",False)):
            with socket.socket() as s:
                s.bind(("127.0.0.1",0))
                s.listen()
                s.settimeout(4)
                with sp.Popen([str(tri.ROOT/"bridge.exe"),"--video",str(s.getsockname()[1])],
                              stdout=sp.PIPE,stderr=sp.PIPE,creationflags=tri.FLAGS) as p:
                    try:
                        with s.accept()[0] as peer:
                            peer.sendall(data[:2])
                            peer.sendall(data[2:])
                        out,err=p.communicate(timeout=6)
                        self.assertEqual(p.returncode==0,good,err)
                        if good:self.assertEqual(out,data)
                    finally:
                        if p.poll() is None:p.kill()

    def test_pts_only(self):
        cfg=tri.Settings(h265=True)
        for early in (True,False):
            s=tri.Stream(cfg,Path("."),lambda l:None)
            s.batch(batch(),1)
            meta=tri.Meta(*tri.META.unpack_from(image()))
            picture=SimpleNamespace(size=(2304,1296))
            def frame(delta):
                return dict(image=picture,monotonic_ns=meta.rgb+delta,sequence=meta.rgb_id+delta,encoded_bytes=99)
            s.video.accept(frame(-1))
            if early:s.video.accept(frame(0))
            s.image(tri.FRAME,image(),2)
            if not early:
                self.assertFalse(s.matched)
                self.assertIsNone(s.latest)
                s.video.accept(frame(0))
            self.assertEqual(s.video.joined,1)
            self.assertEqual(len(s.matched),1)
            job=SimpleNamespace(cfg=cfg,config=cfg.configure(),serial="unit")
            _,rgb=decode(job,tri.FRAME,meta,image(),s.latest[4])
            self.assertIs(rgb["image"],picture)
            with self.assertRaises(ValueError):
                decode(job,tri.FRAME,meta,image(),frame(-1))
            s.image(tri.DIAG,image(32)[:120],3)
            self.assertFalse(s.matched)
            self.assertIsNone(s.latest[2])
            with self.assertRaises(ValueError):
                s.video.accept(frame(0))

    def test_delayed_frame_is_not_delivered_after_diag(self):
        s=tri.Stream(tri.Settings(h265=True),Path("."),lambda l:None)
        s.batch(batch(),1)
        s.image(tri.FRAME,image(),2)
        s.image(tri.DIAG,image(32)[:120],3)
        s.video.accept(dict(image=SimpleNamespace(size=(2304,1296)),monotonic_ns=10000000,
                            sequence=8,encoded_bytes=99))
        self.assertFalse(s.matched)
        self.assertEqual(s.latest[0],tri.DIAG)
        self.assertEqual(s.video.joined,0)

    def test_preview_rates_are_distinct_from_sync(self):
        meta=tri.Meta(*tri.META.unpack_from(image()))
        values=[(meta._replace(rgb=1+i*33_333_333,publish=1+i*33_333_333,
                               seq=i,rgb_id=i,frame=i),tri.PREVIEW,False) for i in range(151)]
        info=tri.info(values,synced=False,hz=30)
        self.assertEqual(info["rate_windows"],1)
        self.assertIsNone(info["peak_ms"])
        self.assertAlmostEqual(info["rgb_hz"],30,places=5)
        self.assertEqual(info["delivered"],0)
        m=values[-1][0]
        values[-1]=(m._replace(rgb_id=152,rgb=m.rgb+200_000_000),tri.PREVIEW,True)
        info=tri.info(values,synced=False,hz=30)
        self.assertEqual((info["rgb_lost"],info["tof_lost"],info["outside_3pct"]),(2,0,1))

    def test_scope_and_iq_recovery(self):
        for iq in (0,1,2):
            s=tri.Session("usb",tri.Settings(iq=iq),"unused")
            s.boot_id="boot"
            s.had_camera=True
            s.port="10001"
            s.video_port="10002"
            with patch.object(tri,"adb",return_value="usb tcp:10001 tcp:18862\nother tcp:10002 tcp:8840") as adb:
                s.release_forwards()
                self.assertEqual(adb.call_count,2)
                adb.assert_called_with("-s","usb","forward","--remove","tcp:10001")
            with patch.object(s.stop,"wait",return_value=False),patch.object(tri,"devices",return_value=["usb"]), \
                 patch.object(s,"shell",side_effect=["usb boot","free","432"]),patch.object(s,"log"):
                s.recover_link()
                self.assertEqual(s.recoverable,iq==0)
            s.recoverable=False
            with patch.object(s.stop,"wait",return_value=False),patch.object(tri,"devices",return_value=["usb"]), \
                 patch.object(s,"shell",return_value="usb reboot"),patch.object(s,"log"):
                s.recover_link()
                self.assertFalse(s.recoverable)
                self.assertFalse(s.remote)
