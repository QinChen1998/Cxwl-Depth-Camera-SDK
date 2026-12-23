#!/bin/sh
set -eu
root=$PWD
lock=/run/rv1103_rgb_tof_v1_3.lock
mkdir "$lock" || exit 1
trap 'rmdir "$lock"' EXIT
mode=$TRI_SYNC;period=$TRI_PERIOD
frames=$1; seconds=$((frames/(TRI_HZ-2)+35))
# The requested period is a lower bound. Dual / long range and larger
# 30 Hz profiles can exceed it. Keep the finite frame limit in tri_consumer.
case "$TRI_MODE:$TRI_HZ" in
  0:15|2:15|5:15|6:15|8:15|9:15|11:15|12:15|5:30|6:30) ;;
  *) seconds=$((frames/5+35));;
esac
if [ "$frames" -eq 0 ];then seconds=0;fi
gp='';cp='';pp='';en_owned=0;run=''
exposure=$(v4l2-ctl -d /dev/v4l-subdev2 --get-ctrl=exposure | awk '{print $2}')
gain=$(v4l2-ctl -d /dev/v4l-subdev2 --get-ctrl=analogue_gain | awk '{print $2}')
blank=$(v4l2-ctl -d /dev/v4l-subdev2 --get-ctrl=vertical_blanking | awk '{print $2}')
old_en='';old_dir=''
cleanup(){
 trap - EXIT
 trap '' INT TERM HUP PIPE
 set +e
 for p in "$cp" "$gp" "$pp";do [ -z "$p" ] || { kill "$p" 2>/dev/null || true;wait "$p" 2>/dev/null || true; };done
 v4l2-ctl -d /dev/v4l-subdev2 --set-ctrl="vertical_blanking=$blank,exposure=$exposure,analogue_gain=$gain" || true
 if [ "$en_owned" = 1 ];then echo 0 >/sys/class/gpio/gpio54/value;echo 54 >/sys/class/gpio/unexport
 elif [ -n "$old_en" ];then echo "$old_en" >/sys/class/gpio/gpio54/value;echo "$old_dir" >/sys/class/gpio/gpio54/direction;fi
 rmdir "$lock" || echo "Capture lock restore error" >&2
 if [ -f "$run/readback.json" ];then cat "$run/readback.json";fi
 echo "RUN_RESTORED dir=$run"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP PIPE
run="$TRI_DIR"
unset RV1103_TOF_SCHEDULE_PATH
echo "RUN_DIR=$run MODE=$mode BUS=spi ACCURACY=$TRI_ACCURACY"
cat /proc/cpuinfo >"$run/board.txt"
printf 'exposure=%s gain=%s vblank=%s\n' "$exposure" "$gain" "$blank" >"$run/restore.txt"
if [ ! -d /sys/class/gpio/gpio54 ];then echo 54 >/sys/class/gpio/export;en_owned=1
else old_en=$(cat /sys/class/gpio/gpio54/value);old_dir=$(cat /sys/class/gpio/gpio54/direction);fi
echo out >/sys/class/gpio/gpio54/direction;echo 1 >/sys/class/gpio/gpio54/value
if [ "$mode" != off ];then
 iomux 1 25 | grep -q '= 0$' || { echo 'INT GPIO57 must already be in GPIO input mode';exit 1; }
 export SYNC_VERIFY_INT=1
else
 unset SYNC_VERIFY_INT
fi
export RV1103_SYNC_MODE="$mode"
if [ "$mode" = phase ];then export SYNC_AE_READY_FILE="$run/ae.ready";else unset SYNC_AE_READY_FILE;fi
export CANONICAL_WARNING_POLICY=observe-all CANONICAL_RUN_ID="v1_3_${mode}_$$"
export TMF8829_SPI_HZ=10000000 TMF8829_ENABLE_GPIO=54
export TMF8829_SPI_DEV=/dev/spidev0.0
export TMF_HOST_READBACK="$run/readback.json"
unset SYNC_PHASE_OPEN_LOOP SYNC_GPIO6_GATE SYNC_EXTERNAL_PWM SYNC_LOCK_AE
mkfifo "$run/data.fifo"
"$root/bin/tri_control" <"$run/data.fifo" >"$TRI_PHASE" & pp=$!
set -- -m -b 1 -d "$TRI_MODE" -p "$period" -t "$seconds" -i 600 -s 100 -o 1 -r 6 --socket "$run/tof.sock" --quiet
[ "$TRI_SIGNAL" = off ] || set -- "$@" -g
"$root/bin/tof_sync_driver" "$@" >"$run/data.fifo" 2>&1 &
gp=$!
for n in $(seq 1 100);do [ ! -S "$run/tof.sock" ] || break;kill -0 "$gp";sleep .1;done
[ -S "$run/tof.sock" ]
consumer=tri_consumer
LD_LIBRARY_PATH=/oem/usr/lib "$root/bin/$consumer" --pair "$run/tof.sock" "$frames" >&2 & cp=$!
while kill -0 "$gp" 2>/dev/null && kill -0 "$cp" 2>/dev/null;do
 if ! kill -0 "$pp" 2>/dev/null && kill -0 "$cp" 2>/dev/null;then sleep .3; kill -0 "$cp" 2>/dev/null && exit 1; fi
 sleep .2
done
if ! kill -0 "$cp" 2>/dev/null;then wait "$cp";cp=''
else wait "$gp";gp='';kill "$cp";wait "$cp";cp='';fi
echo "RUN_FINISHED mode=$mode"
