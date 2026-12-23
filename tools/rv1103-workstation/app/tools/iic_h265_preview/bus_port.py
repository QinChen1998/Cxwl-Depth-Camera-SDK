"""RV1103: borrow an existing port or hold one in configfs for this SSH session."""
from contextlib import suppress
import re
import struct

from .transport import BUS_DEVICES


PORT_NAMES = {"spi": "SPI0_M0 / CS0", "i2c": "I2C3_M1"}
CONTROLLERS = {"spi": "/spi@ff500000", "i2c": "/i2c@ff460000"}


def _u32(*values):
    return struct.pack(f">{len(values)}I", *values)


def _fdt(fragments):
    """Flatten only target-path fragments with literal properties (FDT v17).

    All pin references come from the running tree. No symbols, address fixups,
    compiler on the board, intermediate .dts files or writes to /boot.
    """
    strings = bytearray()
    tree = bytearray()
    offsets = {}

    def padded(data):
        return data + bytes(-len(data) % 4)

    def begin(name):
        tree.extend(_u32(1) + padded(name.encode("ascii") + b"\0"))

    def prop(name, value):
        if name not in offsets:
            offsets[name] = len(strings)
            strings.extend(name.encode("ascii") + b"\0")
        tree.extend(_u32(3, len(value), offsets[name]) + padded(value))

    begin("")
    for i, (path, properties) in enumerate(fragments):
        begin(f"fragment@{i}")
        prop("target-path", path.encode("ascii") + b"\0")
        begin("__overlay__")
        for name, value in properties.items():
            prop(name, value)
        tree.extend(_u32(2, 2))
    tree.extend(_u32(2, 9))
    # Ten header words followed by a zero-terminated 16-byte reserve map.
    strings_at = 56 + len(tree)
    header = _u32(0xd00dfeed, strings_at + len(strings), 56, strings_at, 40,
                  17, 16, 0, len(strings), len(tree))
    return header + bytes(16) + tree + strings


def _pin_handles(bus, groups):
    # A BSP can combine CLK/MOSI/MISO in one group or expose three separate ones.
    # Never select SPI0_CS1 (GPIO1_D2), which overlaps the ToF IIC pins.
    mux = {16: 4, 17: 4, 18: 6, 19: 6} if bus == "spi" else {26: 3, 27: 3}
    selected, covered = [], set()
    for name, phandle, cells in groups:
        name = name.lower().replace("_", "-")
        if bus == "spi" and not name.startswith("spi0m0-"):
            continue
        if bus == "i2c" and name != "i2c3m1-xfer":
            continue
        if not re.fullmatch(r"[a-fA-F0-9]{8}", phandle) or not re.fullmatch(r"(?:[a-fA-F0-9]{32}){1,4}", cells):
            continue
        handle = int(phandle, 16)
        entries = list(struct.iter_unpack(">IIII", bytes.fromhex(cells)))
        pins = {pin for bank, pin, function, _ in entries if bank == 1 and mux.get(pin) == function}
        if (handle in (0, 0xffffffff) or handle in selected or len(pins) != len(entries)
                or pins & covered):
            continue
        selected.append(handle)
        covered.update(pins)
    if covered != mux.keys():
        raise RuntimeError(f"设备树缺少完整的 {PORT_NAMES[bus]} 引脚组，已停止，未改动引脚。")
    return _u32(*selected)


def overlay(bus, groups, has_display=False):
    controller = CONTROLLERS[bus]
    fragments = []
    settings = {"pinctrl-names": b"default\0", "pinctrl-0": _pin_handles(bus, groups)}
    if bus == "spi":
        # Parent is still disabled here. Both optional children can share CS0.
        if has_display:
            fragments.append((controller + "/fbtft@0", {"status": b"disabled\0"}))
        fragments.append((controller + "/spidev@0", {
            "status": b"okay\0", "spi-max-frequency": _u32(10_000_000)}))
    else:
        settings["clock-frequency"] = _u32(1_000_000)
    # Activate the parent last, after its pins and child settings are ready.
    settings["status"] = b"okay\0"
    fragments.append((controller, settings))
    return _fdt(fragments)


