#!/bin/sh
set -eu
cd "$(dirname "$0")"
cc=${CC:-/opt/luckfox-pico-sdk/tools/linux/toolchain/arm-rockchip830-linux-uclibcgnueabihf/bin/arm-rockchip830-linux-uclibcgnueabihf-gcc}
cxx=${CXX:-${cc%gcc}g++}
sdk=${SDK_DROP:-sdk_drop}
ar=${AR:-${cc%gcc}ar}
headers=$sdk/rkmpi/include
for dep in "$headers/rk_mpi_sys.h" "$sdk/rkmpi/lib/librockit.so" "$sdk/rkmpi/lib/librga.so" "$sdk/mpp/lib/librockchip_mpp.so.0"; do
    if [ ! -f "$dep" ]; then
        echo "Missing $dep. Set SDK_DROP as described in docs/BUILD.md." >&2
        exit 1
    fi
done
if [ -n "${OUTPUT_BIN:-}" ]; then
    bin=$OUTPUT_BIN
    trial=$bin
else
    bin=board/bin
    trial=board/calibration
fi
mkdir -p "$bin" "$trial"
"$cxx" -std=c++14 -O2 -Wall -Wextra src/config.cpp -o "$bin/tri_config"
src=src/tof
"$cc" -std=gnu11 -O2 -Wall -DTMF8829_DIAG08 -DTMF_HOST_SIGNAL -I "$src" "$src/sync_driver_main.c" "$src/tmf8829_sync.c" "$src/tmf8829_driver.c" "$src/tmf8829_shim.c" "$src/tmf8829_frameparser.c" "$src/tmf8829_ipc.c" -lm -pthread -o "$bin/tof_sync_driver"
"$cc" -Wall -Wextra -O2 src/imu.c -o "$bin/tri_imu"
"$cc" -Wall -Wextra -O2 src/controller.c -lm -o "$bin/tri_control"
obj=$(mktemp -d)
trap 'rm -f "$obj"/*.o "$obj/libsensor_middleware.a"; rmdir "$obj"' EXIT
for unit in rkmpi_h265_stream sensor_middleware; do
    "$cxx" -std=c++14 -O2 -Wall -Wextra -mcpu=cortex-a7 -mfpu=neon-vfpv4 -mfloat-abi=hard \
        -Ialgorithm/include -I "$headers" -c "algorithm/src/$unit.cpp" -o "$obj/$unit.o"
done
"$ar" rcs "$obj/libsensor_middleware.a" "$obj/rkmpi_h265_stream.o" "$obj/sensor_middleware.o"
"$cc" -O2 -Wall -Wextra -c src/clock.c -o "$obj/clock.o"
"$cxx" -std=c++14 -O2 -Wall -Wextra -Ialgorithm/include src/tri.cpp "$obj/clock.o" "$obj/libsensor_middleware.a" "$sdk/rkmpi/lib/librockit.so" "$sdk/mpp/lib/librockchip_mpp.so.0" "$sdk/rkmpi/lib/librga.so" -ldl -pthread -lm -o "$bin/tri_consumer"

"$cxx" -std=c++14 -O2 -Wall -Wextra -Ialgorithm/include src/lsc/probe/raw.cpp -o "$bin/lsc_raw"
"$cxx" -std=c++14 -O2 -Wall -Wextra src/lsc/fit.cpp -o "$bin/lsc_fit"

# The trial uses a separate RKAIQ context to open the candidate IQ in /tmp.
# Keep the release probe's original adapter separate from the live encoder.
"$cxx" -std=c++14 -O2 -DSC3336_LSC_PROBE -Ialgorithm/include -I "$headers" \
    src/lsc/trial/probe.cpp src/lsc/trial/rkmpi_h265_stream.cpp \
    "$sdk/rkmpi/lib/librockit.so" "$sdk/mpp/lib/librockchip_mpp.so.0" \
    "$sdk/rkmpi/lib/librga.so" -ldl -pthread -o "$trial/lsc_probe"
