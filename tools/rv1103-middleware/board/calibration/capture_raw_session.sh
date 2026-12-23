#!/bin/sh
# Direct CIF Bayer capture using the formal acquisition and control locks.
set -eu

token=$1
serial=$2
boot=$3
root=$PWD/bin
owner=/run/r144_fusion_20260923
control=/run/r144_depth/control.lock
[ -d /run/r144_depth ] || control=/run/sc3336_lsc_control.lock
sensor=/dev/v4l-subdev2
controls=exposure,analogue_gain,vertical_blanking,horizontal_flip,vertical_flip,test_pattern

fail() { echo "SESSION_ERROR $*" >&2; exit 1; }
boot_id() { cat /proc/sys/kernel/random/boot_id; }
start_of() { sed 's/.*) //' /proc/"$1"/stat 2>/dev/null | awk '{print $20}'; }
alive() {
    [ -n "$1" ] && [ -n "$2" ] && [ "$(start_of "$1")" = "$2" ] &&
        [ "$(sed 's/.*) //' /proc/"$1"/stat 2>/dev/null | cut -d' ' -f1)" != Z ]
}
status() {
    if [ -x /root/r144_depth/control.sh ]; then /root/r144_depth/control.sh status
    else echo '{"state":"stopped"}'; fi
}
sensor_read() {
    values=$(v4l2-ctl -d "$sensor" --get-ctrl="$controls") || return 1
    printf '%s\n' "$values" | awk -F ': *' 'NF==2 { split($2, v, " "); print $1 "=" v[1] }' | sort
}
sensor_value() { printf '%s\n' "$1" | awk -F '=' -v name="$2" '$1==name {print $2}'; }
capture_idle() {
    [ -z "$(pidof live tmf8829_ext rkipc sensor_fusion_service capture_bridge rgbtof_bridge dtof48 next_pipeline tof_driver algorithm_consumer raw_camera rgb_calibration spi_calibration live_iq live_raw_probe live_raw_ambient || true)" ] || return 1
    for dir in /proc/[0-9]*/fd; do
        for fd in "$dir"/*; do
            link=$(readlink "$fd" 2>/dev/null) || continue
            case "$link" in /dev/video[0-9]*|/dev/v4l-subdev[0-9]*|/dev/media[0-9]*|/dev/spidev*)
                echo "CAPTURE_FD_IN_USE $fd $link" >&2; return 1;;
            esac
        done
    done
}

case "$token" in ''|*[!a-f0-9]*) fail 'invalid session token';; esac
[ "$(tr -d '\000' < /proc/device-tree/serial-number)" = "$serial" ] || fail 'board identity differs'
[ "$(boot_id)" = "$boot" ] || fail 'boot differs'
[ "$(basename "$(readlink -f /sys/class/video4linux/v4l-subdev2/device)")" = 4-0030 ] || fail 'SC3336 adapter differs'
[ -c /dev/i2c-4 ] || fail 'SC3336 adapter is unavailable'
mkdir "$control" || fail 'control is busy'
have_owner=0
child=''
child_start=''
baseline_sensor=''
baseline_status=''
started=0

restore_sensor() {
    current=$(sensor_read) || return 1
    for name in vertical_blanking exposure analogue_gain horizontal_flip vertical_flip test_pattern; do
        want=$(sensor_value "$baseline_sensor" "$name")
        have=$(sensor_value "$current" "$name")
        case "$want" in ''|*[!0-9]*) return 1;; esac
        if [ "$want" != "$have" ]; then
            v4l2-ctl -d "$sensor" --set-ctrl="$name=$want" || return 1
            echo "SENSOR_RESTORED $name=$want"
        fi
    done
    final_sensor=$(sensor_read) || return 1
    printf 'FINAL_SENSOR\n%s\n' "$final_sensor"
    [ "$baseline_sensor" = "$final_sensor" ]
}

finish() {
    rc=$?
    trap - EXIT
    trap '' INT TERM HUP
    set +e
    if alive "$child" "$child_start"; then
        kill -TERM "$child"
        tick=0
        while alive "$child" "$child_start"; do
            tick=$((tick+1))
            [ "$tick" -lt 120 ] || { echo 'SESSION_CLEANUP_FAILED camera did not exit'; exit 1; }
            sleep .1
        done
    fi
    [ -z "$child" ] || wait "$child" 2>/dev/null
    if [ "$have_owner" = 1 ]; then
        if [ "$(boot_id)" != "$boot" ] || [ "$(cat "$owner/session.pid")" != "$$" ] ||
            [ "$(cat "$owner/session.starttime")" != "$born" ] ||
            [ "$(cat "$owner/session.boot_id")" != "$boot" ] ||
            [ "$(cat "$owner/session.generation")" != "stripe-$token" ]; then
            echo 'SESSION_CLEANUP_FAILED ownership changed'; exit 1
        fi
        if [ "$started" = 1 ]; then
            capture_idle && restore_sensor &&
                [ "$(status)" = "$baseline_status" ] || {
                echo 'SESSION_CLEANUP_FAILED baseline did not verify'; exit 1
            }
        fi
        rm "$owner/session.pid" "$owner/session.starttime" "$owner/session.boot_id" "$owner/session.generation" &&
            rmdir "$owner" || { echo 'SESSION_CLEANUP_FAILED capture lock remains'; exit 1; }
    fi
    rmdir "$control" || { echo 'SESSION_CLEANUP_FAILED control lock remains'; exit 1; }
    echo "SESSION_RELEASED rc=$rc"
    exit "$rc"
}
trap finish EXIT
trap 'exit 2' INT TERM HUP

baseline_status=$(status)
printf '%s\n' "$baseline_status" | grep -q '"state":"stopped"' || fail 'formal service is not stopped'
for fault in /run/r144_depth/fault /run/dtof_candidates/fault /run/dtof_tuner/fault \
             /run/rgbtof_spi_fault /run/rgbtof_calibration_v2/fault; do
    [ ! -e "$fault" ] || fail 'fault is active'
done
[ -z "$(find /run -maxdepth 3 \( -name fault -o -name fault.lock \) -print)" ] || fail 'fault marker is present'
capture_idle || fail 'capture is active'
baseline_sensor=$(sensor_read) || fail 'sensor controls unavailable'
for name in vertical_blanking exposure analogue_gain horizontal_flip vertical_flip test_pattern; do
    value=$(sensor_value "$baseline_sensor" "$name")
    case "$value" in ''|*[!0-9]*) fail "invalid value for $name";; esac
done
[ "$(sensor_value "$baseline_sensor" test_pattern)" = 0 ] || fail 'sensor test pattern is active'
printf 'BASELINE_STATUS\n%s\nBASELINE_SENSOR\n%s\n' "$baseline_status" "$baseline_sensor"
[ "$(sensor_value "$baseline_sensor" horizontal_flip)" = 0 ] &&
    [ "$(sensor_value "$baseline_sensor" vertical_flip)" = 0 ] || fail 'unexpected flipped sensor phase'
v4l2-ctl -d /dev/video0 --get-fmt-video

mkdir "$owner" || fail 'capture lock is held'
born=$(start_of $$)
printf '%s\n' "$$" > "$owner/session.pid"
printf '%s\n' "$born" > "$owner/session.starttime"
printf '%s\n' "$boot" > "$owner/session.boot_id"
printf 'stripe-%s\n' "$token" > "$owner/session.generation"
have_owner=1

for phase in d4 e48 e160 e480 e960 e1280 e160_repeat; do
    case "$phase" in
        d4) exposure=4; gain=128;;
        e48) exposure=48; gain=128;;
        e160) exposure=160; gain=128;;
        e480) exposure=480; gain=128;;
        e960) exposure=960; gain=128;;
        e1280) exposure=1280; gain=128;;
        e160_repeat) exposure=160; gain=128;;
    esac
    capture_idle || fail "another capture appeared before $phase"
    echo "PHASE_BEGIN $phase exposure=$exposure gain=$gain"
    started=1
    env AMBIENT_RAW_EXPOSURE="$exposure" AMBIENT_RAW_GAIN="$gain" "$root/lsc_raw" "$phase" &
    child=$!
    child_start=$(start_of "$child")
    if wait "$child"; then
        echo "PHASE_END $phase"
    else
        fail "camera failed in $phase"
    fi
    child=''
    child_start=''
done