# Runs inline over a dedicated SSH channel. Nothing is installed on the board.
# The shell owns only the overlay directory it successfully created. EOF is also
# the recovery path if Windows closes while capture is running.
_CHECK = r"""
set -eu
root=/sys/kernel/config/device-tree/overlays
slot=$root/tmf8829_workstation_port
fail() { echo "PORT ERROR $*"; exit 1; }
[ "$alias" != i2c3 ] || [ ! -e /run/rv1103_imu_workstation.lock ] ||
    fail "IMU 正在使用 IIC3，请先停止 IMU 并等待端口恢复。"
[ ! -e "$slot" ] || fail "检测到现有临时端口，请检查其他工作台或上次采集是否已结束。"
if [ -c "$device" ]; then echo "PORT EXISTING"; exit 0; fi
[ "$auto" = 1 ] || fail "缺少 $device，未勾选自动临时启用端口。"
"""

_GUARD = r"""
dt=/proc/device-tree
node=$dt$controller
text_value() { tr -d '\000' < "$1"; }
hex_value() { hexdump -v -e '1/1 "%02x"' "$1"; }
busy() {
    [ -d /run/rv1103_rgb_tof_v1_3.lock ] || [ -d /run/rv1103_tof_mw.lock ] ||
        pidof tof_driver tof_sync_driver time_driver irq_driver preview_consumer algorithm_consumer >/dev/null ||
        { [ -c "$device" ] && command -v fuser >/dev/null && fuser "$device" >/dev/null 2>&1; }
}
[ ! -e "$device" ] || fail "$device 不是字符设备，已停止。"
[ -d "$root" ] && [ -w "$root" ] || fail "固件未开放可写的设备树 overlays 接口。"
command -v hexdump >/dev/null || fail "固件缺少 hexdump，无法核对引脚组。"
command -v pidof >/dev/null || fail "固件缺少 pidof，无法确认采集状态。"
if ! tr '\000' '\n' < "$dt/compatible" 2>/dev/null | grep -qx 'rockchip,rv1103' &&
   [ "$(text_value "$dt/model" 2>/dev/null)" != "Luckfox Pico Mini" ]; then
    fail "无法识别 RV1103 设备树，已停止自动启用。"
fi
[ -r "$dt/aliases/$alias" ] && [ "$(text_value "$dt/aliases/$alias")" = "$controller" ] ||
    fail "当前设备树的 $alias 映射不符合自研 RV1103。"
disabled() { [ -r "$node/status" ] && [ "$(text_value "$node/status")" = disabled ]; }
disabled || fail "控制器未处于 disabled 状态，但缺少 $device，请检查驱动绑定和设备树。"
busy && fail "ToF 已被占用，请先停止采集。"
if [ "$alias" = spi0 ]; then
    pins="48 49 50 51"
    [ ! -e /sys/class/spi_master/spi0 ] || fail "SPI0 控制器已在使用。"
    [ -r "$node/spidev@0/compatible" ] && tr '\000' '\n' < "$node/spidev@0/compatible" | grep -Eq '^(rockchip,)?spidev$' ||
        fail "设备树没有可用的 spidev@0，无法启用 CS0。"
    [ "$(hex_value "$node/spidev@0/reg")" = 00000000 ] || fail "spidev@0 片选与 CS0 不一致。"
    [ ! -d "$node/fbtft@0" ] || echo "PORT DISPLAY"
else
    pins="58 59"
    [ ! -e /sys/class/i2c-adapter/i2c-3 ] || fail "I2C3 控制器已在使用。"
fi
for pin in $pins; do
    [ ! -e "/sys/class/gpio/gpio$pin" ] || fail "GPIO$pin 已被导出，已停止自动启用。"
done
for child in "$node"/*@*; do
    [ -d "$child" ] || continue
    case "$alias:$child" in "spi0:$node/spidev@0"|"spi0:$node/fbtft@0") continue;; esac
    [ -r "$child/status" ] && [ "$(text_value "$child/status")" = disabled ] ||
        fail "控制器还有其他已配置的子设备，已停止自动启用。"
done
for group in "$dt/pinctrl/$alias"/*; do
    ref=$group/phandle
    [ -r "$ref" ] || ref=$group/linux,phandle
    [ -r "$ref" ] && [ -r "$group/rockchip,pins" ] || continue
    echo "PORT GROUP $(basename "$group") $(hex_value "$ref") $(hex_value "$group/rockchip,pins")"
done
echo "PORT REQUEST"
IFS= read -r blob || exit 1
[ -n "$blob" ] || exit 1
cleanup() {
    trap - EXIT
    trap '' HUP INT TERM PIPE
    set +e
    n=0
    while busy && [ "$n" -lt 10 ]; do sleep 1; n=$((n+1)); done
    if busy; then echo "PORT BUSY"; return; fi
    if [ "$(cat "$slot/status" 2>/dev/null)" = 1 ]; then
        echo 0 > "$slot/status" || { echo "PORT RETAINED"; return; }
    fi
    rmdir "$slot" || { echo "PORT RETAINED"; return; }
    n=0
    while [ -e "$device" ] && [ "$n" -lt 2 ]; do sleep 1; n=$((n+1)); done
    disabled && [ ! -e "$device" ] && echo "PORT RESTORED" || echo "PORT RETAINED"
}
disabled && [ ! -e "$device" ] && ! busy || { echo "PORT SKIPPED"; fail "端口状态已变化，请重新连接。"; }
mkdir "$slot" || { echo "PORT SKIPPED"; fail "无法创建临时端口，其他工作台可能正在操作。"; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM PIPE
printf '%b' "$blob" > "$slot/dtbo" || fail "内核拒绝加载临时设备树。"
echo 1 > "$slot/status" || fail "内核未能启用端口，请检查引脚冲突和驱动。"
n=0
while [ ! -c "$device" ] && [ "$n" -lt 3 ]; do sleep 1; n=$((n+1)); done
[ -c "$device" ] || fail "临时启用后仍未生成 $device，请检查驱动和引脚复用。"
echo "PORT TEMPORARY"
IFS= read -r stop || :
"""


