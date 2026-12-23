# V1.1 RGB preflight, sent inline by the host after the OEM camera has exited.
# Only the fixed-address BSP's orphaned, one-shot USB DHCP client is eligible.
set -eu
export LC_ALL=C
fail() { echo "RGB ERROR $*"; exit 1; }
no_camera() {
    command -v pidof >/dev/null &&
        ! pidof rkipc preview_consumer tof_driver tof_sync_driver irq_driver algorithm_consumer middleware_test sensor_fusion_service >/dev/null 2>&1 &&
        [ ! -e /run/rv1103_rgb_tof_v1_3.lock ] && [ ! -e /run/rv1103_tof_mw.lock ]
}
listener() {
    cat /proc/net/tcp /proc/net/tcp6 2>/dev/null |
        awk '$2 ~ /:022[Aa]$/ && $4=="0A" {print $10}'
}
# Match the descriptor type as well as the inode. Duplicates refer to one buffer.
video_kib() {
    ls -l "$1/fd/" 2>/dev/null | awk '$NF=="/dmabuf:vmpi" {print $(NF-2)}' |
    while read -r fd; do
        case "$fd" in ""|*[!0-9]*) continue;; esac
        cat "$1/fdinfo/$fd" 2>/dev/null || :
    done | awk '$1=="ino:" {id=$2} $1=="size:" {bytes=$2}
        $1=="exp_name:" && $2=="rk-dma-heap-cma" && id && bytes && !seen[id]++ {size+=bytes}
        END {print int(size/1024)}'
}
owns_rtsp() {
    sock=$(listener)
    case "$sock" in ""|*[!0-9]*|0) return 1;; esac
    ls -l "$1/fd/" 2>/dev/null | awk -v id="$sock" '$NF=="socket:[" id "]" {found=1} END{exit !found}'
}
static_usb() {
    init=/etc/init.d/S99usb0config
    [ -r "$init" ] && [ -x "$init" ] || return 1
    # Match the verified script except for the configurable board address.
    sum=$(sed '/^TARGET_IP=/d' "$init" | sha256sum | awk '{print $1}')
    [ "$sum" = 141576e947d7ebdbd78dd0f29a18a6bdb172bc66b3908e0d3d6e0bc2bcbcf3dc ] || return 1
    [ "$(grep -c '^TARGET_IP=' "$init")" = 1 ] || return 1
    target=$(sed -n 's/^TARGET_IP="\([0-9.]*\)"$/\1/p' "$init")
    [ -n "$target" ] && [ "$(cat /sys/class/net/usb0/carrier)" = 1 ] &&
        pidof adbd >/dev/null 2>&1 || return 1
    ip4=$(ip -4 addr show dev usb0 | awk '$1=="inet" && /scope global/ && !/dynamic/ {split($2,a,"/");print a[1]}')
    if [ -n "${SSH_CONNECTION:-}" ]; then
        [ "$(printf '%s\n' "$SSH_CONNECTION" | awk '{print $3}')" = "$ip4" ] || return 1
    fi
    [ "$ip4" = "$target" ] && [ "$ip4" = "$server_ip" ]
}
matches() {
    [ "$(cat "$proc/comm")" = udhcpc ] && [ /sbin/udhcpc -ef "$proc/exe" ] &&
        [ "$(awk '$1=="Uid:"{print $2,$3}' "$proc/status")" = "0 0" ] &&
        [ "$(awk '{print $4,$22}' "$proc/stat")" = "1 $start" ] &&
        [ "$(tr '\000' ' ' < "$proc/cmdline")" = 'udhcpc -i usb0 -T 1 -A 0 -b -q ' ] &&
        [ "$(tr -cd '\000' < "$proc/cmdline" | wc -c)" -eq 9 ]
}
no_camera || fail "RGB 或 ToF 已被占用，请先停止原采集"
for pid in $(pidof udhcpc 2>/dev/null || :); do
    case "$pid" in ""|*[!0-9]*|0|1) continue;; esac
    proc=/proc/$pid
    [ -r "$proc/stat" ] || continue
    start=$(awk '{print $22}' "$proc/stat") || continue
    kb=$(video_kib "$proc")
    [ "$kb" -gt 0 ] || continue
    echo "RGB HELD $pid $kb"
    [ "$allow_cleanup" = 1 ] && [ -d /run/tmf8829_workstation_camera.lock ] &&
        tr '\000' '\n' < /proc/device-tree/compatible | grep -Fxq 'rockchip,rv1103' &&
        [ "$(pidof udhcpc)" = "$pid" ] && matches && static_usb && owns_rtsp "$proc" ||
        fail "udhcpc (PID $pid) 持有视频缓冲，未满足固定 USB 网口的清理条件，已保留进程"
    no_camera && static_usb && [ "$(pidof udhcpc)" = "$pid" ] && [ "$(video_kib "$proc")" = "$kb" ] && owns_rtsp "$proc" && matches ||
        fail "相机或网络进程状态变化，未释放旧缓冲"
    kill -TERM "$pid" || fail "无法释放 udhcpc (PID $pid) 的遗留视频缓冲"
    n=0
    while [ -e "$proc" ] && [ "$n" -lt 30 ]; do sleep .1; n=$((n+1)); done
    [ ! -e "$proc" ] && [ -z "$(listener)" ] && static_usb ||
        fail "未确认旧缓冲、554 端口或 USB 地址状态，请通过 ADB 核对"
    echo "RGB RELEASED $pid $kb"
done
cma=/proc/rk_cma/rk-dma-heap-cma
if [ -r "$cma" ]; then
    cat "$cma" || :
else
    awk '$1=="CmaTotal:" {print "Total:",$2,"KiB"} $1=="CmaAllocated:" {print "Used:",$2,"KiB"}' /proc/meminfo
fi
read -r stamp rest < /proc/uptime
echo "RGB CHECKED $stamp"
