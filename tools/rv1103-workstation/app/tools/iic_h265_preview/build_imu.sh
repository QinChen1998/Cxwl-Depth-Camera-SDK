#!/bin/sh
# Build the one runtime resource used by the desktop deployer.
set -eu
cd "$(dirname "$0")"
cc=${CC:-/opt/luckfox-pico-sdk/tools/linux/toolchain/arm-rockchip830-linux-uclibcgnueabihf/bin/arm-rockchip830-linux-uclibcgnueabihf-gcc}
"$cc" -std=gnu99 -Wall -Wextra -Werror -O2 -mcpu=cortex-a7 -mfpu=neon-vfpv4 \
    -mfloat-abi=hard -s -o imu_fifo.arm imu_fifo.c -lrt