def port_command(bus, auto):
    alias = "spi0" if bus == "spi" else "i2c3"
    return (f"device={BUS_DEVICES[bus]}\ncontroller={CONTROLLERS[bus]}\n"
            f"alias={alias}\nauto={int(bool(auto))}\n" + _CHECK + (_GUARD if auto else ""))


class TemporaryPort:
    def __init__(self, channel, bus, report):
        self.channel, self.bus, self.report = channel, bus, report
        self.stream = channel.makefile("rb")
        self.label = f"{PORT_NAMES[bus]} · {BUS_DEVICES[bus]}"
        self.sent = False

    def start(self, auto):
        groups, display = [], False
        self.channel.settimeout(8)
        for raw in self.stream:
            line = raw.decode("utf-8", errors="replace").strip()
            if line == "PORT EXISTING":
                self.report("port_log", f"{self.label} 已就绪，沿用当前端口。")
                return False
            if line.startswith("PORT ERROR "):
                raise RuntimeError(f"{self.label} · {line[11:]}")
            if line == "PORT SKIPPED":
                self.sent = False
            elif line == "PORT DISPLAY":
                display = True
            elif line.startswith("PORT GROUP "):
                fields = line.split()
                if len(fields) == 5:
                    groups.append(fields[2:])
            elif line == "PORT REQUEST" and auto and not self.sent:
                dtbo = overlay(self.bus, groups, display)
                self.report("port_log", f"{self.label} 尚未开启，正在临时启用…")
                # POSIX printf %b accepts \0ddd. No binary file or dtc on the board.
                data = "".join(f"\\0{byte:03o}" for byte in dtbo)
                self.sent = True
                self.channel.sendall((data + "\n").encode("ascii"))
            elif line == "PORT TEMPORARY" and self.sent:
                self.report("port_log", f"{self.label} 已临时启用，结束后自动恢复。")
                return True
        raise RuntimeError(f"{self.label} 端口检查中断，请核对固件和 SSH 连接。")

    def release(self):
        restored = False
        detail = "SSH 连接中断，请核对端口状态。"
        try:
            # EOF also releases a guard waiting for pin validation when the
            # client rejects a device tree. Drain its reply before closing SSH.
            self.channel.settimeout(14 if self.sent else 2)
            if not self.channel.closed:
                self.channel.shutdown_write()
            for raw in self.stream:
                reply = raw.strip()
                if reply == b"PORT RESTORED":
                    restored = True
                elif reply == b"PORT BUSY":
                    detail = "设备或采集锁仍被占用，已保留临时端口。"
                elif reply == b"PORT RETAINED":
                    detail = "请核对设备树和设备节点状态。"
        except (OSError, EOFError):
            pass
        finally:
            with suppress(OSError, EOFError):
                self.stream.close()
                self.channel.close()
        if self.sent:
            if restored:
                self.report("port_log", f"{self.label} 已撤销本次临时启用。")
            else:
                self.report("port_warning", f"{self.label} 未确认恢复 · {detail}")


def prepare_port(session, bus, auto, report):
    if session.port is not None:
        if session.port.bus != bus or session.port.channel.closed:
            raise RuntimeError("临时端口已断开或总线不一致，请停止后重新连接。")
        return
    with session.deadline(15):
        port = TemporaryPort(session.command(port_command(bus, auto)), bus, report)
        session.port = port
        if not port.start(auto):
            session.port = None
            port.release()
