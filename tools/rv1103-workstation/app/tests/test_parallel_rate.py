import threading
import unittest
from unittest.mock import Mock, patch

from tools.iic_h265_preview import parallel_rate as pr, ssh_setup, transport


class ParallelRates(unittest.TestCase):
    def measure(self, modules, rates, skip=None):
        meter = pr.Meter(modules, 10)
        for name in modules:
            meter.add(name, 0, 1, 1.0)
        self.assertEqual(meter.start, 4)
        for name, rate in rates.items():
            step = 24 if name == "imu" else 1
            for n in range(0, 10 * rate + step, step):
                if skip == (name, n):
                    continue
                meter.add(name, n, 1000000000 + round(1e9 * n / rate), 4 + n / rate)
        return meter.results(10)

    def test_independent_streams_and_exclusive_end(self):
        rows = self.measure(transport.MODULES, dict(rgb=15, tof=15, imu=1680))
        self.assertTrue(all(v["passed"] for v in rows.values()))
        self.assertEqual([v["count"] for v in rows.values()], [150, 150, 16800])
        self.assertEqual(rows["imu"]["windows"], [1680, 1680])

    def test_low_rgb_does_not_change_tof(self):
        rows = self.measure(transport.VISION, dict(rgb=14, tof=15))
        self.assertTrue(rows["tof"]["passed"])
        self.assertFalse(rows["rgb"]["passed"])
        self.assertNotIn("imu", rows)

    def test_venc_30_to_15_stride_does_not_double_count(self):
        meter = pr.Meter(transport.VISION, 5)
        meter.add("tof", 1, 1, 0)
        for i in range(120):
            meter.add("rgb", 2 * i, round(i * 1e9 / 15), i / 15)
        row = meter.results(5)["rgb"]
        self.assertEqual((row["stride"], row["count"], row["gaps"]), (2, 75, 0))
        self.assertTrue(row["passed"])

    def test_duplicate_is_not_an_extra_frame(self):
        meter = pr.Meter(transport.VISION, 5)
        meter.add("tof", 0, 0, 0)
        meter.add("rgb", 0, 0, 0)
        for i in range(2):
            meter.add("rgb", 10, 1000000000, 3.5)
        row = meter.results(5)["rgb"]
        self.assertEqual((row["count"], row["gaps"]), (1, 1))
        self.assertFalse(row["passed"])

    def test_imu_floor_and_sequence_gap(self):
        rows = self.measure(transport.MODULES, dict(rgb=15, tof=15, imu=1584), ("tof", 45))
        self.assertFalse(rows["imu"]["passed"])
        self.assertFalse(rows["tof"]["passed"])
        self.assertEqual(rows["tof"]["gaps"], 1)
        self.assertTrue(rows["rgb"]["passed"])

    def test_empty_selection_never_logs_in(self):
        with patch.object(ssh_setup, "login") as login:
            with self.assertRaises(ValueError):
                ssh_setup.perform("parallel_rate", "test", {}, None, None, threading.Event(),
                                  modules=set())
            login.assert_not_called()

    def test_missing_single_camera_stops_without_starting_another_module(self):
        from tools.iic_h265_preview.vision_health import RgbUnavailable
        with patch.object(ssh_setup, "login") as login, \
                patch("tools.iic_h265_preview.camera.inspect_camera", side_effect=RgbUnavailable("camera")), \
                patch.object(pr, "run") as run:
            login.return_value.health = None
            with self.assertRaisesRegex(RuntimeError, "camera"):
                ssh_setup.perform("parallel_rate", "test", {}, None, lambda *args: None,
                                  threading.Event(), modules={"rgb"})
            run.assert_not_called()
            login.return_value.close.assert_called_once()

    def test_each_selection_starts_only_requested_sensors(self):
        names = tuple(pr.NAMES)
        for mask in range(1, 8):
            selection = frozenset(k for i, k in enumerate(names) if mask & (1 << i))
            session = Mock(imu=None, health=None)
            with self.subTest(selection=selection), patch.object(ssh_setup, "login", return_value=session), \
                    patch("tools.iic_h265_preview.camera.inspect_camera") as camera, \
                    patch("tools.iic_h265_preview.vision_health.check_camera_memory") as memory, \
                    patch("tools.iic_h265_preview.bus_port.prepare_port") as spi, \
                    patch("tools.iic_h265_preview.imu.ImuStream.begin") as imu, \
                    patch.object(transport, "WorkstationPreview") as preview:
                data = ssh_setup.perform("parallel_rate", "test", pr.CONFIG, Mock(), Mock(),
                                         threading.Event(), modules=selection)
                self.assertIs(data, preview.return_value)
                preview.assert_called_once_with(session, pr.CONFIG, selection)
                self.assertEqual(spi.called, "tof" in selection)
                self.assertEqual(camera.called, "rgb" in selection)
                self.assertEqual(memory.called, "rgb" in selection)
                self.assertEqual(imu.called, "imu" in selection)
                session.close.assert_not_called()

    def test_cancel_detaches_observer_and_preserves_live_preview(self):
        preview = Mock(modules=transport.VISION, failures={})
        closing = threading.Event()
        closing.set()
        with self.assertRaises(ssh_setup.Cancelled):
            pr.run(preview, transport.VISION, Mock(), closing)
        self.assertIsNone(preview.observer)
        preview.request_stop.assert_not_called()
        preview.session.close.assert_not_called()

    def test_unavailable_rgb_not_in_measured_channels(self):
        preview = Mock(modules={"tof"}, failures={"rgb": "未启动"}, status=None)
        preview.stop.is_set.return_value = False
        closing = Mock()
        log = Mock()
        def receive(_):
            i = closing.wait.call_count
            preview.observer("tof", dict(sequence=i, monotonic_ns=i*1000000))
            return False
        closing.wait.side_effect = receive
        with patch.object(pr.time, "perf_counter", side_effect=[0,0,0,4,4,8.1,8.1]):
            rows = pr.run(preview, transport.VISION, log, closing, seconds=5)
        self.assertEqual(set(rows), {"tof"})
        log.assert_called_once_with("parallel_missing", ("rgb", "未启动"))
        self.assertFalse(rows["tof"]["passed"])
