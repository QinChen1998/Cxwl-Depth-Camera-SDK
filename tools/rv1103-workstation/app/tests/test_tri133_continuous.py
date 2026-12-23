"""No waiting for the real clock. Both GUI modes use the same timed interval."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import tri133 as tri
from test_tri133 import image

SECOND=1_000_000_000


class LiveTest(unittest.TestCase):
    def test_disconnect_overflow_uses_board_summary(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=tri.Settings(hz=30,imu=False)
            job=tri.Session("unit",cfg,Path(d),lambda _:None)
            job.config={"args":"--continuous"}
            job.port=12345
            receiver,board=Mock(),Mock()
            receiver.stdout=io.BytesIO(tri.HEADER.pack(0x31495254,tri.PREVIEW,132408,1)+image())
            board.stdout=io.BytesIO(b"SUMMARY frames=23 delivered=0 drops=1\nTRI_STOPPED\n")
            with patch("tri133.sp.Popen",side_effect=[receiver,board]):
                with self.assertRaisesRegex(RuntimeError,"发送队列溢出 1 次"):
                    job.collect()
            self.assertEqual(job.stream.stats()["drops"],1)
            self.assertTrue(job.recoverable)

    def test_switch_after_live_stop(self):
        from tri133.panel import TriPanel
        for switching in (True,False):
            panel=Mock()
            job=panel.job
            job.cfg=tri.Settings()
            job.result={"status":"STOPPED"}
            job.error=""
            job.recoverable=False
            panel.closing=False
            panel.pending=tri.Settings(high=True) if switching else None
            panel.app.layout.windows={"tof":Mock()}
            panel.selected_settings.return_value=panel.pending or job.cfg
            TriPanel.finish(panel)
            cfg=panel.selected_settings.return_value
            panel.app.layout.windows["tof"].annotate.assert_called_once_with(f"{cfg.resolution} · ID {cfg.mode_id}")
            if switching:
                panel.launch.assert_called_once_with(tri.Settings(high=True))
            else:
                panel.launch.assert_not_called()

    def test_manual_stop_during_test(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/"cancelled"
            job=tri.Session("unit",tri.Settings(),target,lambda _:None)
            job.start_test(standalone=True)
            with patch.object(job,"prepare",side_effect=job.stop.set), patch.object(job,"cleanup"):
                job.run()
            self.assertEqual(job.result["status"],"CANCELLED")
            self.assertFalse(list(target.glob("frequency_*.json")))

    @unittest.skipUnless(sys.platform=="win32","Windows C++ bridge")
    def test_live_args(self):
        for hz in (15,30):
            args=tri.Settings(hz=hz).configure()["args"]
            self.assertTrue(args.startswith("--continuous "))
            self.assertNotIn("--frames",args)
        self.assertIn("--frames 5120",tri.Settings(frames=5120).configure()["args"])

    def test_no_memory_growth_or_limit(self):
        s=tri.Stream(tri.Settings(hz=30,imu=False),Path("."),lambda _:None)
        data=image()
        for i in range(6000):
            s.image(tri.PREVIEW,data,i*SECOND//30)
        self.assertEqual(s.total,6000)
        self.assertEqual(len(s.rows),76)
        self.assertIsNone(s.test)
        self.assertFalse(s.ended)

    def test_duration_and_repeat(self):
        for standalone in (True,False):
            with tempfile.TemporaryDirectory() as d:
                job=tri.Session("unit",tri.Settings(hz=30,imu=False),Path(d),lambda _:None)
                job.start_test(standalone=standalone)
                timer=job.stream.test
                job.start_test()
                self.assertIs(timer,job.stream.test)
                m=tri.Meta(*tri.META.unpack_from(image()))
                timer.observe(job.stream,1,(m,tri.DIAG,False))
                self.assertIsNone(timer.started)
                start=SECOND*50
                # Actual cadence 29.8 Hz. Deliberately never reaches 3600.
                for i in range(3576):
                    t=start+i*SECOND*10//298
                    timer.observe(job.stream,t,(m._replace(rgb=t,publish=t,rgb_id=i,frame=i,seq=i),tri.PREVIEW,False))
                deadline=start+120*SECOND
                timer.observe(job.stream,deadline,(m,tri.PREVIEW,True))
                with patch("tri133.time.perf_counter_ns",return_value=deadline-1):
                    job.check_timer()
                self.assertFalse(job.stop.is_set())
                self.assertIsNone(timer.result)
                with patch("tri133.time.perf_counter_ns",return_value=deadline):
                    job.check_timer()
                self.assertEqual(timer.result["status"],"RATE_PASS")
                self.assertEqual(timer.result["details"]["n"],3576)
                self.assertEqual(timer.result["seconds"],120)
                self.assertTrue((Path(d)/'frequency_001.json').is_file())
                self.assertEqual(job.stop.is_set(),standalone)
                if not standalone:
                    job.start_test()
                    self.assertIsNone(job.stream.test.started)
                    self.assertIsNone(job.stream.test.result)

    def test_short_burst_does_not_pass(self):
        s=tri.Stream(tri.Settings(hz=30,imu=False),Path("."),lambda _:None)
        timer=tri.Frequency()
        m=tri.Meta(*tri.META.unpack_from(image()))
        for i in range(90):
            t=SECOND+i*SECOND//30
            timer.observe(s,t,(m._replace(rgb=t,publish=t),tri.PREVIEW,False))
        self.assertTrue(timer.complete(s,121*SECOND))
        self.assertEqual(timer.result["status"],"RATE_FAIL")
        self.assertIn("有效时长不足",timer.result["issues"]["RGB"])

    def test_independent_verdict_and_window_reasons(self):
        stream=tri.Stream(tri.Settings(),Path("."),lambda _:None)
        m=tri.Meta(*tri.META.unpack_from(image()))
        timer=tri.Frequency()
        timer.started=SECOND
        timer.batches=8560
        timer.first=SECOND
        timer.last=121*SECOND
        for i in range(1800):
            stamp=SECOND+i*SECOND//15
            # Only ToF has two bad segments. Both complete-window means pass.
            timer.rows.append((m._replace(rgb=stamp,center=stamp+(200_000_000 if i==75 else 0)),
                               tri.FRAME,False))
        self.assertTrue(timer.complete(stream,121*SECOND))
        r=timer.result
        self.assertEqual(r["status"],"RATE_FAIL")
        self.assertEqual(r["issues"],{"ToF":["2 个分段超出范围"],"RGB":[],"IMU":[]})
        self.assertEqual(r["target_hz"],15)

    def test_overflow_is_reported_separately(self):
        stream=tri.Stream(tri.Settings(imu=False),Path("."),lambda _:None)
        timer=tri.Frequency()
        m=tri.Meta(*tri.META.unpack_from(image()))
        for i in range(1800):
            stamp=SECOND+i*SECOND//15
            timer.observe(stream,stamp,(m._replace(rgb=stamp,center=stamp),tri.FRAME,False))
        stream.drops=1
        self.assertTrue(timer.complete(stream,121*SECOND))
        self.assertEqual(timer.result["status"],"RATE_FAIL")
        self.assertEqual(timer.result["issues"],{"ToF":[],"RGB":[],"传输":["发送溢出 1 次"]})
