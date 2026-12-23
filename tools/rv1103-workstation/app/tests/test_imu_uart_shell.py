"""V1.1 deployment guard running under BusyBox, with synthetic device tree and GPIO."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools.iic_h265_preview import imu


@unittest.skipUnless(sys.platform == "linux" and shutil.which("busybox"), "needs local Linux BusyBox ash")
class UartGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="uart_mock_")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lock = self.root / "run/rv1103_imu_workstation.lock"
        self.lock.parent.mkdir()
        self.writes = self.root / "writes"
        self.mux = self.root / "0xFF538008"
        self.files = {
            "proc/device-tree/compatible": "rockchip,rv1103g-38x38-ipc-v10\0rockchip,rv1103\0",
            "proc/device-tree/aliases/serial2": "/serial@ff4c0000\0",
            "proc/device-tree/aliases/i2c3": "/i2c@ff460000\0",
            "proc/device-tree/pinctrl/uart2/uart2m1-xfer/rockchip,pins":
                "000000010000000b0000000200000065000000010000000a0000000200000065",
            "proc/device-tree/pinctrl/i2c3/i2c3m1-xfer/rockchip,pins":
                "000000010000001b0000000300000066000000010000001a0000000300000066",
            "proc/device-tree/serial@ff4c0000/status": "disabled\0",
            "proc/device-tree/fiq-debugger/status": "okay\0",
            "proc/device-tree/fiq-debugger/rockchip,serial-id": "00000002",
            "proc/consoles": "ttyFIQ0  -W-",
            "proc/interrupts": " 42: 0 GIC-0 132 Level rkcifhw",
            "sys/class/net/usb0/carrier": "1",
            "sys/kernel/debug/gpio": "",
            "sys/kernel/debug/pinctrl/dev/pinmux-pins":
                "pin 42 (gpio1-10): (MUX UNCLAIMED) (GPIO UNCLAIMED)\n"
                "pin 43 (gpio1-11): fiq-debugger (GPIO UNCLAIMED)",
            "dev/i2c-3": "",
            "0xFF538008": "0x0000aa35",
            "0xFF530008": "0x00000002",
            "0xFF538184": "0x000000FF",
        }
        for path, value in self.files.items():
            dest = self.root / path
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(value)
        fragment = imu.SCRIPT.with_name("imu_uart.sh").read_text(encoding="utf-8")
        self.assertEqual(fragment.count("/usr/bin/io -4"), 1)
        self.assertNotIn("reboot", fragment)
        self.script = (imu._BASE + imu._LOCK + fragment).replace(imu.IMU_DIR, str(self.root))
        for path in ("/proc/", "/sys/", "/run/", "/dev/i2c-3"):
            self.script = self.script.replace(path, str(self.root) + path)
        self.script = self.script.replace("[ -x /usr/bin/io ]", "true").replace("/usr/bin/io", "mock_io")
        self.script = r"""
