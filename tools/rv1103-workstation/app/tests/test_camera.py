"""Session lifetime and failure handling, with no board connections."""
from contextlib import nullcontext
import io
import threading
import unittest
from unittest.mock import Mock, patch

from tools.iic_h265_preview import camera, deploy, rate_check, ssh_setup, transport


READY = "CAMERA OWNER 235\nCAMERA READY 235 1\n"
PAUSED = READY + "CAMERA PAUSED\n"
NORMAL = PAUSED + "CAMERA RESTORED 550 1\n"
EXISTING = "PORT EXISTING\n"


def channel(reply):
    value = Mock(closed=False)
    value.makefile.return_value = io.BytesIO(reply.encode("utf-8"))
    return value


class CameraTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.closing = threading.Event()
        self.config = dict(transport.PREVIEW_CONFIG, bus="spi")

    def report(self, event, line):
        self.events.append((event, line))

    def session(self, camera_reply=NORMAL, port_reply=EXISTING):
        self.guard = channel(camera_reply)
        self.port = channel(port_reply)
        self.board = ssh_setup.BoardSession("192.0.2.23", Mock(fingerprint="mock"), "test", Mock())
        self.board.command = Mock(side_effect=[self.guard, self.port, channel(EXISTING)])
        self.board.deadline = lambda seconds: nullcontext()
        self.board.run = Mock(return_value=(0, ["DEPLOYED ok"]))
        self.board.remember_deployment = Mock()
        self.addCleanup(self.board.close)

    def perform(self, action="deploy", session=None, **options):
        with patch.object(ssh_setup, "login", return_value=self.board), \
             patch.object(deploy, "build_payload", return_value=("ok", b"fixture")), \
             patch.object(transport, "WorkstationPreview", side_effect=lambda *args: args[0]):
            return ssh_setup.perform(action, self.board.host, self.config, Mock(), self.report, self.closing,
                                     session, **options)

    def test_only_exact_process_and_no_boot_or_auth_changes(self):
        for bus in ("i2c", "spi"):
            command = camera.camera_command(True, "deploy", bus)
            self.assertIn('kill -TERM "$pid"', command)
            self.assertIn('trap \'finish "$@"\' EXIT', command)
            self.assertIn('exec "$exe" "$@"', command)
            self.assertIn('same_pid', command)
            for forbidden in ("killall", "-KILL", "kill -9", "eval ", "ps |", "/etc/", "/boot/", "reboot",
                              "chown ", "chmod ", "rm -", "authorized_keys", "systemctl", "service.sh"):
                self.assertNotIn(forbidden, command)
            read_only = camera.camera_command(False, "deploy", bus)
            for token in ("mkdir", "kill ", "rmdir", "cmdline", "environ", "exec ", "TAKE"):
                self.assertNotIn(token, read_only)

    def test_preflight_names_owner_and_does_not_touch_port(self):
        for who in ("tof_driver (PID 325)", "采集锁 /run/rv1103_rgb_tof_v1_3.lock", "rkipc (PID 235)"):
            self.session(f"CAMERA ERROR {who}\n")
            with self.assertRaises(RuntimeError) as err:
                self.perform()
            self.assertIn(who, str(err.exception))
            self.board.command.assert_called_once()
            self.guard.sendall.assert_not_called()
            self.board.run.assert_not_called()

    def test_opt_out_cannot_authorize_takeover_even_on_bad_reply(self):
        self.session(READY)
        with self.assertRaisesRegex(RuntimeError, "未勾选"):
            self.perform(auto_camera=False)
        self.assertIn("allow=0", self.board.command.call_args.args[0])
        self.guard.sendall.assert_not_called()

    def test_port_failure_does_not_disrupt_standalone_camera(self):
        self.session(READY, "PORT ERROR 设备树不支持\n")
        with self.assertRaisesRegex(RuntimeError, "设备树不支持"):
            self.perform()
        self.guard.sendall.assert_not_called()
        self.board.run.assert_not_called()
        self.assertNotIn("camera_warning", dict(self.events))

    def test_bad_rate_archive_does_not_interrupt_camera(self):
        self.session(READY)
        with patch.object(rate_check, "DIGEST", "bad"), patch("pathlib.Path.read_bytes", return_value=b"fake"):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.perform("rate")
        self.guard.sendall.assert_not_called()
        self.board.run.assert_not_called()

    def test_one_handoff_across_deploy_preview_and_reconfigure(self):
        self.session()
        result = self.perform()
        self.board.remember_deployment.assert_called_once()
        self.assertIs(self.board, result)
        self.config["resolution"] = "16x16"
        self.assertIs(self.board, self.perform("preview", session=result))
        self.guard.sendall.assert_called_once_with(b"TAKE\n")
        self.guard.shutdown_write.assert_not_called()
        self.assertIsNotNone(self.board.camera)
        result.close()
        result.close()
        self.guard.shutdown_write.assert_called_once()
        self.assertIn("PID 550", self.events[-1][1])
        self.assertIn("554 已恢复监听", self.events[-1][1])

    def test_no_original_camera_no_restart(self):
        self.session("CAMERA FREE\n")
        self.perform("preview").close()
        self.guard.sendall.assert_not_called()
        self.assertFalse(any("恢复" in line for _, line in self.events))

    def test_failed_install_keeps_old_pin_and_triggers_restore(self):
        self.session()
        self.board.run.return_value = (1, ["tof_driver (PID 878)"])
        with self.assertRaisesRegex(RuntimeError, "PID 878"):
            self.perform()
        self.board.remember_deployment.assert_not_called()
        self.guard.shutdown_write.assert_called_once()
        self.assertIn("rkipc 已恢复", self.events[-1][1])

    def test_camera_does_not_pause_twice_when_guard_disconnects(self):
        self.session()
        first = self.perform("preview")
        self.guard.closed = True
        with self.assertRaisesRegex(RuntimeError, "接管会话已中断"):
            self.perform("preview", first)
        self.guard.sendall.assert_called_once_with(b"TAKE\n")

    def test_marker_required_for_restore(self):
        for ending in ("", "CAMERA WARN 采集未释放\n", "CAMERA WARN 554 未监听\n"):
            self.session(PAUSED + ending)
            self.perform("preview").close()
            self.assertEqual(self.events[-1][0], "camera_warning")
            self.assertNotIn("已恢复", self.events[-1][1])

    def test_disconnected_ssh_does_not_report_success(self):
        self.session(PAUSED)
        self.guard.shutdown_write.side_effect = ssh_setup.paramiko.SSHException("simulated connection loss")
        self.perform("preview").close()
        self.assertEqual(self.events[-1][0], "camera_warning")
        self.board.transport.close.assert_called_once()

    def test_no_retake_after_race(self):
        self.session(READY + "CAMERA SKIPPED\nCAMERA ERROR PID changed\n")
        with self.assertRaisesRegex(RuntimeError, "PID changed"):
            self.perform()
        self.guard.sendall.assert_called_once()
        self.board.run.assert_not_called()
        self.assertNotIn("camera_warning", dict(self.events))

    def test_close_while_camera_exits_does_not_upload(self):
        self.session()
        self.guard.sendall.side_effect = lambda _: self.closing.set()
        with self.assertRaises(ssh_setup.Cancelled):
            self.perform()
        self.board.run.assert_not_called()
        self.guard.shutdown_write.assert_called_once()
        self.assertIn("已恢复", self.events[-1][1])

    def test_cleanup_of_port_cannot_skip_camera_restore(self):
        self.session()
        active = self.perform("preview")
        active.port = Mock()
        active.port.release.side_effect = OSError("port cleanup error")
        with self.assertRaisesRegex(OSError, "port cleanup error"):
            active.close()
        self.assertIn("rkipc 已恢复", self.events[-1][1])
        self.board.transport.close.assert_called_once()

    def test_recheck_all_paths(self):
        self.session()
        self.perform().close()
        for text in (self.board.run.call_args.args[0], transport.preview_command(self.config), rate_check.REMOTE):
            self.assertIn("capture_owners rkipc", text)
            self.assertIn("PID $ids", text)
            self.assertNotIn("kill -TERM", text)


if __name__ == "__main__":
    unittest.main()
