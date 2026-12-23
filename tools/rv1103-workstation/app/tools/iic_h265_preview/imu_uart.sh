# Host-only fragment appended to the IMU lock command for V1.1 deployment.
# INT1 is wired to TX. Never drive this pin, including during shutdown.
[ -d "$lock" ] || exit 1
export LC_ALL=C
dt=/proc/device-tree
dt_text() { tr -d '\000' < "$dt/$1"; }
dt_hex() { hexdump -v -e '1/1 "%02x"' "$dt/$1"; }
compatible() { tr '\000' '\n' < "$dt/compatible" | grep -Fxq "$1"; }
pin_pair() {
    # Two <bank pin function phandle> entries in either order.
    cells=$(dt_hex "pinctrl/$1/rockchip,pins") || return 1
    a=00000001$2$4
    b=00000001$3$4
    case "$cells" in
        "$a"????????"$b"????????|"$b"????????"$a"????????) return 0 ;;
        *) return 1 ;;
    esac
}
read_reg() {
    value=$(devmem "$1" 32) || return 1
    echo "$value" | grep -Eq '^0x[[:xdigit:]]{8}$' || return 1
    echo "$value"
}
read_pins() {
    mux=$(read_reg 0xFF538008) && dir=$(read_reg 0xFF530008) &&
        input=$(read_reg 0xFF538184)
}
compatible rockchip,rv1103 && [ "$(dt_text aliases/i2c3)" = /i2c@ff460000 ] ||
    fail "无法确认 RV1103 和 IIC3 映射，未切换 UART2"
read_pins || fail "无法读取 GPIO42/43 复用、方向或输入使能，未切换 UART2"
if [ "$((mux & 0x700))" = 0 ] && [ "$((dir & 0x400))" = 0 ] && [ "$((input & 4))" = 4 ]; then
    echo "IMU UART READY"
    exit 0
fi
[ "$((mux & 0x7700))" = "$((0x2200))" ] ||
    fail "GPIO42/43 复用不符合 UART2_M1，未切换，请检查 IMU INT1 和板型"
[ "$((dir & 0xc00))" = 0 ] && [ "$((input & 12))" = 12 ] ||
    fail "GPIO42/43 存在输出或输入缓冲未使能，未切换 UART2"
compatible rockchip,rv1103g-38x38-ipc-v10 &&
    [ "$(dt_text aliases/serial2)" = /serial@ff4c0000 ] &&
    pin_pair uart2/uart2m1-xfer 0000000a 0000000b 00000002 &&
    pin_pair i2c3/i2c3m1-xfer 0000001a 0000001b 00000003 ||
    fail "板型或 UART2_M1、I2C3_M1 引脚组不匹配，未切换 UART2"
[ "$(dt_text serial@ff4c0000/status)" = disabled ] &&
    [ "$(dt_text fiq-debugger/status)" = okay ] &&
    [ "$(dt_hex fiq-debugger/rockchip,serial-id)" = 00000002 ] &&
    grep -Eq '^ttyFIQ0[[:space:]]' /proc/consoles ||
    fail "无法确认 UART2 仅供 FIQ 调试，已保留原串口"
for tool in ip pidof fuser; do
    command -v "$tool" >/dev/null || fail "固件缺少 $tool，未切换 UART2"
done
[ -x /usr/bin/io ] || fail "固件缺少 /usr/bin/io，未切换 UART2"
usb=$(ip -4 addr show dev usb0) && [ "$(cat /sys/class/net/usb0/carrier)" = 1 ] &&
    echo "$usb" | grep -q 'inet ' && pidof adbd >/dev/null ||
    fail "请确认 USB 虚拟网口和 ADB 已开启，已保留原串口"
if [ -n "${SSH_CONNECTION:-}" ]; then
    set -f
    set -- $SSH_CONNECTION
    set +f
    [ "$#" = 4 ] && echo "$usb" | grep -Fq "inet $3/" ||
        fail "请通过 USB 虚拟网口连接开发板，已保留原串口"
else
    [ "$(cat /proc/$PPID/comm)" = adbd ] ||
        fail "无法确认 USB 调试通路，已保留原串口"
fi
for path in /sys/class/gpio/gpio42 /sys/class/gpio/gpio43 /sys/class/gpio/gpio58 /sys/class/gpio/gpio59 \
    /sys/bus/i2c/devices/3-* /run/rv1103_rgb_tof_v1_3.lock /run/rv1103_tof_mw.lock \
    /sys/kernel/config/device-tree/overlays/rv1103_imu_workstation \
    /sys/kernel/config/device-tree/overlays/tmf8829_workstation_port; do
    [ ! -e "$path" ] || fail "引脚或采集资源已占用（$path），未切换 UART2"
done
if pidof tof_driver tof_sync_driver irq_driver preview_consumer algorithm_consumer imu_fifo >/dev/null ||
    { [ -e /dev/i2c-3 ] && fuser /dev/i2c-3 >/dev/null 2>&1; }; then
    fail "IIC3 或其他采集正在使用，请先停止原采集，未切换 UART2"
fi
# Do not match the Linux IRQ number at the start of the line.
check_free() {
    grep -Ei "$1" "$2" >/dev/null && fail "GPIO42/43 已被其他驱动或中断占用，未切换 UART2"
    [ "$?" = 1 ] || fail "无法检查 GPIO42/43 占用，未切换 UART2"
}
check_free 'gpio1[ _-]+(10|11|42|43)([^0-9]|$)|gpio[ _-]?4[23]([^0-9]|$)' /proc/interrupts
if [ -e /sys/kernel/debug/gpio ]; then
    check_free 'gpio-4[23][ (]' /sys/kernel/debug/gpio
fi
for pins in /sys/kernel/debug/pinctrl/*/pinmux-pins; do
    [ -e "$pins" ] || continue
    owners=$(grep -E '^pin 4[23] ' "$pins") || [ "$?" = 1 ] || fail "无法读取引脚归属，未切换 UART2"
    if echo "$owners" | grep -E '^pin ' | grep -Ev '(\(MUX UNCLAIMED\)|fiq-debugger).*\(GPIO UNCLAIMED\)' >/dev/null; then
        fail "GPIO42/43 另有引脚使用者，未切换 UART2"
    fi
done
# Only bits 10:8 and 14:12 change. Reject an intervening pin configuration.
before=$mux
direction=$dir
enabled=$input
read_pins && [ "$mux:$dir:$input" = "$before:$direction:$enabled" ] ||
    fail "GPIO42/43 状态已变化，未切换 UART2，请重新检查"
/usr/bin/io -4 0xFF538008 0x77000000 ||
    fail "UART2 引脚写入失败，状态待核对，未启动 IMU"
read_pins && [ "$((mux))" = "$((before & ~0x7700))" ] &&
    [ "$dir:$input" = "$direction:$enabled" ] ||
    fail "UART2 切换后 GPIO42/43 读回不符，状态待核对，未启动 IMU"
echo "IMU UART RELEASED"
