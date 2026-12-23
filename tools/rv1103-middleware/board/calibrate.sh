#!/bin/sh
# Runs only between releasing the default camera and starting the IMU lease.
set -eu
policy=$1
case "$policy" in verify|recalibrate) ;; *) exit 2;; esac
umask 077
[ -n "${TRI_DIR:-}" ] && [ -d "$TRI_DIR" ] || exit 2
lock=/run/rv1103_rgb_tof_v1_3.lock
name=sc3336_CMK-OT2119-PC1_30IRC-F16.json
live=/oem/usr/share/iqfiles/$name
factory=8c816c0f83c6d4d951d5d4335e9c63a0893cd4f99c501f3f3558bbbca9d2c94a
digest(){ sha256sum "$1" | awk '{print $1}'; }
serial=$(tr -d '\000' </proc/device-tree/serial-number)
boot=$(cat /proc/sys/kernel/random/boot_id)
token=$(tr -d '-' </proc/sys/kernel/random/uuid | cut -c1-16)
[ "$serial" != "" ] && [ "$boot" != "" ] && [ "${#token}" = 16 ] || exit 1
export TRI_LSC_DIR=/tmp/sc_lsc_admin.$token
dir=$TRI_LSC_DIR
mkdir "$lock"
owned=0
cleanup(){
 trap - EXIT INT TERM HUP
 if [ "$owned" = 1 ];then
  rm -f "$dir"/*.tiles "$dir/candidate.json" "$dir/iq/$name" "$dir/lsc_probe" "$dir/raw.log" "$dir/trial.log"
  [ ! -d "$dir/iq" ] || rmdir "$dir/iq"
  rmdir "$dir"
 fi
 rmdir "$lock"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
mkdir "$dir";owned=1
[ -f "$live" ] && [ ! -L "$live" ] || exit 1
original=$(digest "$live")
[ -n "$original" ] || exit 1
fallback(){
 [ "$(digest "$live")" = "$original" ] || exit 1
 echo "IQ_FALLBACK reason=$1 active=$original"
 exit 0
}
ref=/oem/sc3336-iq-backup/$name.factory
if [ ! -f "$ref" ];then ref=$live;fi
[ ! -L "$ref" ] && [ "$(digest "$ref")" = "$factory" ] || fallback unknown_factory
[ "$(df -k /tmp | awk 'END{print $4}')" -gt 5500 ] || fallback tmp_space
echo "IQ_BEGIN policy=$policy original=$original"
rc=0
sh calibration/capture_raw_session.sh "$token" "$serial" "$boot" >"$dir/raw.log" 2>&1 || rc=$?
cat "$dir/raw.log"
grep -q "^SESSION_RELEASED rc=$rc$" "$dir/raw.log" || exit 1
[ "$rc" = 0 ] || fallback capture
[ "$(grep -c '^SENSOR_REG chip=0xcc41 mirror_flip=0x00 ' "$dir/raw.log")" = 21 ] || fallback registers
rc=0
./bin/lsc_fit "$ref" "$live" "$dir/candidate.json" || rc=$?
[ "$rc" != 3 ] || fallback quality
[ "$rc" = 0 ] || fallback fit
updated=$(digest "$dir/candidate.json")
mkdir "$dir/iq"
cp calibration/lsc_probe "$dir/lsc_probe";chmod 700 "$dir/lsc_probe"
ln "$dir/candidate.json" "$dir/iq/$name"
rc=0
sh calibration/trial.sh "$dir" "$name" >"$dir/trial.log" 2>&1 || rc=$?
cat "$dir/trial.log"
grep -q '^IQ_TRIAL_RESTORED$' "$dir/trial.log" || exit 1
[ "$rc" = 0 ] && grep -q SC3336_TRIAL_FRAME_OK "$dir/trial.log" || fallback trial
if [ "$policy" = verify ];then
 [ "$(digest "$live")" = "$original" ] || exit 1
 echo "IQ_VERIFIED candidate=$updated active=$original"
 exit 0
fi
sh calibration/board_iq.sh install "$serial" "$boot" "$token" "$original" "$name" "$factory" "$updated"
[ "$(digest "$live")" = "$updated" ] || exit 1
echo "IQ_INSTALLED active=$updated"
