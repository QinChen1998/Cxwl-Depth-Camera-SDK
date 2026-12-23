#!/bin/sh
# RV1103 I2C3_M1, IMU. One foreground SSH session, no boot hooks.
set -eu
umask 077
export LC_ALL=C
dt=/proc/device-tree
node=$dt/i2c@ff460000
ctrl=ff460000.i2c
plat=/sys/bus/platform/devices/$ctrl
drv=/sys/bus/platform/drivers/rk3x-i2c
dev=/dev/i2c-3
root=/sys/kernel/config/device-tree/overlays
slot=$root/rv1103_imu_workstation
lock=/run/rv1103_imu_workstation.lock
fail() { echo "IMU ERROR $*"; exit 1; }
hex() { hexdump -v -e '1/1 "%02x"' "$1"; }
text() { tr -d '\000' < "$1"; }
rate() { if [ -f "$node/clock-frequency" ]; then hex "$node/clock-frequency"; else echo missing; fi; }
mux() { v=$(devmem 0xFF538018 32) || return 1; echo "$((v & 0x7700))"; }
pull() { v=$(devmem 0xFF5381CC 32) || return 1; echo "$((v & 0xf0))"; }
set_pull() { /usr/bin/io -4 0xFF5381CC "$(printf '0x%08x' "$((0x00f00000 | $1))")"; }
bound() {
    [ -c "$dev" ] && [ -L "$drv/$ctrl" ] && [ -f "$plat/i2c-3/name" ] &&
        [ "$(cat "$plat/i2c-3/name")" = rk3x-i2c ]
}
iic_free() {
    for other in /sys/bus/i2c/devices/3-* /sys/class/gpio/gpio58 /sys/class/gpio/gpio59; do
        [ ! -e "$other" ] || return 1
    done
    if [ -c "$dev" ] && fuser "$dev" >/dev/null 2>&1; then return 1; fi
    return 0
}
idle() {
    iic_free || return 1
    for other in /run/rv1103_rgb_tof_v1_3.lock /run/rv1103_tof_mw.lock "$root/tmf8829_workstation_port"; do
        [ ! -e "$other" ] || return 1
    done
    ! pidof tof_driver tof_sync_driver irq_driver preview_consumer algorithm_consumer >/dev/null 2>&1
}
wait_bus() {
    n=0
    while [ "$n" -lt 100 ]; do
        if bound; then return 0; fi
        n=$((n+1)); usleep 20000
    done
    return 1
}
pin_dir() { v=$(devmem 0xFF53000C 32) || return 1; echo "$((v & 0xc00))"; }
sda_low_latch() { v=$(devmem 0xFF530004 32) && [ "$((v & 0x400))" = 0 ]; }
free_gpio_pair() {
    [ ! -e "$dev" ] && [ ! -e "$drv/$ctrl" ] && [ "$(text "$node/status")" = disabled ] &&
        [ "$(mux)" = 0 ] && [ "$(cat /sys/class/gpio/gpiochip32/base)" = 32 ] &&
        [ "$(cat /sys/class/gpio/gpiochip32/label)" = gpio1 ] &&
        iic_free && "$reader" --check-iic-pins
}
restore_sda() {
    [ "$released" = 1 ] || return 0
    free_gpio_pair && sda_low_latch && [ "$(pull)" = "$oldpull" ] || return 1
    case "$(pin_dir)" in
        0) /usr/bin/io -4 0xFF53000C 0x04000400 || return 1 ;;
        1024) ;; # The initial direction write did not take effect.
        *) return 1 ;;
    esac
    [ "$(pin_dir)" = 1024 ] && sda_low_latch || return 1
    echo "IMU SDA RESTORED"
}
rd() { i2ctransfer -y 3 "w1@$addr" "$1" "r$2"; }
wr() { i2ctransfer -y 3 "w2@$addr" "$1" "$2"; }
# The verified reader restores its own changes. If killed, only undo the
# known workstation register values, never a conflicting configuration.
restore_sensor() {
    case "$(rd 0x0d 1)" in 0x02) wr 0x0d 0x00 || return 1 ;; 0x00) ;; *) return 1 ;; esac
    case "$(rd 0x0b 1)" in 0x80) wr 0x0b 0x00 || return 1 ;; 0x00) ;; *) return 1 ;; esac
    [ "$(rd 0x0d 2)" = "0x00 0x00" ] && [ "$(rd 0x0b 1)" = 0x00 ] || return 1
    case "$(rd 0x19 1)" in 0x20|0x00) ;; *) return 1 ;; esac
    case "$(rd 0x5c 1)" in 0x10|0x00) ;; *) return 1 ;; esac
    [ "$(rd 0x10 10)" = "$prior" ] && [ "$(rd 0x06 5)" = "$prior_fifo" ] && [ "$(rd 0x5c 1)" = 0x00 ] && return 0
    set -- $(rd 0x10 3) $(rd 0x06 5)
    [ "$#" = 8 ] || return 1
    case "$1:$2:$3" in 0x00:0x00:0x04|0x00:0x00:0x44|0x80:0x00:0x44|0x80:0x80:0x44) ;; *) return 1 ;; esac
    case "$4:$5:$6:$7:$8" in 0x00:0x00:0x00:0x00:0x00|0x00:0x00:0x09:0x00:0x00|0x00:0x00:0x09:0x08:0x00|0x00:0x80:0x09:0x08:0x00|0x00:0x80:0x09:0x08:0x46) ;; *) return 1 ;; esac
    for attempt in 1 2 3; do
        wr 0x0a 0x00 && wr 0x07 0x00 && wr 0x09 0x00 && wr 0x08 0x00 &&
            wr 0x19 0x00 && wr 0x5c 0x00 && [ "$(rd 0x5c 1)" = 0x00 ] && wr 0x11 0x00 && wr 0x10 0x00 && wr 0x12 0x04 &&
            [ "$(rd 0x10 10)" = "$prior" ] && [ "$(rd 0x06 5)" = "$prior_fifo" ] && return 0
        usleep 25000
    done
    return 1
}
restore_bus() {
    if [ "$dirty" = 1 ]; then
        # SPI may be running now. Restoration is scoped to the IIC3 controller.
        iic_free || return 1
        if [ "$sensor" = 1 ]; then restore_sensor || ok=0; fi
        if [ "$rebind" = 1 ] && [ -L "$drv/$ctrl" ]; then
            echo "$ctrl" > "$drv/unbind" || return 1
        fi
        if [ "$held" = 1 ]; then
            if [ "$(cat "$slot/status" 2>/dev/null)" = 1 ]; then
                echo 0 > "$slot/status" || return 1
            fi
            rmdir "$slot" || return 1
        fi
        if [ "$rebind" = 1 ] && [ ! -L "$drv/$ctrl" ]; then
            echo "$ctrl" > "$drv/bind" && wait_bus || ok=0
        fi
        if [ "$mode" = enable ]; then
            n=0
            while [ -e "$dev" ] && [ "$n" -lt 50 ]; do n=$((n+1)); usleep 20000; done
            [ ! -e "$dev" ] && [ "$(text "$node/status")" = disabled ] || ok=0
        else
            bound || ok=0
        fi
        # A rebind may reapply pinctrl defaults. Restore the original fields last.
        iic_free || return 1
        if [ "$mode" = enable ] && [ "$oldmux" = 0 ] && [ "$(mux)" = 13056 ] && [ ! -e "$dev" ]; then
            dir=$(devmem 0xFF53000C 32) || return 1
            [ "$((dir & 0xc00))" = 0 ] && /usr/bin/io -4 0xFF538018 0x77000000 || ok=0
        fi
        if [ "$(pull)" != "$oldpull" ]; then set_pull "$oldpull" || ok=0; fi
        [ "$(pull)" = "$oldpull" ] && [ "$(rate)" = "$oldrate" ] &&
            [ "$(mux)" = "$oldmux" ] && [ ! -e "$slot" ] || ok=0
    fi
}
cleanup() {
    trap - EXIT
    trap '' HUP TERM INT PIPE
    set +e
    ok=1
    restore_bus || ok=0
    restore_sda || ok=0
    if [ -n "$reader" ]; then rm -f "$reader" || ok=0; fi
    rmdir "$lock" || ok=0
    if [ "$ok" = 1 ]; then echo "IMU RESTORED"; else echo "IMU WARNING 原状态未确认，请核对 IMU、IIC3、GPIO58/59 和上下拉"; fi
}
# The host supplies the exact overlay after validating the live pin group.
# Short leases also end acquisition on EOF, a dead connection or a hung client.
receive() { IFS= read -r -t 8 reply; }
for tool in base64 mktemp chmod sha256sum i2ctransfer devmem fuser hexdump pidof usleep tr grep; do
    command -v "$tool" >/dev/null || fail "固件缺少 $tool"
