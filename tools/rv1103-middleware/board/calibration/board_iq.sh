#!/bin/sh
# Called after validating factory, candidate and trial stream.
set -eu
action=$1
serial=$2
boot=$3
token=$4
expected=$5
name=$6
case "$name" in *[!A-Za-z0-9_.-]*) exit 1;; sc3336*.json) ;; *) exit 1;; esac
dir=/oem/usr/share/iqfiles
target=$dir/$name
bdir=/oem/sc3336-iq-backup
backup=$bdir/$name.factory
factory=$7
corrected=$8
for sha in "$expected" "$factory" "$corrected"; do
    case "$sha" in ''|*[!a-f0-9]*) exit 1;; esac
    [ "${#sha}" -eq 64 ] || exit 1
done
control=/run/r144_depth/control.lock
[ -d /run/r144_depth ] || control=/run/sc3336_lsc_control.lock
die() { echo "IQ_ERROR $*" >&2; exit 1; }
digest() { sha256sum "$1" | awk '{print $1}'; }
meta() { ls -ldn "$1" | awk '{print $1,$3,$4}'; }
case "$action" in install|rollback) ;; *) die 'unknown action';; esac
case "$token" in ''|*[!a-f0-9]*) die 'bad token';; esac
[ "${#token}" -eq 16 ] || die 'bad token length'
ram=/tmp/sc_lsc_admin.$token
stage=$dir/.sc3336-lsc.$token
btmp=$bdir/.factory.$token
[ "$(readlink -f "$ram")" = "$ram" ] && [ -d "$ram" ] || die 'unexpected staging directory'
[ "$(id -u)" = 0 ] || die 'requires board root'
[ "$(tr -d '\000' </proc/device-tree/serial-number)" = "$serial" ] &&
    [ "$(cat /proc/sys/kernel/random/boot_id)" = "$boot" ] || die 'device identity changed'
grep -qi sc3336 /sys/class/video4linux/v4l-subdev2/name || die 'SC3336 unavailable'
[ -f "$target" ] && [ ! -L "$target" ] && [ "$(readlink -f /etc/iqfiles/"$name")" = "$target" ] || die 'default IQ layout differs'
awk '$2=="/oem" && $3=="ubifs" && $4 ~ /^rw,/ {ok=1} END {exit !ok}' /proc/mounts || die 'OEM is not writable UBIFS'
[ ! -e "$stage" ] && [ ! -L "$stage" ] && [ ! -e "$btmp" ] && [ ! -L "$btmp" ] || die 'staging name in use'
mkdir "$control" || die 'control is already owned'
finish() {
    rc=$?
    trap - EXIT
    rm -f "$stage" "$btmp"
    rmdir "$control" || exit 1
    exit "$rc"
}
trap finish EXIT
trap 'exit 2' INT TERM HUP
service_state='{"state":"stopped"}'
if [ -x /root/r144_depth/control.sh ]; then
    service_state=$(/root/r144_depth/control.sh status) || die 'service status unavailable'
fi
case "$service_state" in *'"state":"stopped"'*) ;; *) die 'service active';; esac
[ ! -e /run/r144_fusion_20260923 ] || die 'capture owner present'
[ -z "$(find /run -maxdepth 3 \( -name fault -o -name fault.lock \) -print)" ] || die 'a fault is active'
[ -z "$(pidof rkipc live live_iq live_raw_probe tmf8829_ext sensor_fusion_service capture_bridge rgbtof_bridge raw_camera || true)" ] || die 'capture process present'
for d in /proc/[0-9]*/fd; do
    for fd in "$d"/*; do
        link=$(readlink "$fd" 2>/dev/null) || continue
        case "$link" in /dev/video[0-9]*|/dev/v4l-subdev[0-9]*|/dev/media[0-9]*|/dev/spidev*) die 'sensor or camera descriptor in use';; esac
    done
done
current=$(digest "$target")
[ "$current" = "$expected" ] || die 'live IQ changed since the startup check'
if [ -e "$bdir" ] || [ -L "$bdir" ]; then
    [ -d "$bdir" ] && [ ! -L "$bdir" ] && [ "$(readlink -f "$bdir")" = "$bdir" ] || die 'unexpected backup directory'
fi
if [ -e "$backup" ] || [ -L "$backup" ]; then
    [ -f "$backup" ] && [ ! -L "$backup" ] && [ "$(digest "$backup")" = "$factory" ] || die 'factory backup differs'
else
    [ "$current" = "$factory" ] || die 'original changed before first backup'
fi
perm=$(meta "$target")
free=$(df -k /oem | awk 'END {print $4}')
if [ "$action" = install ]; then
    [ "$(digest "$ram/candidate.json")" = "$corrected" ] || die 'candidate upload differs'
    if [ "$current" = "$corrected" ] && [ -f "$backup" ]; then
        echo IQ_ALREADY_INSTALLED
        exit 0
    fi
    orig_bytes=$(wc -c < "$target")
    new_bytes=$(wc -c < "$ram/candidate.json")
    peak=$orig_bytes
    [ "$new_bytes" -le "$peak" ] || peak=$new_bytes
    if [ ! -f "$backup" ]; then peak=$((peak+orig_bytes)); fi
    [ $((free*1024)) -gt "$peak" ] || die 'insufficient space for backup and staging'
    if [ ! -d "$bdir" ]; then (umask 077; mkdir "$bdir"); fi
    if [ ! -f "$backup" ]; then
        cp -p "$target" "$btmp"
        [ "$(digest "$btmp")" = "$factory" ] && [ "$(meta "$btmp")" = "$perm" ] || die 'backup verification failed'
        ln "$btmp" "$backup" || die 'backup name conflict'
        rm "$btmp"
        sync
    fi
    cp -p "$target" "$stage"
    cat "$ram/candidate.json" > "$stage"
    wanted=$corrected
else
    [ -f "$backup" ] && [ "$(digest "$backup")" = "$factory" ] || die 'no verified factory backup'
    if [ "$current" = "$factory" ]; then echo IQ_ALREADY_FACTORY; exit 0; fi
    [ $((free*1024)) -gt "$(wc -c < "$backup")" ] || die 'insufficient space for rollback staging'
    cp -p "$backup" "$stage"
    wanted=$factory
fi
[ "$(digest "$stage")" = "$wanted" ] && [ "$(meta "$stage")" = "$perm" ] || die 'staged IQ digest or file attributes differ'
[ "$(digest "$target")" = "$current" ] && [ "$(digest "$backup")" = "$factory" ] || die 'source changed'
sync
mv -f "$stage" "$target"
sync
[ "$(digest "$target")" = "$wanted" ] && [ "$(meta "$target")" = "$perm" ] && [ "$(digest "$backup")" = "$factory" ] || die 'installed IQ readback failed'
echo "IQ_APPLIED $wanted"
echo "FACTORY_BACKUP $factory"
df -k /oem
