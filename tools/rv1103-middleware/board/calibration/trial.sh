#!/bin/sh
set -eu
dir=$1
name=$2
sensor=/dev/v4l-subdev2
control=/run/r144_depth/control.lock
[ -d /run/r144_depth ] || control=/run/sc3336_lsc_control.lock
mkdir "$control"
trap 'rmdir "$control"' EXIT
[ ! -e /run/r144_fusion_20260923 ]
if [ -x /root/r144_depth/control.sh ]; then
    /root/r144_depth/control.sh status | grep -q '"state":"stopped"'
fi
for f in /proc/[0-9]*/fd/*; do
    case "$(readlink "$f" || true)" in /dev/video[0-9]*|/dev/media[0-9]*|/dev/v4l-subdev[0-9]*|/dev/spidev*) exit 1;; esac
done
get_controls() {
    v4l2-ctl -d "$sensor" --get-ctrl=vertical_blanking,exposure,analogue_gain |
        awk -F ': *' 'NF==2 {split($2,a," ");gsub(/^ +/,"",$1); print $1 "=" a[1]}'
}
saved=$(get_controls)
[ "$(echo "$saved" | wc -l)" = 3 ]
child=
restore() {
    rc=$?
    trap - EXIT
    if [ -n "$child" ];then
        kill -KILL "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
    for key in vertical_blanking exposure analogue_gain; do
        setting=$(echo "$saved" | grep "^$key=")
        v4l2-ctl -d "$sensor" --set-ctrl="$setting" || exit 1
    done
    [ "$(get_controls)" = "$saved" ] || exit 1
    rmdir "$control"
    echo IQ_TRIAL_RESTORED
    exit "$rc"
}
trap restore EXIT
trap 'exit 2' HUP TERM INT
# This BSP does not include the timeout applet. Watch only our trial child.
LD_LIBRARY_PATH=/oem/usr/lib "$dir/lsc_probe" "$dir/iq" "$name" &
child=$!
ticks=0
while kill -0 "$child" 2>/dev/null;do
    ticks=$((ticks+1))
    [ "$ticks" -le 150 ] || { echo "IQ_TRIAL_TIMEOUT";exit 1; }
    sleep .1
done
rc=0
wait "$child" || rc=$?
child=
exit "$rc"
