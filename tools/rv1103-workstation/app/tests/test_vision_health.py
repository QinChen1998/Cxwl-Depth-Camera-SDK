"""V1.1 sensor preflight, error attribution and bounded recovery without hardware."""
from contextlib import nullcontext
import io
import threading
import unittest
from unittest.mock import Mock, patch

from tools.iic_h265_preview import camera, ssh_setup, transport
from tools.iic_h265_preview import vision_health as health


CMA_ERROR = "[  48.620] cma: cma_alloc: rk-dma-heap-cma: alloc failed, req-size: 1311 pages, ret: -12"
RGB_ERROR = "RK_MPI RGB/H265 open"
SPI_ERROR = "Successfully initialized SPI /dev/spidev0.0, fd_spi = 4\npwup ENABLE=0x0\n#Err,CPU not ready"
PAIR_DIR = "/tmp/rv1103_rgb_tof_v1_3/run.Aaa012"
CFG = dict(transport.PREVIEW_CONFIG, bus="spi")


def channel(*lines, status=1):
    ch = Mock(closed=False)
    ch.makefile.return_value = io.BytesIO(("\n".join(lines) + "\n").encode())
    ch.recv_exit_status.return_value = status
    return ch


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.board = Mock(host="172.32.0.93")
        self.board.camera.requested = self.board.camera.paused = True
        self.report = Mock()

    def check(self, lines, auto=True, status=0):
        self.board.run.return_value = status, lines
        return health.check_camera_memory(self.board, auto, self.report)

    def test_idle_uses_correct_bit_order_across_words(self):
        self.assertEqual(health.memory_stats(["Total: 256 KiB", "Used: 8 KiB", "00000001 80000000"]), (248, 248))
        self.assertEqual(health.memory_stats(["Total: 256 KiB", "Used: 8 KiB", "80000000 00000001"]), (248, 124))
        self.assertEqual(health.memory_stats(["Total: 128 KiB", "Used: 128 KiB", "ffffffff"]), (0, 0))

    def test_fragmentation_aborts_before_encoder(self):
        bits = "00000001 " * 191 + "00000001"
        with self.assertRaisesRegex(health.RgbUnavailable, "最大连续块 124 KiB.*5244"):
            self.check(["Total: 24576 KiB", "Used: 768 KiB", bits, "RGB CHECKED 120.32"])

    def test_unknown_or_racing_stats_do_not_claim_fragmentation(self):
        self.assertEqual(health.memory_stats(["Total: 24576 KiB", "Used: 12 KiB", "00000007"]), (24564, None))
        self.assertEqual(health.memory_stats(["Total: 128 KiB", "Used: 12 KiB", "00000003"]), (116, None))
        self.assertEqual(self.check(["RGB CHECKED 40.37"]), 40.37)
        with self.assertRaisesRegex(RuntimeError, "未收到完整"):
            self.check(["Used: 200 KiB"])
        with self.assertRaisesRegex(health.RgbUnavailable, "5244"):
            self.check(["Total: 24576 KiB", "Used: 21520 KiB", "RGB CHECKED 2"])

    def test_cleanup_requires_checked_address_and_taken_camera(self):
        for addr, paused, requested, auto in (("bad$(date)", True, True, True),
                                              ("172.32.0.93", False, True, True),
                                              ("172.32.0.93", True, False, True),
                                              ("172.32.0.93", True, True, False)):
            self.board.host = addr
            self.board.camera.paused, self.board.camera.requested = paused, requested
            self.check(["RGB CHECKED 12"], auto)
            cmd = self.board.run.call_args.args[0]
            self.assertIn("allow_cleanup=0", cmd)
            self.assertNotIn("$(date)", cmd)
        self.board.camera = None
        self.check(["RGB CHECKED 13"])
        self.assertIn("allow_cleanup=0", self.board.run.call_args.args[0])

    def test_log_release_and_never_treat_refusal_as_success(self):
        self.check(["RGB HELD 688 2764", "RGB RELEASED 688 2764", "RGB CHECKED 5"])
        self.assertIn("allow_cleanup=1", self.board.run.call_args.args[0])
        self.assertTrue(any("释放 2764" in call.args[1] for call in self.report.call_args_list))
        with self.assertRaisesRegex(health.RgbUnavailable, "保留进程"):
            self.check(["RGB HELD 688 2764", "RGB ERROR 已保留进程"], status=1)

    def test_does_not_blame_old_kernel_errors_or_unknown_processes(self):
        self.board.run.return_value = (0, [CMA_ERROR])
        self.assertEqual(health.rgb_failure(self.board, 48, None, False), "")
        self.assertNotIn("5244", health.rgb_failure(self.board, 50, None, True))
        self.assertIn("5244", health.rgb_failure(self.board, 48, None, True))
        self.board.run.return_value = (0, [CMA_ERROR, "[ 48.701] mpp_buffer_get invalid input from get_wrap_buf"])
        self.assertIn("5244", health.rgb_failure(self.board, 48, PAIR_DIR, False))
        self.assertIn(PAIR_DIR + "/pairs.log", self.board.run.call_args.args[0])
        for bad in (PAIR_DIR + "/../../evil", "x; date", PAIR_DIR + "\nfoo"):
            health.rgb_failure(self.board, 48, bad, False)
            self.assertNotIn("pairs.log", self.board.run.call_args.args[0])

    def test_single_entry_check_runs_before_user_camera_is_paused(self):
        cmd = camera.camera_command(True, "preview", "spi", single_rgb=True)
        self.assertLess(cmd.index("start_single.sh"), cmd.index('kill -TERM "$pid"'))
        self.assertNotIn("start_single.sh", camera.camera_command(True, "deploy", "spi", single_rgb=True))
        self.assertNotIn("start_single.sh", camera.camera_command(True, "preview", "spi"))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.board = ssh_setup.BoardSession("192.0.2.1", Mock(), "test", Mock())
        self.board.closing_app = threading.Event()
        self.board.health = health.VisionHealth(Mock(), True)
        self.board.health.stamp = 40
        self.board.imu = Mock(done=threading.Event(), stop=threading.Event(), error="")
        self.board.deadline = lambda seconds: nullcontext()
        self.board.run = Mock(return_value=(0, [CMA_ERROR]))
        self.board.release_camera = Mock()
        self.board.release_port = Mock()
        # Socket readers are tested by the GUI+Paramiko simulator.
        p = patch.object(transport, "receive")
        p.start()
        self.addCleanup(p.stop)

    def launch(self, selected, *channels):
        self.board.command = Mock(side_effect=channels)
        return transport.WorkstationPreview(self.board, CFG, frozenset(selected))

    def test_rgb_start_fails_imu_still_streaming(self):
        done = threading.Event()
        self.board.release_camera.side_effect = done.set
        preview = self.launch({"imu", "rgb"}, channel(RGB_ERROR))
        self.assertTrue(done.wait(2))
        self.assertIsNone(preview.status)
        self.assertEqual(preview.modules, {"imu"})
        self.assertIn("5244", preview.failures["rgb"])
        self.assertFalse(self.board.imu.stop.is_set())
        self.board.imu.done.set()
        self.assertTrue(preview.stop.wait(2))
        self.assertEqual(preview.status, 0)
        self.board.release_camera.assert_called_once()

    def test_both_fail_once_preserve_imu(self):
        self.board.run.return_value = (0, [CMA_ERROR, RGB_ERROR])
        self.board.imu.done.set()
        preview = self.launch(transport.MODULES, channel(f"RUN_DIR={PAIR_DIR} MODE=off"), channel(SPI_ERROR))
        self.assertTrue(preview.stop.wait(2))
        self.assertEqual(preview.modules, {"imu"})
        self.assertEqual(preview.failures.keys(), {"rgb", "tof"})
        self.assertEqual(self.board.command.call_count, 2)
        self.assertIn('exec sh "$runner" tof ', self.board.command.call_args.args[0])
        self.board.release_camera.assert_called_once()
        self.board.release_port.assert_called_once()

    def test_spi_failure_restarts_only_rgb(self):
        preview = self.launch(transport.MODULES, channel(SPI_ERROR, "sh: can't kill pid 7: No such process"),
                              channel(status=143))
        self.assertTrue(preview.stop.wait(2))
        self.assertEqual(preview.modules, {"rgb", "imu"})
        self.assertIn("0x00", preview.failures["tof"])
        self.assertTrue(self.board.command.call_args.args[0].endswith('exec sh "$runner" rgb'))
        self.board.release_camera.assert_not_called()
        self.board.release_port.assert_called_once()
        self.board.run.assert_not_called()

    def test_do_not_retry_if_stopped_while_restoring(self):
        restoring, resume = threading.Event(), threading.Event()

        def release():
            restoring.set()
            resume.wait(2)

        self.board.release_camera.side_effect = release
        p = self.launch(transport.MODULES, channel(RGB_ERROR))
        self.assertTrue(restoring.wait(2))
        p.request_stop()
        resume.set()
        self.board.command.assert_called_once()
        self.assertTrue(p.stop.is_set())
        self.assertTrue(wait_status(p))
        self.assertEqual(p.status, 0)
        self.board.command.assert_called_once()

    def test_disconnect_unknown_errors_and_operator_stop_never_restart(self):
        for status, msg in ((1, "lock busy"), (-1, RGB_ERROR), (143, SPI_ERROR), (0, SPI_ERROR)):
            with self.subTest(status=status):
                p = self.launch(transport.MODULES, channel(msg, status=status))
                self.assertTrue(p.stop.wait(2))
                self.board.command.assert_called_once()
                self.assertFalse(p.failures)
                self.assertEqual(p.status, status)

    def test_single_failure_returns_original_cause(self):
        p = self.launch({"rgb"}, channel(RGB_ERROR, "cleanup"))
        self.assertTrue(p.stop.wait(2))
        self.assertEqual(p.status, 1)
        self.assertIn("5244", p.last_error)
        p = self.launch({"tof"}, channel(SPI_ERROR, "sh: can't kill pid 44: No such process"))
        self.assertTrue(p.stop.wait(2))
        self.assertIn("0x00", p.last_error)

    def test_no_fallback_on_legacy_dual_session(self):
        self.board.health = None
        p = self.launch(transport.VISION, channel(SPI_ERROR))
        self.assertTrue(p.stop.wait(2))
        self.assertEqual(p.status, 1)
        self.board.command.assert_called_once()
        self.assertFalse(p.failures)

    def test_legacy_missing_runner_preserves_camera_and_imu(self):
        self.board.command = Mock(return_value=channel("CAMERA UNAVAILABLE 请先部署单路 RGB"))
        with patch.object(ssh_setup, "login", return_value=self.board):
            p = ssh_setup.perform("preview", self.board.host, CFG, Mock(), Mock(), self.board.closing_app,
                                  modules={"imu", "rgb"})
        self.assertEqual(p.modules, {"imu"})
        self.assertIn("请先部署", p.failures["rgb"])
        self.board.command.return_value.sendall.assert_not_called()
        self.board.imu.done.set()
        self.assertTrue(p.stop.wait(2))


def wait_status(preview):
    for _ in range(100):
        if preview.status is not None:
            return True
        threading.Event().wait(.01)
    return False
