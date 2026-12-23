"""BusyBox regression for the fixed-address USB guard, using a synthetic procfs."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools.iic_h265_preview.vision_health import memory_command


HELPERS = """
pidof() {
    case "$1" in
      rkipc) return 1;;
      udhcpc) echo "$clients";;
      adbd) echo 380;;
      *) return 1;;
    esac
}
ip() { echo " inet 172.32.0.93/16 scope global $flags usb0"; }
fake_term() {
    [ "$1" = -TERM ] && [ "$2" = 688 ] || exit 99
    echo "$2" >> terminated
    mv proc/688 proc/finished
    : > proc/net/tcp
}
clients=688
flags=''
SSH_CONNECTION="172.32.0.1 5555 172.32.0.93 22"
"""


@unittest.skipUnless(sys.platform == "linux" and shutil.which("busybox"), "needs local Linux BusyBox ash")
class CameraMemoryShellTests(unittest.TestCase):
    def put(self, path, text):
        item = self.root / path
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_text(text)
        return item

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.guard = self.root / "run/tmf8829_workstation_camera.lock"
        self.guard.mkdir(parents=True)
        self.put("proc/device-tree/compatible", "rockchip,rv1103\0")
        self.put("sys/class/net/usb0/carrier", "1")
        self.put("proc/net/tcp", "  0: 00000000:022A 00000000:0000 0A 0 0 0 0 0 6095\n")
        self.put("proc/net/tcp6", "")
        self.put("proc/uptime", "160.33 22.00\n")
        self.put("proc/rk_cma/rk-dma-heap-cma", "Total: 24576 KiB\nUsed: 12 KiB\n")
        self.put("proc/688/stat", "688 (udhcpc) S 1 " + "0 " * 17 + "870\n")
        self.put("proc/688/status", "Uid: 0 0 0 0\n")
        self.put("proc/688/comm", "udhcpc\n")
        self.cmd = "udhcpc\0-i\0usb0\0-T\0" + "1\0-A\0" + "0\0-b\0-q\0"
        self.put("proc/688/cmdline", self.cmd)
        binary = self.put("sbin/udhcpc", "test-busybox")
        (self.root / "proc/688/exe").symlink_to(binary)
        fd = self.root / "proc/688/fd"
        fd.mkdir()
        (fd / "5").symlink_to("socket:[6095]")
        for fileno, inode, kib in [(8, 41, 1460), (10, 41, 1460), (11, 42, 1024), (13, 43, 280)]:
            (fd / str(fileno)).symlink_to("/dmabuf:vmpi")
            self.put(f"proc/688/fdinfo/{fileno}",
                     f"ino: {inode}\nsize: {kib * 1024}\nexp_name: rk-dma-heap-cma\n")
        self.init = self.put("etc/init.d/S99usb0config", '#!/bin/sh\nTARGET_IP="172.32.0.93"\n')
        self.init.chmod(0o700)
        self.record = self.root / "terminated"

    def run_guard(self, overrides="", auto=True, host="172.32.0.93"):
        script = memory_command(host, auto)
        for folder in ("proc", "etc", "run", "sbin", "sys"):
            script = script.replace("/" + folder + "/", "./" + folder + "/")
        script = script.replace("141576e947d7ebdbd78dd0f29a18a6bdb172bc66b3908e0d3d6e0bc2bcbcf3dc",
                                hashlib.sha256(b"#!/bin/sh\n").hexdigest())
        script = script.replace('kill -TERM "$pid"', 'fake_term -TERM "$pid"')
        self.assertNotIn("kill ", script)
        return subprocess.run(["busybox", "ash", "-c", HELPERS + overrides + "\n" + script],
                              cwd=self.root, timeout=5, capture_output=True, text=True)

    def test_exact_owner_and_duplicate_descriptors(self):
        result = self.run_guard()
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(self.record.read_text(), "688\n")
        self.assertIn("RGB HELD 688 2764", result.stdout)
        self.assertIn("RGB RELEASED 688 2764", result.stdout)
        self.assertIn("RGB CHECKED 160.33", result.stdout)

    def assert_refused(self, *args, **kwargs):
        result = self.run_guard(*args, **kwargs)
        self.assertFalse(self.record.exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("RGB ERROR", result.stdout)

    def test_no_permission_no_verified_usb_or_more_than_one_client(self):
        self.assert_refused(auto=False)
        self.assert_refused(host="board.test")
        self.assert_refused(host="172.32.0.95")
        self.assert_refused('flags=dynamic')
        self.assert_refused('SSH_CONNECTION="192.0.2.1 52 192.0.2.2 22"')
        self.assert_refused('clients="688 695"')
        self.guard.rmdir()
        self.assert_refused()

    def test_unknown_image_or_different_flags_never_stopped(self):
        self.put("proc/688/cmdline", self.cmd + "-R\0")
        self.assert_refused()
        self.put("proc/688/cmdline", self.cmd.replace("usb0", "eth0"))
        self.assert_refused()
        self.put("proc/688/cmdline", self.cmd)
        self.init.write_text(self.init.read_text() + "unverified\n")
        self.assert_refused()

    def test_socket_or_orphan_check_is_required(self):
        self.put("proc/688/stat", "688 (udhcpc) S 2 " + "0 " * 17 + "870\n")
        self.assert_refused()
        self.put("proc/688/stat", "688 (udhcpc) S 1 " + "0 " * 17 + "870\n")
        self.put("proc/net/tcp", "")
        self.assert_refused()

    def test_no_video_descriptors_no_side_effect(self):
        for file in (self.root / "proc/688/fdinfo").iterdir():
            file.write_text("ino: 85\nsize: 124948\nexp_name: unrelated\n")
        result = self.run_guard()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RGB CHECKED", result.stdout)
        self.assertFalse(self.record.exists())

    def test_capture_lock_cancels(self):
        self.put("run/rv1103_rgb_tof_v1_3.lock", "")
        self.assert_refused()
