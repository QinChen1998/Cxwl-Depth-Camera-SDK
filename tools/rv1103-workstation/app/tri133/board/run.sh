#!/bin/sh
set -eu
cd "$(dirname "$0")"
usage() {
 echo "sh run.sh [--continuous | --frames N] [--take-camera] [--tof-hz 15|30] [--tof-period-ms 33|34|66] [--tof-signal on|off] [--sync-mode phase|int|off] [--imu i2c|off] [--rgb-startup saved|verify|recalibrate] [--h265 (15 Hz only)]"
 echo "ToF: --tof-mode 0..13 OR --tof-resolution auto|8x8|16x16|32x32|48x32 --tof-accuracy standard|high|long-range|dual|long-range-dual (long-range variants: 8x8 only)"
}
if [ "$#" = 1 ] && [ "$1" = --help ];then usage;exit;fi
continuous=0
if [ "${1:-}" = --continuous ];then continuous=1;shift;fi
values=$(./bin/tri_config "$@") || { usage >&2;exit 2; }
set -- $values
[ "$#" = 14 ] || exit 2
export TRI_RESOLUTION=${12} TRI_SIGNAL=${13} TRI_STEP=${14}
export TRI_H265=${11}
frames=$1;take=$2
if [ "$continuous" = 1 ];then frames=0; echo "CONTINUOUS until stopped";fi
export TRI_HZ=$3 TRI_MODE=$4 TRI_IMU=$5 TRI_SYNC=$6 TRI_IQ=$7 TRI_PROFILE=$8 TRI_ACCURACY=$9 TRI_PERIOD=${10}
echo "PROFILE spi hz=$3 preset=$4 imu_i2c=$5 sync=$6 iq=$7 accuracy=$9 period_ms=$TRI_PERIOD h265=$TRI_H265 resolution=$TRI_RESOLUTION signal=$TRI_SIGNAL step=$TRI_STEP profile=$TRI_PROFILE"
test -L /sys/bus/i2c/devices/4-0030/driver
if pidof tri_imu tri_consumer tof_driver tof_sync_driver irq_driver preview_consumer algorithm_consumer >/dev/null; then echo "Sensor busy";exit 1;fi
[ ! -e /run/rv1103_rgb_tof_v1_3.lock ] || exit 1
umask 077
TRI_DIR=$(mktemp -d /tmp/tri.XXXXXX)
export TRI_DIR
export TRI_FIFO=$TRI_DIR/imu.pipe TRI_PHASE=$TRI_DIR/phase.pipe
test -n "$TRI_DIR"
launch_lock=/run/tri_middleware.lock
launch_owned=0
spi=0;camera=0;im='';cap=''
cleanup(){
 trap - EXIT
 trap '' HUP TERM INT PIPE
 set +e
 if [ -n "$cap" ];then kill "$cap" 2>/dev/null;wait "$cap";fi
 touch "$TRI_DIR/stop"
 if [ -n "$im" ];then wait "$im" || echo "IMU exit error" >&2;fi
 if [ "$spi" = 1 ];then rmdir /sys/kernel/config/device-tree/overlays/spi0m0 || echo "SPI restore error" >&2;fi
 if [ "$camera" = 1 ] && ! pidof rkipc >/dev/null;then
  setsid /oem/usr/bin/rkipc -a /oem/usr/share/iqfiles </dev/null >/dev/null 2>&1 &
  sleep 2
  pidof rkipc || echo "Camera restore error" >&2
 fi
 rm -f "$TRI_FIFO" "$TRI_PHASE"
 for n in reader ready stop data.fifo tof.sock ae.ready readback.json board.txt restore.txt pair.anchor pair.anchor.tmp;do rm -f "$TRI_DIR/$n";done
 rmdir "$TRI_DIR" || echo "Check $TRI_DIR"
 if [ "$launch_owned" = 1 ];then rmdir "$launch_lock" || echo "Lock restore error" >&2;fi
 echo TRI_STOPPED
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP PIPE
mkdir "$launch_lock" || { echo "Middleware already starting";exit 1; }
launch_owned=1
if pidof rkipc >/dev/null;then
 [ "$take" = 1 ] || { echo "rkipc busy, use --take-camera for standard service";exit 1; }
 # The BSP uses argv[0]=rkipc at boot and an absolute path on restoration.
 # Accept only the single OEM executable with exactly the known arguments.
 pid=$(pidof rkipc)
 case "$pid" in ''|*[!0-9]*|0|1) echo "Ambiguous camera process";exit 1;; esac
 birth=$(awk '{print $22}' "/proc/$pid/stat")
 case "$(tr '\000' ' ' <"/proc/$pid/cmdline")" in
  "rkipc -a /oem/usr/share/iqfiles "|"/oem/usr/bin/rkipc -a /oem/usr/share/iqfiles ") ;;
  *) echo "Unknown camera command";exit 1;;
 esac
 [ "$(tr -cd '\000' <"/proc/$pid/cmdline" | wc -c)" -eq 3 ] &&
  [ "$(readlink "/proc/$pid/exe")" = /oem/usr/bin/rkipc ] &&
  [ "$(pidof rkipc)" = "$pid" ] && [ -n "$birth" ] &&
  [ "$(awk '{print $22}' "/proc/$pid/stat")" = "$birth" ] ||
  { echo "Camera identity changed or unverified";exit 1; }
 kill -TERM "$pid";camera=1
 n=0;while pidof rkipc >/dev/null; do n=$((n+1));[ "$n" -lt 35 ] || exit 1;sleep 1;done
 sleep 1
fi
if [ "$TRI_IQ" != saved ];then sh calibrate.sh "$TRI_IQ";fi
if [ ! -c /dev/spidev0.0 ];then
 [ ! -e /sys/kernel/config/device-tree/overlays/spi0m0 ] || exit 1
 sh spi.sh
 spi=1
fi
mkfifo "$TRI_FIFO" "$TRI_PHASE"
exec 8<>"$TRI_FIFO"
exec 9<>"$TRI_PHASE"
if [ "$TRI_IMU" = 1 ];then
(while [ ! -e "$TRI_DIR/stop" ]; do echo READ;sleep .2;done;echo STOP;sleep .25) | sh imu.sh &
im=$!
n=0;while [ ! -e "$TRI_DIR/ready" ];do
 kill -0 "$im" || exit 1;n=$((n+1));[ "$n" -lt 100 ] || exit 1;sleep .1
done
fi
sh capture.sh "$frames" &
cap=$!
wait "$cap" || { cap='';exit 1; }
cap=''
touch "$TRI_DIR/stop"
[ -z "$im" ] || wait "$im"
im=''
