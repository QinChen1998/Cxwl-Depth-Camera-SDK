#!/bin/sh
# SoC V1.1. Start exactly one imaging path, using the same drivers as --pair.
set -eu
cd -- "$(dirname -- "$0")"
kind=$1
case "$kind" in
    rgb)
        [ -L /sys/bus/i2c/devices/4-0030/driver ] || { echo "未识别 SC3336" >&2; exit 1; }
        if pidof rkipc preview_consumer >/dev/null; then echo "RGB 已被占用" >&2; exit 1; fi ;;
    tof)
        [ -c /dev/spidev0.0 ] || { echo "SPI0 / CS0 未就绪" >&2; exit 1; }
        if pidof tof_driver tof_sync_driver irq_driver preview_consumer >/dev/null; then echo "ToF 已被占用" >&2; exit 1; fi
        case "$2" in 0|2|5|6|8|9|11|12) ;; *) exit 2 ;; esac ;;
    *) exit 2 ;;
esac
umask 077
lock=/run/rv1103_rgb_tof_v1_3.lock
mkdir "$lock" || { echo "板端已有采集会话" >&2; exit 1; }
driver=''; consumer=''; watcher=''; run=''; en=''; direction=''; restore=''
cleanup() {
    trap '' TERM INT HUP PIPE
    set +e
    for p in "$watcher" "$consumer" "$driver"; do
        [ -n "$p" ] || continue
        kill -TERM "$p" 2>/dev/null
        wait "$p" 2>/dev/null
    done
    if [ "$en" = new ]; then
        echo 0 > /sys/class/gpio/gpio54/value
        echo 54 > /sys/class/gpio/unexport
    elif [ -n "$en" ]; then
        echo "$en" > /sys/class/gpio/gpio54/value
        echo "$direction" > /sys/class/gpio/gpio54/direction
    fi
    if [ -n "$restore" ]; then
        v4l2-ctl -d /dev/v4l-subdev2 --set-ctrl="$restore" || echo "RGB 控制项恢复失败" >&2
    fi
    if [ -n "$run" ]; then
        rm -f "$run/tof.sock" "$run/readback.json"
        rmdir "$run" 2>/dev/null
    fi
    rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 143' TERM HUP INT
exec 3<&0
parent=$$
( IFS= read -r line <&3 || :; kill -TERM "$parent" 2>/dev/null || : ) &
watcher=$!
if [ "$kind" = rgb ]; then
    get() { v4l2-ctl -d /dev/v4l-subdev2 --get-ctrl="$1" | awk '{print $2}'; }
    exposure=$(get exposure); gain=$(get analogue_gain); blank=$(get vertical_blanking)
    [ -n "$exposure" ] && [ -n "$gain" ] && [ -n "$blank" ] || { echo "无法读取原相机参数" >&2; exit 1; }
    restore="vertical_blanking=$blank,exposure=$exposure,analogue_gain=$gain"
    LD_LIBRARY_PATH=/oem/usr/lib ./bin/preview_consumer --rgb-only - 999999 </dev/null &
    consumer=$!
else
    run=$(mktemp -d /tmp/rv1103_tof.XXXXXX)
    if [ ! -d /sys/class/gpio/gpio54 ]; then
        echo 54 > /sys/class/gpio/export; en=new
    else
        direction=$(cat /sys/class/gpio/gpio54/direction)
        en=$(cat /sys/class/gpio/gpio54/value)
    fi
    echo out > /sys/class/gpio/gpio54/direction
    echo 1 > /sys/class/gpio/gpio54/value
    export TMF8829_SPI_HZ=10000000 TMF8829_ENABLE_GPIO=54 TMF8829_CS_GPIO=54
    export TMF8829_SPI_DEV=/dev/spidev0.0 TMF_HOST_READBACK="$run/readback.json"
    export RV1103_SYNC_MODE=off CANONICAL_WARNING_POLICY=observe-all CANONICAL_RUN_ID="single_$$"
    ./bin/tof_driver -m -b 1 -d "$2" -i "$3" -s "$4" -r "$5" -p "$6" -o 1 -t 0 -g \
        --socket "$run/tof.sock" --quiet </dev/null 2>&1 &
    driver=$!
    n=0
    while [ ! -S "$run/tof.sock" ] || [ ! -s "$run/readback.json" ]; do
        if ! kill -0 "$driver" 2>/dev/null; then echo "ToF 驱动在首帧前退出" >&2; exit 1; fi
        n=$((n+1)); [ "$n" -lt 100 ] || { echo "ToF 初始化超时" >&2; exit 1; }
        sleep .1
    done
    printf 'TOF_READBACK %s %s\n' "$2" "$(cat "$run/readback.json")" >&2
    LD_LIBRARY_PATH=/oem/usr/lib ./bin/preview_consumer --tof-only "$run/tof.sock" 999999 </dev/null &
    consumer=$!
fi
rc=0
wait "$consumer" || rc=$?
consumer=''
exit "$rc"