devmem() {
    [ "$2" = 32 ] || return 1
    if [ "$1" = 0xFF538008 ] && [ -f race ]; then
        if [ -f seen ]; then echo 0x00002300; return; fi
        touch seen
    fi
    cat "$1"
}
mock_io() {
    echo "$*" >> writes
    [ "$*" = "-4 0xFF538008 0x77000000" ] || return 1
    if [ -f fail_io ]; then return 1; fi
    if [ -f ignored ]; then return 0; fi
    old=$(cat "$2")
    printf '0x%08x\n' "$(( (old & ~($3 >> 16)) | ($3 & 65535) ))" > "$2"
    if [ -f changed_dir ]; then echo 0x00000402 > 0xFF530008; fi
    if [ -f changed_neighbour ]; then echo 0x00008834 > 0xFF538008; fi
}
ip() { echo '    inet 172.32.0.93/16 brd 172.32.255.255 scope global usb0'; }
pidof() { if [ "$1" = adbd ]; then [ ! -f no_adb ]; else [ -f active ]; fi; }
fuser() { [ -f bus_busy ]; }
hexdump() { cat "$4"; }
""" + self.script

    def execute(self, peer="172.32.0.93", *, branch=None):
        result = subprocess.run(["busybox", "ash", "-c", self.script], input=b"", capture_output=True,
                                cwd=self.root, timeout=6, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C",
                                "SSH_CONNECTION": f"172.32.0.1 4321 {peer} 22" if peer else ""})
        out = result.stdout.decode()
        if branch:
            self.assertEqual(result.returncode, 0, (out, result.stderr))
            self.assertIn("IMU UART " + branch, out)
        else:
            self.assertNotEqual(result.returncode, 0, out)
            self.assertIn("IMU ERROR ", out, result.stderr)
            self.assertNotIn("IMU UART ", out)
        return out

    def test_masked_release_and_repeat_no_write(self):
        self.execute(branch="RELEASED")
        self.assertEqual(int(self.mux.read_text(), 16), 0x8835)
        self.execute(branch="READY")
        self.assertEqual(self.writes.read_text().splitlines(), ["-4 0xFF538008 0x77000000"])
        self.assertFalse(self.lock.exists())

    def test_input_skips_switch_even_if_gpio43_unrelated(self):
        self.mux.write_text("0x00005000")
        (self.root / "0xFF530008").write_text("0x00000800")
        self.execute(peer="", branch="READY")
        self.assertFalse(self.writes.exists())

    def test_incompatible_or_occupied_states_never_write(self):
        for path, value in (
            ("proc/device-tree/compatible", "rockchip,rv1106\0"),
            ("proc/device-tree/compatible", "rockchip,rv1103\0"),
            ("proc/device-tree/aliases/i2c3", "/i2c@wrong"),
            ("proc/device-tree/aliases/serial2", "/serial@wrong"),
            ("proc/device-tree/pinctrl/uart2/uart2m1-xfer/rockchip,pins", "wrong"),
            ("proc/device-tree/pinctrl/i2c3/i2c3m1-xfer/rockchip,pins", "wrong"),
            ("proc/device-tree/fiq-debugger/rockchip,serial-id", "00000001"),
            ("proc/device-tree/fiq-debugger/status", "disabled"),
            ("proc/device-tree/serial@ff4c0000/status", "okay"),
            ("proc/consoles", "ttyS2 -W-"), ("sys/class/net/usb0/carrier", "0"),
            ("sys/kernel/debug/gpio", " gpio-43 (other ) in hi"),
            ("sys/kernel/debug/pinctrl/dev/pinmux-pins", "pin 42 (gpio1-10): other (GPIO UNCLAIMED)"),
            ("proc/interrupts", "101: 32 gpio1  10 Level int1"),
            ("proc/interrupts", "101: 32 gpio-43 Level other"),
            ("0xFF538008", "0x00001200"), ("0xFF538008", "0x00003200"),
            ("0xFF530008", "0x00000400"), ("0xFF530008", "0x00000800"),
            ("0xFF538184", "0x00000004"), ("0xFF538184", "0x00000008"), ("0xFF538184", "bad"),
        ):
            with self.subTest(path=path, value=value):
                (self.root / path).write_text(value)
                self.execute()
                self.assertFalse(self.writes.exists())
                self.assertFalse(self.lock.exists())
                (self.root / path).write_text(self.files[path])

    def test_usb_conflicts_and_race(self):
        self.execute(peer="172.32.0.9")
        self.execute(peer="")
        for path in ("no_adb", "active", "bus_busy", "sys/class/gpio/gpio42", "sys/class/gpio/gpio43",
                     "run/rv1103_tof_mw.lock", "race"):
            with self.subTest(path=path):
                mark = self.root / path
                mark.parent.mkdir(parents=True, exist_ok=True)
                mark.touch()
                self.execute()
                self.assertFalse(self.lock.exists())
                mark.unlink()
        self.lock.mkdir()
        self.execute()
        self.assertTrue(self.lock.is_dir())
        self.assertFalse(self.writes.exists())

    def test_failed_or_unconfirmed_write_blocks_capture_and_never_reenables_tx(self):
        for cause in ("fail_io", "ignored", "changed_dir", "changed_neighbour"):
            with self.subTest(cause=cause):
                for name in ("0xFF538008", "0xFF530008"):
                    (self.root / name).write_text(self.files[name])
                (self.root / cause).touch()
                self.assertIn("未启动 IMU", self.execute())
                self.assertEqual(self.writes.read_text().splitlines(), ["-4 0xFF538008 0x77000000"])
                self.writes.unlink()
                (self.root / cause).unlink()
                self.assertFalse(self.lock.exists())
