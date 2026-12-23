"""No device required. Drive the actual Windows bridge from a local TRI1 peer."""
import io
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import tri133 as tri
from tri133.panel import decode


def packet(kind, data, index, profile=0):
    return tri.HEADER.pack(0x31495254,kind | profile<<8,len(data),index)+data


def batch(seq=1, epoch=0, flags=0):
    return (tri.BATCH.pack(seq,101,102,100,5,epoch,144,flags)+
            b"".join(tri.RAW.pack(i,-i,4,0,1,16000,i*24) for i in range(24)))


def image(reason=0, streak=15, bound=20000):
    m=tri.META.pack(10000000,10015000,60000000,10001000,2,9000000,10000000,15000,bound,
                    8,9,10,0,0,reason,streak,0,1,-1,4,0,1,16000,24)
    data=bytearray(132408)
    data[:120]=m
    data[120:83064]=bytes([102])*82944
    data[83064:124536]=bytes([75,195])*20736
    struct.pack_into("<H",data,124536,599)
    data[127608]=32
    struct.pack_into("<H",data,129144,700)
    data[132216]=1
    return bytes(data)


@unittest.skipUnless(sys.platform=="win32","Windows Winsock")
class BridgeTests(unittest.TestCase):
    def send(self,data,cfg=tri.Settings()):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            sock.listen()
            sock.settimeout(4)
            with subprocess.Popen(cfg.bridge(sock.getsockname()[1]),stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,creationflags=tri.FLAGS) as p:
                try:
                    with sock.accept()[0] as peer:
                        peer.sendall(data[:3])
                        peer.sendall(data[3:])
                    out,err=p.communicate(timeout=6)
                    return p.returncode,out,err
                finally:
                    if p.poll() is None:
                        p.kill()

    def test_cpp_profiles(self):
        for hz,high,mode in ((15,False,11),(15,True,12),(30,False,5),(30,True,6)):
            for imu in (False,True):
                cfg=tri.Settings(hz,high,imu,1,727,False)
                r=cfg.configure()
                self.assertEqual(r["mode"],mode)
                self.assertEqual(r["profile"],9*(hz==30)+2*high+4*(not imu))
                self.assertIn("--sync-mode "+("phase" if hz==15 else "int"),r["args"])
                self.assertIn("--rgb-startup verify --frames 727",r["args"])
                self.assertNotIn("--take-camera",r["args"])
        self.assertIn("--rgb-startup recalibrate",tri.Settings(iq=2).configure()["args"])
        for bad in (tri.Settings(hz=16),tri.Settings(frames=0),tri.Settings(frames=400001)):
            with self.assertRaises(ValueError):
                bad.configure()

    def test_full_rate_and_diag(self):
        wire=packet(1,batch(),41)+packet(2,image(),42)+packet(3,image(32)[:120],43)+packet(4,b"",44)
        rc,out,err=self.send(wire)
        self.assertEqual(rc,0,err)
        with tempfile.TemporaryDirectory() as d:
            stream=tri.Stream(tri.Settings(frames=2),Path(d),print)
            stream.read(io.BytesIO(out))
            self.assertEqual((stream.frames,stream.samples,len(stream.rows)),(1,24,2))
            self.assertEqual((Path(d)/"imu.bin").read_bytes(),batch())
            self.assertEqual(len((Path(d)/"triplets.csv").read_text().splitlines()),3)
            self.assertIsNone(stream.latest)
            self.assertTrue(stream.ended)

    def test_reject_profile_packet_gap_invalid_frame_and_disconnect(self):
        for wire in (packet(4,b"",1,2),packet(1,batch(),0)+packet(4,b"",3),
                     packet(1,batch(),4)+packet(4,b"",5,1),packet(2,image(1),5),
                     packet(2,image(streak=14),8),packet(2,image(bound=5000000),8),
                     packet(5,image(),1),packet(2,image(),7)[:130]):
            rc,out,err=self.send(wire)
            self.assertNotEqual(rc,0,err)
        self.assertEqual(self.send(packet(5,image(),1,9)+packet(4,b"",2,9),tri.Settings(hz=30))[0],0)


class StreamTests(unittest.TestCase):
    def test_frame_is_separate_from_preview_diagnostics_and_batch_gap(self):
        with tempfile.TemporaryDirectory() as d:
            stream=tri.Stream(tri.Settings(),Path(d),lambda msg:None)
            stream.batch(batch(),1)
            self.assertEqual(len(stream.batches[0][-1]),24)
            stream.image(tri.FRAME,image(),2)
            self.assertEqual(len(stream.matched),1)
            stream.image(tri.DIAG,image(32)[:120],3)
            self.assertIsNone(stream.latest[2])
            self.assertFalse(stream.matched)
            stream.image(tri.PREVIEW,image(),4)
            self.assertFalse(stream.matched)
            stream.batch(batch(49,1,1),5)
            self.assertEqual(stream.breaks,1)
            self.assertEqual(len(stream.batches),1)
            self.assertIsNone(stream.latest)

    def test_pixels(self):
        data=image()
        m=tri.Meta(*tri.META.unpack_from(data))
        for hz,kind,rows,cols in ((15,2,32,48),(30,5,16,16)):
            job=SimpleNamespace(config=dict(cols=cols,rows=rows,period_ms=1000//hz),
                                cfg=tri.Settings(hz=hz),serial="board")
            tof,rgb=decode(job,kind,m,data)
            self.assertEqual(len(tof["valid"]),cols*rows)
            self.assertEqual(sum(tof["valid"]),1)
            self.assertEqual(tof["distance_mm"][0],149.75)
            self.assertEqual(tof["signal"][0],700)
            self.assertEqual(tof["snr"][0],32)
            self.assertEqual(rgb["image"].size,(384,216))
            self.assertGreater(rgb["image"].getpixel((0,0))[0],rgb["image"].getpixel((0,0))[2])
            with self.assertRaises(ValueError):
                decode(job,tri.DIAG,m,data)

    def test_cancel_checks_pid_path_and_command(self):
        s=tri.Session("board",tri.Settings(),"unused")
        s.pid="174"
        s.remote="/tmp/tri_app.abcdef"
        s.config=dict(args="--frames 500")
        s.proc=SimpleNamespace(poll=lambda:None)
        with patch.object(s,"shell") as send:
            s.terminate_owned()
            cmd=send.call_args.args[0]
            for part in ("/proc/174/cwd","/proc/174/cmdline",s.remote,"sh run.sh --frames 500","kill -TERM 174"):
                self.assertIn(part,cmd)
        with self.assertRaises(ValueError):
            tri.Session("board; echo",tri.Settings(),"unused")
