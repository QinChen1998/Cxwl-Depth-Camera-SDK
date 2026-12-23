"""Run the real single-sensor launcher under local BusyBox with isolated stand-ins."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "tools/iic_h265_preview/start_single.sh"
DRIVER = """#!/usr/bin/python3
import os, socket, time
from pathlib import Path
import sys
args = sys.argv[1:]
assert args[args.index('-b')+1] == "1"
assert "-g" in args
assert os.environ["TMF8829_SPI_DEV"].endswith("/dev/spidev0.0")
assert Path("sys/class/gpio/gpio54/value").read_text().strip() == "1"
Path("driver.args").write_text(" ".join(args))
if Path("fail").exists():
    sys.exit(1)
s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
s.bind(args[args.index("--socket")+1])
Path(os.environ["TMF_HOST_READBACK"]).write_text('{"verified":true}')
time.sleep(6)
"""
CONSUMER = """#!/usr/bin/python3
import sys, time
from pathlib import Path
if sys.argv[1] == "--tof-only":
    assert Path(sys.argv[2]).is_socket()
else:
    assert sys.argv[1:3] == ["--rgb-only", "-"]
Path("consumer.args").write_text(" ".join(sys.argv[1:]))
time.sleep(6)
"""
CAMERA = """#!/bin/sh
echo "$*" >> camera.log
case "$3" in
    --get-ctrl=exposure) echo "exposure: 800";;
    --get-ctrl=analogue_gain) echo "analogue_gain: 12";;
    --get-ctrl=vertical_blanking) echo "vertical_blanking: 260";;
    --set-ctrl=*) exit 0;;
    *) exit 2;;
esac
"""


@unittest.skipUnless(sys.platform == "linux" and shutil.which("busybox"), "Needs Linux BusyBox ash")
class SingleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tree = root = Path(temp.name)
        for directory in ("dev", "sys/class/gpio/gpio54", "sys/bus/i2c/devices/4-0030", "tmp", "run", "bin"):
            (root / directory).mkdir(parents=True)
        for name, content in (("tof_driver", DRIVER), ("preview_consumer", CONSUMER), ("v4l2-ctl", CAMERA)):
            binary = root / "bin" / name
            binary.write_text(content)
            binary.chmod(0o700)
        src = SOURCE.read_text()
        for folder in ("/tmp/", "/dev/spidev", "/dev/v4l-subdev", "/sys/", "/run/"):
            src = src.replace(folder, str(root) + folder)
        src = src.replace("[ -c ", "[ -f ").replace("set -eu", "set -eu\npidof() { return 1; }")
        (root / "run.sh").write_text(src)
        self.gpio = root / "sys/class/gpio/gpio54"
        (self.gpio / "direction").write_text("in\n")
        (self.gpio / "value").write_text("0\n")
        self.tof = ["tof", "12", "600", "100", "6", "66"]

    def launch(self, args, wait_for_start=True):
        env = dict(os.environ, PATH=str(self.tree / "bin") + ":" + os.environ["PATH"])
        with subprocess.Popen(["busybox", "ash", "run.sh", *args], cwd=self.tree, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              start_new_session=True, text=True) as proc:
            try:
                if wait_for_start:
                    deadline = time.monotonic() + 3
                    while (not (self.tree / "consumer.args").exists() and proc.poll() is None
                           and time.monotonic() < deadline):
                        time.sleep(.02)
                output, _ = proc.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                self.fail("launcher or a child did not finish on EOF")
        self.assertEqual(list((self.tree / "run").iterdir()), [])
        self.assertEqual(list((self.tree / "tmp").iterdir()), [])
        if wait_for_start:
            self.assertTrue((self.tree / "consumer.args").exists(), output)
            self.assertIn(proc.returncode, (0, 143), output)
        return proc.returncode, output

    def test_tof_without_camera(self):
        (self.tree / "dev/spidev0.0").touch()
        _, output = self.launch(self.tof)
        self.assertIn('TOF_READBACK 12 {"verified":true}', output)
        self.assertIn("-b 1 -d 12 -i 600 -s 100 -r 6 -p 66", (self.tree / "driver.args").read_text())
        self.assertTrue((self.tree / "consumer.args").read_text().startswith("--tof-only "))
        self.assertFalse((self.tree / "camera.log").exists())
        self.check_gpio()

    def check_gpio(self):
        self.assertEqual((self.gpio / "direction").read_text(), "in\n")
        self.assertEqual((self.gpio / "value").read_text(), "0\n")

    def test_rgb_without_tof(self):
        (self.tree / "sys/bus/i2c/devices/4-0030/driver").symlink_to(self.tree / "bin")
        self.launch(["rgb"])
        self.assertFalse((self.tree / "driver.args").exists())
        self.assertIn("vertical_blanking=260,exposure=800,analogue_gain=12", (self.tree / "camera.log").read_text())
        self.assertEqual((self.tree / "consumer.args").read_text(), "--rgb-only - 999999")
        self.check_gpio()

    def test_early_failure_restores_gpio(self):
        (self.tree / "dev/spidev0.0").touch()
        (self.tree / "fail").touch()
        # Keep stdin open until the simulated driver reports failure.
        with subprocess.Popen(["busybox", "ash", "run.sh", *self.tof], cwd=self.tree, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True) as proc:
            try:
                self.assertEqual(proc.wait(timeout=3), 1)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                self.fail("driver failed but process did not exit")
            output = proc.stdout.read()
        self.assertIn("ToF 驱动在首帧前退出", output)
        self.assertNotIn("can't kill", output)
        self.check_gpio()
        self.assertFalse((self.tree / "consumer.args").exists())
        for name in ("run", "tmp"):
            self.assertEqual(list((self.tree / name).iterdir()), [])

    def test_missing_ports(self):
        for args in (["rgb"], self.tof):
            self.assertEqual(self.launch(args, False)[0], 1)
        self.assertFalse((self.tree / "consumer.args").exists())
        self.check_gpio()
