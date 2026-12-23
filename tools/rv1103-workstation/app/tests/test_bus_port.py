"""Port activation is tested without access to any real device."""
from contextlib import nullcontext
import io
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from tools.iic_h265_preview import bus_port, ssh_setup, transport


def group(name, handle, *pins):
    cells = b"".join(struct.pack(">IIII", 1, pin, func, 9) for pin, func in pins)
    return name, f"{handle:08x}", cells.hex()


IIC = [group("i2c3m1-xfer", 123, (27, 3), (26, 3))]
SPI = [group("spi0m0-cs0", 11, (16, 4)), group("spi0m0-cs1", 12, (26, 5)),
       group("spi0m0-pins", 13, (17, 4), (19, 6), (18, 6))]


class PortTests(unittest.TestCase):
    def setUp(self):
        self.events = []

    def report(self, event, line):
        self.events.append((event, line))

    def session(self, output):
        channel = Mock(closed=False)
        channel.makefile.return_value = io.BytesIO(output.encode("utf-8"))
        session = ssh_setup.BoardSession("192.0.2.23", Mock(fingerprint="mock"), "test", Mock())
        session.command = Mock(return_value=channel)
        session.deadline = lambda seconds: nullcontext()
        return session, channel

    def start(self, groups, bus="spi", final="PORT TEMPORARY\nPORT RESTORED\n"):
        output = "".join("PORT GROUP " + " ".join(entry) + "\n" for entry in groups)
        session, channel = self.session(output + "PORT REQUEST\n" + final)
        self.addCleanup(session.close)
        bus_port.prepare_port(session, bus, True, self.report)
        return session, channel

    def test_existing_port_never_overlaid_or_removed(self):
        for bus in ("i2c", "spi"):
            session, channel = self.session("PORT EXISTING\n")
            bus_port.prepare_port(session, bus, True, self.report)
            session.close()
            channel.sendall.assert_not_called()
            self.assertIsNone(session.port)
            self.assertIn("沿用", self.events[-1][1])

    def test_switch_disabled_is_check_only(self):
        session, channel = self.session("PORT ERROR 未勾选自动临时启用端口。\n")
        with self.assertRaisesRegex(RuntimeError, "未勾选"):
            bus_port.prepare_port(session, "spi", False, self.report)
        session.close()
        self.assertIn("auto=0", session.command.call_args.args[0])
        self.assertNotIn("mkdir", session.command.call_args.args[0])
        self.assertNotIn("dtbo", session.command.call_args.args[0])
        channel.sendall.assert_not_called()

    def test_no_foreign_pins_or_static_phandle(self):
        self.assertEqual(bus_port._pin_handles("spi", SPI), struct.pack(">II", 11, 13))
        self.assertEqual(bus_port._pin_handles("i2c", IIC), struct.pack(">I", 123))
        separate = [group("spi0m0-" + label, 33 + i, (16 + i, 4 if i < 2 else 6))
                    for i, label in enumerate(("cs0", "clk", "mosi", "miso"))]
        self.assertEqual(bus_port._pin_handles("spi", separate), struct.pack(">4I", 33, 34, 35, 36))
        self.assertEqual(bus_port._pin_handles("spi", [group("spi0m0_cs0", 37, (16, 4)), SPI[2]]),
                         struct.pack(">II", 37, 13))
        for invalid in ([], SPI[:2], IIC, [("spi0m0-cs0", "00000000", SPI[0][2]), SPI[2]],
                        [group("spi0m0-cs0", 14, (16, 5)), SPI[2]],
                        [("spi0m0-cs0", "garbage", SPI[0][2]), SPI[2]]):
            with self.assertRaisesRegex(RuntimeError, "引脚组"):
                self.start(invalid)
        with self.assertRaisesRegex(RuntimeError, "引脚组"):
            self.start([group("i2c3m0-xfer", 4, (27, 3), (26, 3))], "i2c")

    def test_target_paths_and_rates_only_match_selected_bus(self):
        for bus, pins, rate in (("i2c", IIC, 1000000), ("spi", SPI, 10000000)):
            data = bus_port.overlay(bus, pins, True)
            header = struct.unpack_from(">10I", data)
            self.assertEqual(header[:3], (0xd00dfeed, len(data), 56))
            self.assertEqual(header[3] + header[8], len(data))
            self.assertIn(struct.pack(">I", rate), data)
            self.assertIn(bus_port.CONTROLLERS[bus].encode(), data)
            self.assertNotIn(b"i2c@ff470000", data)
            self.assertEqual(b"spidev@0" in data, bus == "spi")
            self.assertEqual(b"fbtft@0" in data, bus == "spi")
            self.assertEqual(b"clock-frequency" in data, bus == "i2c")
        self.assertNotIn(b"fbtft@0", bus_port.overlay("spi", SPI))

    def test_one_lease_per_session_held_across_mode_changes(self):
        for bus, groups in (("spi", SPI), ("i2c", IIC)):
            session, channel = self.start(groups, bus)
            bus_port.prepare_port(session, bus, True, self.report)
            session.command.assert_called_once()
            channel.sendall.assert_called_once()
            self.assertTrue(channel.sendall.call_args.args[0].endswith(b"\n"))
            channel.shutdown_write.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "总线不一致"):
                bus_port.prepare_port(session, "spi" if bus == "i2c" else "i2c", True, self.report)
            session.close()
            session.close()
            channel.shutdown_write.assert_called_once()
            self.assertIn("已撤销", self.events[-1][1])

    def test_activation_failure_stops_and_attempts_cleanup(self):
        session, channel = self.session("PORT GROUP " + " ".join(IIC[0]) +
                                        "\nPORT REQUEST\nPORT ERROR 驱动未就绪\nPORT RESTORED\n")
        with patch.object(ssh_setup, "login", return_value=session), \
             patch("tools.iic_h265_preview.camera.inspect_camera"), \
             patch("tools.iic_h265_preview.deploy.deploy_preview") as deploy:
            with self.assertRaisesRegex(RuntimeError, "驱动未就绪"):
                ssh_setup.perform("deploy", session.host, {"bus": "i2c"}, Mock(), self.report, threading.Event())
        deploy.assert_not_called()
        self.assertIn("已撤销", self.events[-1][1])
        channel.shutdown_write.assert_called_once()

    def test_deploy_failure_also_releases_port(self):
        session, channel = self.start(SPI)
        with patch.object(ssh_setup, "login", return_value=session), \
             patch("tools.iic_h265_preview.camera.inspect_camera"), \
             patch("tools.iic_h265_preview.deploy.deploy_preview", side_effect=RuntimeError("hash failed")):
            with self.assertRaisesRegex(RuntimeError, "hash failed"):
                ssh_setup.perform("deploy", session.host, {"bus": "spi"}, Mock(), self.report, threading.Event())
        self.assertIn("已撤销", self.events[-1][1])
        channel.shutdown_write.assert_called_once()

    def test_no_false_success_after_network_loss_or_busy_device(self):
        for reply in ("", "PORT BUSY\n", "PORT RETAINED\n"):
            session, _ = self.start(IIC, "i2c", "PORT TEMPORARY\n" + reply)
            session.close()
            self.assertEqual(self.events[-1][0], "port_warning")
            self.assertIn("未确认恢复", self.events[-1][1])

    def test_race_does_not_report_or_remove_someone_elses_session(self):
        output = "PORT GROUP " + " ".join(IIC[0]) + "\nPORT REQUEST\nPORT SKIPPED\nPORT ERROR 端口状态已变化\n"
        session, channel = self.session(output)
        with self.assertRaisesRegex(RuntimeError, "端口状态已变化"):
            bus_port.prepare_port(session, "i2c", True, self.report)
        session.close()
        channel.sendall.assert_called_once()
        channel.shutdown_write.assert_called_once()
        self.assertFalse(any(event == "port_warning" for event, _ in self.events))

    def test_no_persistence_no_takeover(self):
        for bus in ("spi", "i2c"):
            command = bus_port.port_command(bus, True)
            self.assertIn("device=" + transport.BUS_DEVICES[bus], command)
            self.assertIn("controller=" + bus_port.CONTROLLERS[bus], command)
            for forbidden in ("/etc/", "/boot/", "/root/", "luckfox-config", "reboot", "mount ",
                              "modprobe", "kill ", "unbind", "i2c@ff470000", "chmod", "chown"):
                self.assertNotIn(forbidden, command)
        with self.assertRaises(KeyError):
            bus_port.port_command("bad", True)
