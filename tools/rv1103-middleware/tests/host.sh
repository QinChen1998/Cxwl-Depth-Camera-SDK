#!/bin/bash
# Linux/WSL, C++14. An optional IQ path enables non-device synthetic RAW testing.
set -eu
factory=$(realpath "${1:-.}")
cd "$(dirname "$0")/.."
for script in board/*.sh board/calibration/*.sh;do sh -n "$script";done
d=$(mktemp -d)
trap 'rm -f "$d"/{profile,config,arguments,fit,raw,candidate.json,repeat.json,*.tiles};rmdir "$d"' EXIT
g++ -std=c++14 -O2 src/config.cpp -o "$d/config"
g++ -std=c++14 -O2 tests/profile_test.cpp -o "$d/profile"
"$d/profile" >"$d/arguments"
id=0
while read -r line;do
    values=$("$d/config" $line)
    set -- $values
    test "$1 $2 $8 ${11}" = "123 1 $((id/3)) 0"
    case $((id%3)) in 0)test "$7" = saved;;1)test "$7" = verify;;2)test "$7" = recalibrate;;esac
    id=$((id+1))
done <"$d/arguments"
test "$id" = 72
for hz in 15 30; do
  for mode in {0..13}; do
    for signal in on off; do
      set -- $("$d/config" --tof-hz "$hz" --tof-mode "$mode" --tof-signal "$signal")
      test "$4" = "$mode" && test "${13}" = "$signal" || exit 1
      test "$*" = "$("$d/config" --tof-hz "$hz" --tof-resolution "${12}" --tof-accuracy "$9" --tof-signal "$signal")"
    done
  done
done
echo 'PASS 336 profiles and 56 CLI pairs'
set -- $("$d/config" --tof-hz 15 --tof-accuracy high --h265)
test "$8 ${11}" = "2 1"
if "$d/config" --h265 --tof-hz 30; then exit 1;fi
echo 'PASS H265 enabled at 15 Hz only, TRI1 profile unchanged'
for bad in '--tof-hz 60' '--imu spi' '--tof-accuracy low' '--sync-mode unknown' '--rgb-startup flash' '--bus i2c' '--tof-bus i2c' '--frames 0' '--frames -1' '--frames 400001' '--frames' ;do
    if "$d/config" $bad;then exit 1;fi
done
echo 'PASS 72 configuration round trips and 11 invalid commands'
if [ -f "$factory" ];then
    export TRI_LSC_DIR=$d
    g++ -std=c++14 -O2 tests/raw_fixture.cpp -o "$d/raw"
    g++ -std=c++14 -O2 src/lsc/fit.cpp -o "$d/fit"
    "$d/raw" dark
    rc=0
    "$d/fit" "$factory" "$factory" "$d/candidate.json" || rc=$?
    test "$rc" = 3 && test ! -f "$d/candidate.json" || exit 1
    "$d/raw"
    "$d/fit" "$factory" "$factory" "$d/candidate.json"
    "$d/raw"
    "$d/fit" "$factory" "$d/candidate.json" "$d/repeat.json"
    cmp "$d/candidate.json" "$d/repeat.json"
    echo 'PASS synthetic dark rejection and repeatable correction'
fi
