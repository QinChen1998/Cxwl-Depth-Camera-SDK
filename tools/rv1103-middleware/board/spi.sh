#!/bin/sh
# Runtime-only activation for the verified Luckfox BSP; no flash/reboot.
set -eu
root="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if [ -c /dev/spidev0.0 ]; then echo 'Test ports already enabled'; exit 0; fi
[ -f /usr/bin/luckfox-config ] || { echo 'luckfox-config missing; configure this BSP manually'; exit 1; }
command -v bash >/dev/null || { echo 'bash missing'; exit 1; }
work=$(mktemp -d "$TRI_DIR/ports.XXXXXX")
had_cfg=0
if [ -f /etc/luckfox.cfg ]; then cp /etc/luckfox.cfg "$work/luckfox.cfg"; had_cfg=1; fi
cleanup() {
 if [ "$had_cfg" = 1 ]; then cp "$work/luckfox.cfg" /etc/luckfox.cfg; else rm -f /etc/luckfox.cfg; fi
 rm -f "$work/functions.sh" "$work/luckfox.cfg" "$work/activation.log"
 rmdir "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Avoid invoking the interactive tail; this BSP separates it with a Run marker.
awk '/# --------------------------- Run /{found=1;exit} {print} END{if(!found)exit 1}' /usr/bin/luckfox-config >"$work/functions.sh"
grep -q 'function luckfox_spi_app' "$work/functions.sh"
bash -c '. "$1"; luckfox_config_init; luckfox_spi_app 1 0 0 1 1 10000000' sh "$work/functions.sh" >"$work/activation.log" 2>&1 || { cat "$work/activation.log"; exit 1; }
[ -c /dev/spidev0.0 ] || { cat "$work/activation.log"; echo 'Port activation failed'; exit 1; }
echo 'SPI0_M0 CS0/MISO is enabled for this boot'