done
[ -x /usr/bin/io ] || fail "固件缺少 /usr/bin/io，无法配置内部上拉"
printf 'test\n' | (receive && [ "$reply" = test ]) || fail "固件不支持带超时的 read"
if ! tr '\000' '\n' < "$dt/compatible" | grep -qx rockchip,rv1103 &&
    [ "$(text "$dt/model")" != "Luckfox Pico Mini" ]; then fail "无法确认 RV1103 板型"; fi
[ "$(text "$dt/aliases/i2c3")" = /i2c@ff460000 ] || fail "IIC3 控制器映射不匹配"
[ ! -e "$slot" ] || fail "上次 IMU 临时端口尚未释放"
group=$dt/pinctrl/i2c3/i2c3m1-xfer
ref=$group/phandle
[ -r "$ref" ] || ref=$group/linux,phandle
[ -r "$ref" ] && [ -r "$group/rockchip,pins" ] || fail "未找到 I2C3_M1 引脚组"
handle=$(hex "$ref")
cells=$(hex "$group/rockchip,pins")
for child in "$node"/*@*; do
    [ ! -d "$child" ] || { [ -f "$child/status" ] && [ "$(text "$child/status")" = disabled ]; } ||
        fail "IIC3 已有其他设备，请先释放总线"
done
dirty=0; held=0; rebind=0; sensor=0; reader=; released=0; release_sda=0
mkdir "$lock" || fail "IMU 正在使用或部署，请先停止另一工作台"
trap cleanup EXIT
trap 'exit 1' HUP TERM PIPE INT
idle || fail "IIC3 或 ToF 正在使用，请先结束原采集"
b=$(devmem 0xFF538008 32); d=$(devmem 0xFF530008 32); i=$(devmem 0xFF538184 32)
[ "$((b & 0x700))" = 0 ] && [ "$((d & 0x400))" = 0 ] && [ "$((i & 4))" = 4 ] ||
    fail "GPIO42 未释放，请先关闭 UART2_TX_M1 并确认 IMU INT1 为输入"
echo "IMU INT1"
oldpull=$(pull); oldmux=$(mux); oldrate=$(rate)
if [ -c "$dev" ]; then
    bound && [ "$(hex "$node/pinctrl-0")" = "$handle" ] && [ "$oldmux" = 13056 ] ||
        fail "已有 IIC3 节点不属于 I2C3_M1，拒绝改动"
    mode=existing
    if [ "$oldrate" != 00061a80 ]; then
        [ -w "$drv/unbind" ] && [ -w "$drv/bind" ] || fail "无法临时切换 IIC3 频率"
        mode=retime
    fi
else
    [ ! -e "$dev" ] && [ ! -e "$plat/i2c-3" ] && [ ! -e "$drv/$ctrl" ] &&
        [ "$(text "$node/status")" = disabled ] || fail "缺少 /dev/i2c-3，控制器状态异常"
    olddir=$(pin_dir)
    if [ "$oldmux" = 0 ] && [ "$olddir" = 1024 ]; then
        # V1.1 boot state: SDA driven low, SCL already input. Never touch SCL direction.
        tr '\000' '\n' < "$dt/compatible" | grep -qx rockchip,rv1103g-38x38-ipc-v10 &&
            sda_low_latch || fail "GPIO58 不是已知的板载 SDA 默认低电平，保留原配置"
        release_sda=1
    elif [ "$oldmux" != 13056 ] && { [ "$oldmux" != 0 ] || [ "$olddir" != 0 ]; }; then
        fail "GPIO58/59 复用不匹配或 SCL 为输出，保留原配置"
    fi
    mode=enable
fi
case "$mode" in
 existing) reply=existing ;;
 enable)
    [ "$handle:$cells" = "0000002f:000000010000001b0000000300000066000000010000001a0000000300000066" ] || fail "I2C3 overlay does not match this board"
    reply=$(cat i2c3.dtbo.txt) ;;
 *) fail "Configure I2C3_M1 at 400kHz before use" ;;
esac
[ "$reply" != STOP ] || exit 0
[ -n "$reply" ] || exit 1
# Unpack the verified reader before changing pins. Its check mode only queries ownership.
reader=$(mktemp /tmp/rv1103_imu.XXXXXX) || fail "无法创建 IMU 临时文件"
base64 -d > "$reader" <<'IMU_EOF' || fail "IMU 采集程序解包失败"
f0VMRgEBAQAAAAAAAAAAAAIAKAABAAAAcAsBADQAAADMIQAAAAQABTQAIAAIACgAGAAXAAEAAHAI
GwAACBsBAAgbAQAIAAAACAAAAAQAAAAEAAAABgAAADQAAAA0AAEANAABAAABAAAAAQAABAAAAAQA
AAADAAAANAEAADQBAQA0AQEAFAAAABQAAAAEAAAAAQAAAAEAAAAAAAAAAAABAAAAAQAUGwAAFBsA
AAUAAAAAAAEAAQAAACAfAAAgHwIAIB8CAG4BAAA8BgAABgAAAAAAAQACAAAAKB8AACgfAgAoHwIA
2AAAANgAAAAGAAAABAAAAFHldGQAAAAAAAAAAAAAAAAAAAAAAAAAAAcAAAAQAAAAUuV0ZCAfAAAg
HwIAIB8CAOAAAADgAAAABAAAAAEAAAAvbGliL2xkLXVDbGliYy5zby4wABEAAAAaAAAADQAAAAAA
AAABAAAAEwAAABIAAAAAAAAAGQAAABUAAAAAAAAAAgAAAAQAAAAWAAAAAAAAAAMAAAALAAAADgAA
AAwAAAAAAAAAAAAAAAUAAAAKAAAACAAAAAAAAAAAAAAAFAAAAAcAAAAAAAAAAAAAAAAAAAAGAAAA
FwAAABgAAAAAAAAAAAAAAAAAAAAAAAAACQAAAAAAAAAAAAAAAAAAAA8AAAAQAAAAEQAAABEAAAAD
AAAABAAAAAcAAABGBEIAFQGF30IUEUwJRIC2AAAAAAMAAAAFAAAABwAAAAAAAAAAAAAACQAAAAsA
AAAAAAAADgAAAA8AAAARAAAAEgAAABMAAAAAAAAAFAAAABYAAAAwuIINd9ebfH5V3XElbzeMfO0R
D1G1qBAivg+vsy0XD0ZYNw98YJx8ASP5pPnR4H6gn6kP+SxYvl+WkxwRe5x8W5o7D7graxVBTZ18
KB2MHGI+tGQKcVejOehEEAAAAAAAAAAAAAAAAAAAAAC+AAAAAAAAAAAAAAAgAAAA1gAAAAAAAAAA
AAAAIAAAAIsAAAAAAAAAAAAAABIAAAClAAAAAAAAAAAAAAASAAAAkgAAAAAAAAAAAAAAEgAAAKoA
AAAAAAAAAAAAABIAAAB/AAAAAAAAAAAAAAASAAAAFAAAAAAAAAAAAAAAEgAAAFIAAAAAAAAAAAAA
ABIAAACFAAAAAAAAAAAAAAASAAAAPgAAAAAAAAAAAAAAEgAAADMAAAAAAAAAAAAAABIAAABaAAAA
AAAAAAAAAAASAAAAcQAAAAAAAAAAAAAAEgAAADgAAAAAAAAAAAAAABIAAAALAAAAAAAAAAAAAAAS
AAAAIAAAAAAAAAAAAAAAEgAAALIAAAAAAAAAAAAAABIAAABrAAAAAAAAAAAAAAASAAAADQAAAAAA
AAAAAAAAEgAAAKAAAAAAAAAAAAAAABIAAAC3AAAAkCACAAQAAAARABQAJwAAAAAAAAAAAAAAEgAA
AEgAAAAAAAAAAAAAABIAAAAaAAAAAAAAAAAAAAASAAAAAGxpYmMuc28uMABzbnByaW50ZgB3cml0
ZQByYWlzZQBzdHJjbXAAc2lnZW1wdHlzZXQAcG9sbABpb2N0bABzaWdhY3Rpb24AbmFub3NsZWVw
AHN0cnRvdWwAX19lcnJub19sb2NhdGlvbgBjbG9zZQBfX3VDbGliY19tYWluAGFib3J0AGFsYXJt
AG1lbXNldABjbG9ja19nZXR0aW1lAHJlYWQAb3BlbgBzZXR2YnVmAHB1dHMAc3Rkb3V0AF9fZGVy
ZWdpc3Rlcl9mcmFtZV9pbmZvAF9fcmVnaXN0ZXJfZnJhbWVfaW5mbwCQIAIAFBYAAAwgAgAWBQAA
ECACABYPAAAUIAIAFhQAABggAgAWFwAAHCACABYQAAAgIAIAFgYAACQgAgAWEgAAKCACABYJAAAs
IAIAFgcAADAgAgAWCgAANCACABYYAAA4IAIAFggAADwgAgAWAQAAQCACABYVAABEIAIAFgsAAEgg
AgAWDgAATCACABYDAABQIAIAFgwAAFQgAgAWEQAAWCACABYNAABcIAIAFgQAAGAgAgAWAgAAZCAC
ABYTAABoIAIAFhkAAA3AoOHw3y3pBLBM4vCvG+kE4C3lBOCf5Q7gj+AI8L7l0BkBAADGj+IRyozi
0Pm85QDGj+IRyoziyPm85QDGj+IRyoziwPm85QDGj+IRyoziuPm85QDGj+IRyozisPm85QDGj+IR
yoziqPm85QDGj+IRyozioPm85QDGj+IRyozimPm85QDGj+IRyozikPm85QDGj+IRyoziiPm85QDG
j+IRyozigPm85QDGj+IRyoziePm85QDGj+IRyozicPm85QDGj+IRyoziaPm85QDGj+IRyoziYPm8
5QDGj+IRyoziWPm85QDGj+IRyoziUPm85QDGj+IRyoziSPm85QDGj+IRyoziQPm85QDGj+IRyozi
OPm85QDGj+IRyoziMPm85QDGj+IRyoziKPm85QDGj+IRyoziIPm85QDGj+IRyoziGPm85QAAAAAC
AFDj8EEt6ZDQTeIDAAAKAmCg4wYAoOGQ0I3i8IG96ARAkeV8GgHjARBA4wBQoOEEAKDh3v//6wAQ
UOK/AAAKqBoB4wQAoOEBEEDj2P//6wAAUOMFAAAKsBoB4wQAoOEBEEDj0v//6wAAUOOvAAAaACCg
4wQAoOECEKDhsFAC4wJQQOOp///rkCAC4wAwoOMCIEDjAxCg4bQAxeF0cALjAACS5QEgoOMCcEDj
mf//61AAwPKIPADjEACN4gEwQOMEMI3lCDCN4g8KQ/SL///rBBCN4gAgoOMPAKDjqP//6wQQjeIA
IKDjAgCg46T//+sEEI3iACCg4wEAoOOg///rBBCN4gAgoOMNAKDjnP//6wQQjeIAIKDjDgCg45j/
/+sJAKDjh///6wIQoOO4CgHjCBBA4wEAQOOj///rAACH5QAAUONzAAC6tCDV4QMXAONk///rAABQ
424AALoAAKDjxQEA6wAAUONyAAAawgEA6wAAUONvAAAaADCV5QAAU+NsAAAaATCg40QQoOMIMIXl
EgCg41kBAOsAAFDjZQAAGoAQoOMQAKDjVAEA6wAAUONgAAAagBCg4xEAoONPAQDrAABQ41sAABoJ
EKDjCACg40oBAOsAAFDjVgAAGjAHBeMFAEDj8AAA6wAwleUAAFPjUAAAGkYQoOMKAKDjPwEA6wAA
UONLAAAa4A4C4+YAAOsBAKDjmAEA6wAAUONFAAAaSACN4l0BAOsAAFDjQQAAGkgwneU5IgDjBhBD
4gIAUeE8AACKyBGf5QYAoOMMIKDjE/AT5z4AoOOSAwLgEAEA6wAAUOMzAAAa5QEA6wBgkOIBYKAT
AACg4zL//+sIMJXlAABT4yAAAAoDgKDjABCg4woAoOMZAQDrAECg4QAQoOMIAKDjFQEA6wBAhOEA
EKDjEQCg4xEBAOsAQIThABCg4xAAoOMNAQDrAECE4QQQoOMSAKDjCQEA6wAAlOECAAAaZQEA6wAA
UONFAAAKmAoD460AAOsBgFji4///GugKAeMCYKDjAQBA4wX//+sAAJflM///6z7//+rECgHjA2Cg
4wEAQOP+/v/rOf//6gFQoOMFYKDhNv//6gFgoOPM///qRCCg4wQAjeIT///rkAoB4wIXoOMBAEDj
G///6wBAUOIq//+6ARQL4wQgjeJEEEjj3P7/6wAAUOMk//+6oBoB4yQAjeIBEEDjCf//6wBgUOIe
//8aRDCd5SAAU+Mb//8aAoQL4xpwoONIgEzjRCCg4wAQoONMAI3i9/7/60hwjeVIII3iCBCg4QQA
oOHF/v/rAABQ49X//7pMMJ3lAQAT49H//xpwMN3lAABT487//xobAFfjBAAAGgQAoOH4/v/rA///
6ggAheW////qG3Cg4+X//+rcIAIAALCg4wDgoOMEEJ3kDSCg4QQgLeUEAC3lEMCf5QTALeUMAJ/l
DDCf5dL+/+q8/v/r0BgBAFgHAQAQBgEAGACf5Rgwn+UAAFPhHv8vARAwn+UAAFPjHv8vARP/L+GQ
IAIAkCACAAAAAAAkAJ/lJBCf5QAQQeBBEaDhoR+B4MEQsOEe/y8BEDCf5QAAU+Me/y8BE/8v4ZAg
AgCQIAIAAAAAADQwn+UAINPlAABS4x7/LxEQQC3pA0Cg4d///+scMJ/lAABT4wEAAAoUAJ/loP7/
6wEwoOMAMMTlEIC96JQgAgAAAAAAEBsBABwwn+UAAFPjBAAAChBALekQEJ/lEACf5a7+/+sQQL3o
1v//6gAAAACYIAIAEBsBALAwAuMCMEDjAACD5R7/L+EE4C3lDNBN4g0QoOEBAKDjYf7/6wAAUOML
AAAaBACd5dMtBONiIEHjQDIE45IggOAAIJ3lABCg4w8wQOMgA6DhkwLh4AzQjeIE8J3ksDAC4wEg
oOMCMEDjAACg4wAQoOMAIIPlDNCN4gTwneT6P6DjEEAt6QjQTeKTAADgsEAC4wAwoOMCQEDjBACN
5QAwjeUGAADqXv7/6wAAUOMIAACqdv7/6wAwkOUEAFPjBAAAGgAwlOUNEKDhDQCg4QAAU+Pz//8K
CNCN4hCAveh0MALj8EEt6RjQTeICMEDjAUCg4RAAjeUAYKDhFBCN5QJwoOEAAJPlECCN4gcXAOMp
/v/rBABQ4QAAoAMBAAAaGNCN4vCBvegAAFDjAFCg4QCAoKMBAACqVf7/6wCAkOUMMKDjk2Qk4LhA
VOGw///r+ADN4QCAjeUECQHjAQBA4wQgoOEFMKDhBxCg4RX+/+sAAODj6f//6rAwAuME4C3lJNBN
4gIwQOMA4KDjHBCN5QfAjeK0ENPhATCg47ghzeEAIKDhBwDN5QgAjeK4EM3htBHN4QIQoOO64M3h
vDDN4bYxzeEQwI3lxP//6yTQjeIE8J3ksDAC4wAgoOECMEDjMEAt6RzQTeK0MNPhAVCg4QgAzeUA
EKDjvDDN4QBAoOG+EM3hAgCg47ABzeEIMI3iCVDN5QEQoOMUMI3lDACN4q7//+sAAFDjDwAAGgEg
oOMHEI3iBACg4c7//+sAAFDjCQAAGgcw3eUFAFPhAQAAGhzQjeIwgL3oQAkB4wUgoOEBAEDjBBCg
4db9/+sAAODj9v//6vBDLekc0E3iAHCg4WP//+sAgKDhAZCg4QQgoOMUEI3iOgCg47b//+sAYFDi
HgAAGlr//+sAQJjgAVCp4BcQ3eUVMN3lFsDd5QEUoOFgABPjAxwB4gEgoBMMEIHgACCgAxTA3eUA
AFHjBBCH5fAAA+IIAIflASCgEwM0oOEAAFLjpECg4Qc8A+KFT4ThDDCD4KVQoOHwQcfhADCH5QQA
ABoGAKDhHNCN4vCDvegAYODj+v//6ggAjeV0CQHjADCN5QQgoOEEEI3lBTCg4QEAQOMAYODjnv3/
6/D//+oQQC3pINBN4gBAoOEBIKDjBxCN4g8AoOOC///rAABQ4ygAABoKIKDjFBCN4hAAoON8///r
AABQ4yIAABoFIKDjDBCN4gYAoON2///rAABQ4xwAABoCIKDjCBCN4g0AoONw///rAABQ4xYAABqw
MALjAjBA4wgwk+UDMJThFAAACgcw3eVqAFPjCwAAGggg3eUJMN3lAzCS4QcAABoAAFTjEgAAGhQQ
neV0MALjAjBA4xAgk+UCAFHhJgAACqwJAeMBAEDjd/3/6wAA4OMg0I3iEIC96Bwg3eV0MALjAjBA
4+AgAuIMIMPlGCDD5eP//+oUEJ3ldDAC4wIwQOMEIJPlAgBR4ez//xoIIJPlGBCd5QIAUeHo//8a
vDDT4bwh3eEDAFLhWBCfBeP//xoMIJ3lADCR5QMAUuHf//8aECDd5QQw0eUDAFLhAACgA9r//xog
0I3iEIC96BgQneUUIJPlAgBR4dT//xq4MdPhvCHd4QMAUuHgGAEDARBAA87//xrp///q6BgBABAA
wPLwTy3p2DkB4wKLLe0BMEDj+99N4jBrV+ywUALjYDCN5SBDCOMQC83tEgvN7QJQQOPA/v/rGAtB
7LhNTuOrigrjqopC4wagoOFUgI3lB7Cg4QAwoONQMI3l+GPN4QAwleUAAFPjmAAAGrL+/+vQIcXh
AICg4QGQoOEDMJLhBgAAGkAiBOMAMKDjDyBA4wAgkuABMKPg8IHF4fghxeEQAMDyATCg42gAjeID
EKDhACCg4xoLze28Ns3hOP3/6wAAUOOFAAC6LwAACmgAneWMEI3iQCCg4yX9/+sAAFDjegAA2mRA
jeXgOQHjATBA44xwjeIAYIfg+KXN4WBAneUHsKDhA3Cg4QUAAOoDAFPjbgAAiiDAheUkEMDlCwBW
4RcAAAoBENvkDQBR4/r//wogMJXlCgBR4wMAheABwIPi8f//GgAgoOMEEKDhJCDA5awDn+UV/f/r
AABQ4wcQoOGcA5/l4AAAChD9/+sAAFDjVgAAGgsAVuEgAIXl8IHF4ef//xrYpc3hZECd5dAhxeEI
AKDhCRCg4QIAUOADEMHg1T+P4tAgw+EDAFHhAgBQAcIAAIrYIcXhAwBZ4QIAWAGyAAAqXP7/69Ak
zeEDAFHhAgBQAREAADoCIKDjjBCN4iAAoOOt/v/rAABQ4zcAABqNIN3ljDDd5QI0g+BzML/mUDCN
5Uz+/+tAIgTjADCg4w8gQOMAIJLgATCj4PAkzeFwAI3i3P7/6wAAUOMnAAAaCiCa4Aswq+BwEJ3l
CmCS4Atwo+AGIJbgBzCn4AGAkuDBn6Pg2CPN4QkAU+EIAFIBnQAAiiAL3e0gIQrjADCg4wcgQOOI
GHDzMWtX7AMAV+ECAFYBlAAAitgjzeEJAFPhCABSAfiDzTFgi7A+jwBR4xMAAMpUMJ3lkyHD4DUi
AOPBP2PgGDCD4pIDA+DIAEPiOP7/6wAwleUAAFPjZv//CgAA4OP7343iAou97PCPvei1/P/rADCQ
5QQAU+Om//8K9v//6hD+/+sAgKDhAZCg4QASn+USLqDjPgCg42P+/+sAAFDj7f//Ggf+/+sAYKDh
AXCg4QT+/+tQIJ3lGKCa4nAwneX4Yc3h+ALN4dBozeHYBM3hALCr4iQgjeVEKgHj8APN4SAwjeXM
AI3i+GDN4QEgQOPHH6Dj8KDN4fCBzeFk/P/rjMGf5eDoAeMB4EDjzDCN4gAgg+ASboziATDc5AIg
guIMAFbhDxAD4gEQjuAjMo7gEBDR5RAw0+UBEELlAjBC5fT//xrMII3iCc2A4gxgguAAMODjAuCg
4QEg3uQIEKDjAjAj4FMgoOcBEFHiBCAC4KMwIuD6//8aBgBe4fX//xoDMODhzCCN4pKPgOILEKDj
DACC4HQqAeMBIEDjAoCI4jv8/+vH/f/rAGCg4QFwoOEIIKDhzBCN4gEAoONJ/P/rAABY4aT//xq+
/f/rBmBQ4AdwweAYIKDjADCg4woAoOELEKDh+GTN4V8AAOstLqDjADCg41wAAOsDMJLhAwAAGgEA
oON+/v/rAABQ45L//xoJAKDjLfz/6/P+/+oMCgHjAQBA4yD8/+sAAFDjiv//ukAiBOMAMKDjDyBA
4wggkuAJMKPg+CHF4UD//+roCQHjAQBA4xT8/+sAAODj+9+N4gKLvezwj73oGAoB4wEAQOMN/P/r
eP//6gEAoONg/v/rdv//6gDwIOP/EXoAAAAAANQgAgDcIAIAAABT4wAAUgMHAAAaAABR4wIRoLMA
AKCzAgAAugAAUAMCEeATAADgEzgAAOoI0E3iAGAt6QAAUeMGAAC6AABT4xEAALo1AADrBOCd5QjQ
jeIMAL3oHv8v4QAAcOKBEMHgAABT4xEAALosAADrBOCd5QjQjeIMAL3oAABw4oEQweAAIHLigzDD
4B7/L+EAIHLigzDD4CEAAOsE4J3lCNCN4gwAvegAAHDigRDB4B7/L+EAIHLigzDD4BgAAOsE4J3l
CNCN4gwAvegAIHLigzDD4B7/L+EAAFPjAABSAwQAABoAAFHjAABQAwAQ4BMAAOATBgAA6gjQTeIA
YC3pBwAA6wTgneUI0I3iDAC96B7/L+ECQC3pCACg4/D7/+sCgL3oAwBR4QIAUAHwQy3pAGCg4QFw
oOEc4J3lSAAAOgAAU+MSz28BE09vESBAjAIAAFHjEM9vARHPbxEgwIwCDMBE4CAQTOITPKDhEjGD
4SAAbOIyMIPhEiyg4QMAV+ECAFYBMQAAOgBQoOMBQKDjIBBM4hVcoOEUUYXhIABs4jRQheEUTKDh
AmBW4ANwx+AwS0XsAABc4yAAAAqiIKDhDECg4YMvguGjMKDhAwBX4QIAVgEfAAA6AmBW4ANwx+AG
AJbgBxCn4AaAoOEBYJDiB5Cg4QBwoeIBQFTi8v//GjFrR+wgMGziNmyg4SAgTOIXY4bhIBBM4jdi
huE3fKDhIABs4qEIcPIXPKDhFiyg4RYxg+E2MIPhMStD7KEIcPMAAF7jMAtR7PBgzhHwg73oEADA
8tb//+oGYJbgB3Cn4OT//+oQAMDy9P//6g3AoOHw3y3pBLBM4vCvG+kAAAAAAAAAAAAACQBGAAAA
MDEyMzQ1Njc4OWFiY2RlZgAAAABJTVUgRVJST1IgSUlDMyByZWc9MHglMDJ4IG49JXUgcmVzdWx0
PSVkIGVycm5vPSVkIHQ9JWxsdQoAAABJTVUgRVJST1IgVkVSSUZZIHJlZz0weCUwMnggZXhwZWN0
ZWQ9JTAyeCBnb3Q9JTAyeAoASU1VIEVSUk9SIEZJRk8gdD0lbGx1IHdvcmRzPSVkIHBhdHRlcm49
JWQgZmxhZ3M9MHglMDJ4CgBJTVUgRVJST1IgSU1VIGNvbnRyb2wvRklGTyBzdGF0ZSBjaGFuZ2Vk
AAAAAFNUT1AAAAAAUkVBRAAAAABJTVUgRVJST1IgaG9zdCBoZWFydGJlYXQgdGltZW91dAAAAABJ
TVUgTkVYVAAAAABJTVUgRVJST1IgRklGTyBjb3VudGVyIHN0YWxsZWQgb3IgcmV2ZXJzZWQAAElN
VSBGSUZPICVsbHUgJWxsdSAlbGx1ICVsbHUgJWQgJWQgJWxsdSAlbGx1IAAAACAlMDh4CgAALS1j
aGVjay1paWMtcGlucwAAAAAvZGV2L2dwaW9jaGlwMQAAZ3BpbzEAAAAweDZiAAAAADB4NmEAAAAA
L2Rldi9pMmMtMwAASU1VIEVSUk9SIElJQzMgdW5hdmFpbGFibGUgb3IgYnVzeQAASU1VIEVSUk9S
IHNlbnNvciByZXN0b3JlIGZhaWxlZACA/P9/AQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWAwBABAMAQABAAAA
AQAAAAwAAAAQBgEADQAAANAYAQAZAAAAIB8CABsAAAAEAAAAGgAAACQfAgAcAAAABAAAAAQAAABI
AQEA9f7/b/wBAQAFAAAAXAQBAAYAAAC8AgEACgAAAOwAAAALAAAAEAAAABUAAAAAAAAAAwAAAAAg
AgACAAAAwAAAABQAAAARAAAAFwAAAFAFAQARAAAASAUBABIAAAAIAAAAEwAAAAgAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAoHwIAAAAAAAAAAAAgBgEA
IAYBACAGAQAgBgEAIAYBACAGAQAgBgEAIAYBACAGAQAgBgEAIAYBACAGAQAgBgEAIAYBACAGAQAg
BgEAIAYBACAGAQAgBgEAIAYBACAGAQAgBgEAIAYBACAGAQAAAAAAAAAAAP////+AgEQAAAAAAOAA
AAAAAAQAAAAAAOAAR0NDOiAoR05VKSAzLjMuMiAyMDAzMTAwNSAoRGViaWFuIHByZXJlbGVhc2Up
AEdDQzogKGNyb3NzdG9vbC1ORyAxLjI0LjApIDguMy4wAEE2AAAAYWVhYmkAASwAAAAFNy1BAAYK
B0EIAQkCCgUMAhIEFAEVARcDGAEaAhwBIgEqASwCRAMALnNoc3RydGFiAC5pbnRlcnAALmdudS5o
YXNoAC5keW5zeW0ALmR5bnN0cgAucmVsLmR5bgAucmVsLnBsdAAuaW5pdAAudGV4dAAuZmluaQAu
cm9kYXRhAC5BUk0uZXhpZHgALmVoX2ZyYW1lAC5pbml0X2FycmF5AC5maW5pX2FycmF5AC5keW5h
bWljAC5nb3QALmRhdGEALmJzcwAuY29tbWVudAAuQVJNLmF0dHJpYnV0ZXMAAAAAAAAAAAAAAAAA
AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAsAAAABAAAAAgAAADQBAQA0AQAAFAAAAAAAAAAA
AAAAAQAAAAAAAAAXAAAABQAAAAIAAABIAQEASAEAALQAAAAEAAAAAAAAAAQAAAAEAAAAEwAAAPb/
/28CAAAA/AEBAPwBAADAAAAABAAAAAAAAAAEAAAABAAAAB0AAAALAAAAAgAAALwCAQC8AgAAoAEA
AAUAAAABAAAABAAAABAAAAAlAAAAAwAAAAIAAABcBAEAXAQAAOwAAAAAAAAAAAAAAAEAAAAAAAAA
LQAAAAkAAAACAAAASAUBAEgFAAAIAAAABAAAAAAAAAAEAAAACAAAADYAAAAJAAAAQgAAAFAFAQBQ
BQAAwAAAAAQAAAASAAAABAAAAAgAAAA/AAAAAQAAAAYAAAAQBgEAEAYAABAAAAAAAAAAAAAAAAQA
AAAAAAAAOgAAAAEAAAAGAAAAIAYBACAGAAA0AQAAAAAAAAAAAAAEAAAABAAAAEUAAAABAAAABgAA
AFgHAQBYBwAAeBEAAAAAAAAAAAAACAAAAAAAAABLAAAAAQAAAAYAAADQGAEA0BgAABAAAAAAAAAA
AAAAAAQAAAAAAAAAUQAAAAEAAAACAAAA4BgBAOAYAAAoAgAAAAAAAAAAAAAEAAAAAAAAAFkAAAAB
AABwggAAAAgbAQAIGwAACAAAAAoAAAAAAAAABAAAAAAAAABkAAAAAQAAAAIAAAAQGwEAEBsAAAQA
AAAAAAAAAAAAAAQAAAAAAAAAbgAAAA4AAAADAAAAIB8CACAfAAAEAAAAAAAAAAAAAAAEAAAABAAA
AHoAAAAPAAAAAwAAACQfAgAkHwAABAAAAAAAAAAAAAAABAAAAAQAAACGAAAABgAAAAMAAAAoHwIA
KB8AANgAAAAFAAAAAAAAAAQAAAAIAAAAjwAAAAEAAAADAAAAACACAAAgAABsAAAAAAAAAAAAAAAE
AAAABAAAAJQAAAABAAAAAwAAAGwgAgBsIAAAIgAAAAAAAAAAAAAABAAAAAAAAACaAAAACAAAAAMA
AACQIAIAjiAAAMwEAAAAAAAAAAAAAAgAAAAAAAAAnwAAAAEAAAAwAAAAAAAAAI4gAABPAAAAAAAA
AAAAAAABAAAAAQAAAKgAAAADAABwAAAAAAAAAADdIAAANwAAAAAAAAAAAAAAAQAAAAAAAAABAAAA
AwAAAAAAAAAAAAAAFCEAALgAAAAAAAAAAAAAAAEAAAAAAAAA
IMU_EOF
printf '%s  %s\n' 'fc98b8278f0504b17a2746d59af4c93c0dcae034b7ba217e540b72c055bd3a13' "$reader" | sha256sum -c - >/dev/null ||
    fail "IMU 采集程序校验失败，请重新部署"
chmod 700 "$reader" || fail "IMU 临时文件不可执行"
idle && [ "$(mux)" = "$oldmux" ] && [ "$(rate)" = "$oldrate" ] && [ "$(pull)" = "$oldpull" ] ||
    fail "IIC3 状态已变化，请重新连接"
if [ "$mode" != existing ]; then
    [ -d "$root" ] && [ -w "$root" ] || fail "固件未开放临时设备树 overlays"
    if [ "$mode" = enable ] && [ "$oldmux" = 0 ]; then
        free_gpio_pair && [ "$(pin_dir)" = "$olddir" ] ||
            fail "GPIO58/59 已被占用、方向变化或无法核验内核占用，保留原配置"
        if [ "$release_sda" = 1 ]; then
            sda_low_latch || fail "GPIO58 输出状态已变化，保留原配置"
            released=1
            /usr/bin/io -4 0xFF53000C 0x04000000 && [ "$(pin_dir)" = 0 ] &&
                free_gpio_pair || fail "GPIO58 临时切换输入失败，停止启用 IIC3"
            echo "IMU SDA RELEASED"
        fi
    fi
    mkdir "$slot" || fail "临时 IIC3 端口已被占用"
    held=1; dirty=1
    printf '%b' "$reply" > "$slot/dtbo" || fail "临时设备树加载失败"
    echo 1 > "$slot/status" || fail "临时 IIC3 配置未生效"
    [ "$(rate)" = 00061a80 ] || fail "IIC3 时钟未切换至 400 kHz"
    if [ "$mode" = retime ]; then
        idle && bound || fail "IIC3 已由其他进程占用"
        rebind=1
        echo "$ctrl" > "$drv/unbind" || fail "IIC3 解绑失败"
        echo "$ctrl" > "$drv/bind" || fail "IIC3 重新绑定失败"
    fi
    wait_bus || fail "未生成 /dev/i2c-3，请检查驱动"
fi
bound && idle && [ "$(rate)" = 00061a80 ] && [ "$(hex "$node/pinctrl-0")" = "$handle" ] &&
    [ "$(mux)" = 13056 ] || fail "IIC3 节点、驱动、速率或引脚复用异常"
echo "IMU PORT $mode"
dirty=1
if [ "$(pull)" != 80 ]; then set_pull 80 || fail "内部上拉配置失败"; fi
usleep 20000
[ "$(pull)" = 80 ] || fail "SDA / SCL 上拉读回不一致"
for n in 1 2 3 4 5; do
    level=$(devmem 0xFF530070 32); cs=$(devmem 0xFF550070 32)
    [ "$(((level >> 26) & 1))" = 1 ] || fail "SDA 上拉后仍为低电平，请检查 GPIO58"
    [ "$(((level >> 27) & 1))" = 1 ] || fail "SCL 上拉后仍为低电平，请检查 GPIO59"
    [ "$((cs & 2))" = 2 ] || fail "IMU CS 为低电平，请检查芯片接口选择"
    usleep 20000
done
echo "IMU PULL"
hits=0
for id in 0x6b 0x6a; do
    if who=$(i2ctransfer -y 3 "w1@$id" 0x0f r1 2>/dev/null) && [ "$((who))" = 106 ]; then
        hits=$((hits+1)); addr=$id
    fi
done
[ "$hits" = 1 ] || fail "无法唯一识别 IMU，请检查 0x6B / 0x6A、SA0、供电和上拉"
for n in 1 2 3; do
    who=$(rd 0x0f 1) && [ "$((who))" = 106 ] || fail "WHO_AM_I 读回不稳定"
done
echo "IMU CHIP $addr"
prior_fifo=$(rd 0x06 5) || fail "无法读取 FIFO 配置"
[ "$prior_fifo" = "0x00 0x00 0x00 0x00 0x00" ] && [ "$(rd 0x0d 2)" = "0x00 0x00" ] ||
    fail "IMU FIFO 或中断已被使用，已保留原配置"
prior=$(rd 0x10 10) || fail "无法读取 IMU 配置"
[ "$(rd 0x10 10)" = "$prior" ] && [ "$(rd 0x0d 1)" = 0x00 ] ||
    fail "IMU 配置变化或 INT1 已被使用"
set -- $prior
[ "$#" = 10 ] && [ "$(( $1 | $2 | $4 | $5 | $6 | $7 | $8 | ($9 & 0x1f) ))" = 0 ] &&
    [ "$(( $3 ))" = 4 ] && [ "${10}" = 0x00 ] ||
    fail "IMU 非空闲默认状态，已保留原配置"
echo "IMU NEXT"
receive || exit 1
case "$reply" in
    STOP) exit 0 ;;
    READ) ;;
    *) fail "未识别 IMU 请求" ;;
esac
iic_free && [ "$(rd 0x10 10)" = "$prior" ] && [ "$(rd 0x06 5)" = "$prior_fifo" ] ||
    fail "IMU 配置变化或总线已被占用"
iic_free && [ "$(rd 0x10 10)" = "$prior" ] && [ "$(rd 0x06 5)" = "$prior_fifo" ] ||
    fail "IMU 配置变化或总线已被占用"
[ "$(rd 0x0b 1)" = 0x00 ] && [ "$(rd 0x0d 2)" = "0x00 0x00" ] || fail "IMU DRDY busy"
[ "$(rd 0x5c 1)" = 0x00 ] && [ "$(rd 0x1a 1)" = 0x00 ] || fail "IMU timer/master busy"
sensor=1
touch "$TRI_DIR/ready"
ticks=0
while [ ! -e "$TRI_DIR/reader" ];do
 [ ! -e "$TRI_DIR/stop" ] || exit 0
 ticks=$((ticks+1));[ "$ticks" -lt 100 ] || fail "No consumer"
 sleep .05
done
./bin/tri_imu "$addr" || fail "IMU 高速采集异常退出，请检查 FIFO、IIC3 和连接状态"
