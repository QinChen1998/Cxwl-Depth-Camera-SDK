#!/bin/sh
# Build the workstation copy. Keep the upstream synchronization code intact.
set -eu
cd "$(dirname "$0")"
mw=${MW_DIR:?Set MW_DIR to the RV1103 V1.3.3 middleware source directory at 789d44a}
cmp include/tri_config.hpp "$mw/include/tri_config.hpp"
target=$PWD/board/bin/tri_consumer
cd "$mw"
cc=${CC:-/opt/luckfox-pico-sdk/tools/linux/toolchain/arm-rockchip830-linux-uclibcgnueabihf/bin/arm-rockchip830-linux-uclibcgnueabihf-gcc}
cxx=${CXX:-${cc%gcc}g++}
obj=$(mktemp -d)
trap 'rm -f "$obj/tri.cpp" "$obj/clock.o" "$obj/sensor_middleware.o" "$obj/rkmpi_h265_stream.o"; rmdir "$obj"' EXIT
test "$(grep -Fc 'while (seen < wanted && !quit && !failed)' src/tri.cpp)" = 1
sed 's/while (seen < wanted \&\&/while ((!wanted || seen < wanted) \&\&/' src/tri.cpp > "$obj/tri.cpp"
grep -Fq 'while ((!wanted || seen < wanted) && !quit && !failed)' "$obj/tri.cpp"
for unit in rkmpi_h265_stream sensor_middleware; do
    "$cxx" -std=c++14 -O2 -Wall -Wextra -mcpu=cortex-a7 -mfpu=neon-vfpv4 -mfloat-abi=hard \
        -Ialgorithm/include -Isdk_drop/rkmpi/include -c "algorithm/src/$unit.cpp" -o "$obj/$unit.o"
done
"$cc" -O2 -Wall -Wextra -c src/clock.c -o "$obj/clock.o"
"$cxx" -std=c++14 -O2 -Wall -Wextra -Isrc -Ialgorithm/include "$obj/tri.cpp" "$obj"/*.o \
    sdk_drop/rkmpi/lib/librockit.so sdk_drop/mpp/lib/librockchip_mpp.so.0 sdk_drop/rkmpi/lib/librga.so \
    -ldl -pthread -lm -o "$target"
