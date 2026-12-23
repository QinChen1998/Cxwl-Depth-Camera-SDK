"""Temporarily borrow a standalone OEM rkipc for an authenticated preview.

The SSH shell keeps its original arguments in memory. An outstanding read holds
ownership across parameter changes. EOF, including an SSH disconnect, starts
cleanup without requiring a second login or installing any board scripts.
"""
from contextlib import suppress
import re

from .vision_health import RgbUnavailable


# Also run just before a deployment, launch or rate check to catch late owners.
# Use pidof on exact program names. Never match the SSH command line itself.
OWNERS = r"""
capture_owners() {
    set -- tof_driver tof_sync_driver time_driver irq_driver algorithm_consumer preview_consumer \
           middleware_test sensor_fusion_service tmf8829_ext rgb_bridge capture_bridge rgbtof_bridge \
           camera_rtsp_monitor live "$@"
    # Keep the no-owner case to a single process-table scan on small boards.
    if pidof "$@" >/dev/null 2>&1; then
        for name do
            if ids=$(pidof "$name" 2>/dev/null); then
                echo "$name (PID $ids)"
            fi
        done
    fi
    for lock in /run/rv1103_rgb_tof_v1_3.lock /run/rv1103_tof_mw.lock; do
        if [ -e "$lock" ]; then echo "采集锁 $lock"; fi
    done
}
"""

RECHECK = OWNERS + r"""
owners=$(capture_owners rkipc | tr '\n' ' ')
[ -z "$owners" ] || { echo "RGB / ToF 仍被占用 · $owners" >&2; exit 1; }
"""

# A standalone ToF measurement does not borrow the camera or stop rkipc.
TOF_RECHECK = r"""
if pidof tof_driver tof_sync_driver irq_driver preview_consumer >/dev/null ||
   [ -e /run/rv1103_rgb_tof_v1_3.lock ] || [ -e /run/rv1103_tof_mw.lock ]; then
    echo "ToF 已被占用，请先停止原采集。" >&2; exit 1
fi
"""

_PROBE_INIT = OWNERS + r"""
set -eu
fail() { echo "CAMERA ERROR $*"; exit 1; }
command -v pidof >/dev/null || fail "固件缺少 pidof，无法确认采集进程。"
guard=/run/tmf8829_workstation_camera.lock
"""

_PROBE = r"""
other=$(capture_owners | tr '\n' ' ')
pids=$(pidof rkipc 2>/dev/null || :)
[ -z "$pids" ] || echo "CAMERA OWNER $pids"
[ -z "$other" ] || fail "RGB / ToF 被占用 · $other · 请先停止对应采集。"
[ ! -e "$guard" ] || fail "其他工作台正在接管或恢复相机 · $guard"
[ ! -d "$base/.deploy-lock" ] || fail "检测到部署锁 $base/.deploy-lock，请检查其他部署。"
if [ -z "$pids" ]; then echo "CAMERA FREE"; exit 0; fi
[ "$allow" = 1 ] || fail "rkipc (PID $pids) 占用相机，未勾选临时接管。"
"""

_TAKEOVER = r"""
case "$pids" in *[!0-9]*|0|1) fail "存在多个或无法确认的 rkipc (PID $pids)，未接管。";; esac
pid=$pids
proc=/proc/$pid
if ! tr '\000' '\n' < /proc/device-tree/compatible 2>/dev/null | grep -qx 'rockchip,rv1103' &&
   [ "$(tr -d '\000' < /proc/device-tree/model 2>/dev/null)" != "Luckfox Pico Mini" ]; then
    fail "无法确认 RV1103 设备树，保留原 rkipc。"
fi
[ -L /sys/bus/i2c/devices/4-0030/driver ] || fail "未识别到 SC3336 摄像头驱动，保留原 rkipc。"
exe=$(readlink "$proc/exe" 2>/dev/null || :)
case "$exe" in
    /oem/usr/bin/rkipc|/usr/bin/rkipc|/usr/sbin/rkipc|/oem/usr/sbin/rkipc) ;;
    *) fail "无法确认 rkipc (PID $pid) 的程序路径，未接管。";;
esac
[ -x "$exe" ] && [ "$exe" -ef "$proc/exe" ] &&
    [ "$(awk '$1=="Uid:"{print $2,$3}' "$proc/status")" = "0 0" ] ||
    fail "无法按原身份恢复 rkipc (PID $pid)，未接管。"
start=$(awk '{print $22}' "$proc/stat")
cwd=$(readlink "$proc/cwd")
[ -n "$start" ] && [ -d "$cwd" ] && [ -r "$proc/environ" ] ||
    fail "无法读取 rkipc (PID $pid) 的启动信息。"
if tr '\000' '\n' < "$proc/environ" | grep -q '^LD_PRELOAD=.'; then
    fail "rkipc (PID $pid) 使用定制加载库，请先由原服务释放相机。"
fi
libs=$(tr '\000' '\n' < "$proc/environ" | sed -n 's/^LD_LIBRARY_PATH=//p')
# Split only on NUL, never evaluate arguments. Refuse an ambiguous conversion.
count=$(tr -cd '\000' < "$proc/cmdline" | wc -c)
oldifs=$IFS
IFS='
'
set -f
set -- $(tr '\000' '\n' < "$proc/cmdline")
IFS=$oldifs
set +f
[ "$#" -gt 0 ] && [ "$#" -eq "$count" ] && [ "$(wc -l < "$proc/cmdline")" -eq 0 ] ||
    fail "无法完整保存 rkipc (PID $pid) 的启动参数，未接管。"
shift
rtsp() {
    sockets=$(cat /proc/net/tcp /proc/net/tcp6 2>/dev/null |
        awk '$2 ~ /:022[Aa]$/ && $4=="0A" {print $10}')
    [ -n "$sockets" ] && ls -l "/proc/$1/fd" 2>/dev/null |
        awk -v ids="$sockets" 'BEGIN {n=split(ids,a)}
            {for(i=1;i<=n;i++) if ($NF=="socket:[" a[i] "]") ok=1} END {exit !ok}'
}
was_rtsp=0
if rtsp "$pid"; then was_rtsp=1; fi
# A leaked descriptor may be the only remaining owner of the old RTSP socket.
if [ "$was_rtsp" = 0 ]; then
    for client in $(pidof udhcpc 2>/dev/null || :); do
        if rtsp "$client"; then was_rtsp=1; break; fi
    done
fi
same_pid() {
    [ "$exe" -ef "$proc/exe" ] && [ "$(awk '{print $22}' "$proc/stat" 2>/dev/null)" = "$start" ]
}
restore() {
    # Never launch a second instance or contend with another capture process.
    n=0
    while same_pid && [ "$n" -lt 4 ]; do sleep 1; n=$((n+1)); done
    if same_pid; then echo "CAMERA WARN 原进程 PID $pid 尚未退出，请核对相机状态。"; return; fi
    n=0
    while :; do
        other=$(capture_owners | tr '\n' ' ')
        [ -n "$other" ] && [ "$n" -lt 15 ] || break
        sleep 1
        n=$((n+1))
    done
    [ -z "$other" ] || { echo "CAMERA WARN 采集未释放 · $other · 未重启 rkipc。"; return; }
    current=$(pidof rkipc || :)
    if [ -z "$current" ]; then
        (
            # The cleanup shell ignores these signals. Do not pass that policy
            # on to the camera: a later session must be able to stop it.
            trap - TERM INT PIPE
            trap '' HUP
            cd "$cwd" || exit 1
            if [ -n "$libs" ]; then export LD_LIBRARY_PATH="$libs"; else unset LD_LIBRARY_PATH; fi
            exec "$exe" "$@"
        ) </dev/null >/dev/null 2>&1 &
        current=$!
    fi
    n=0
    while [ "$n" -lt 15 ]; do
        sleep 1
        n=$((n+1))
        if [ "$(pidof rkipc || :)" = "$current" ] && [ "$exe" -ef "/proc/$current/exe" ]; then
            if [ "$was_rtsp" = 0 ] || rtsp "$current"; then
                echo "CAMERA RESTORED $current $was_rtsp"
                return
            fi
        fi
    done
    if [ "$(pidof rkipc || :)" = "$current" ] && [ "$was_rtsp" = 1 ]; then
        echo "CAMERA WARN rkipc (PID $current) 已运行，15 秒内未确认 RTSP 554 恢复监听。"
    else
        echo "CAMERA WARN 未确认原 rkipc 进程恢复，请检查相机服务。"
    fi
}
finish() {
    trap - EXIT
    trap '' HUP INT TERM PIPE
    set +e
    if [ "$requested" = 1 ]; then restore "$@"; fi
    rmdir "$guard" 2>/dev/null || echo "CAMERA WARN 临时相机锁未释放 · $guard"
}
echo "CAMERA READY $pid $was_rtsp"
IFS= read -r request || exit 0
[ "$request" = TAKE ] || exit 0
requested=0
mkdir "$guard" 2>/dev/null || { echo "CAMERA SKIPPED"; fail "其他工作台正在接管相机。"; }
trap 'finish "$@"' EXIT
trap 'exit 1' HUP INT TERM PIPE
other=$(capture_owners | tr '\n' ' ')
if [ -n "$other" ] || [ "$(pidof rkipc || :)" != "$pid" ] || ! same_pid; then
    echo "CAMERA SKIPPED"
    fail "相机占用状态已变化 · $other · 未发送停止信号，请重新连接。"
fi
requested=1
if ! kill -TERM "$pid"; then
    requested=0
    echo "CAMERA SKIPPED"
    fail "rkipc (PID $pid) 未接受停止请求。"
fi
n=0
while same_pid && [ "$n" -lt 30 ]; do sleep 1; n=$((n+1)); done
if same_pid; then
    fail "rkipc (PID $pid) 30 秒内未退出，未强制结束。"
fi
sleep 1
current=$(pidof rkipc || :)
[ -z "$current" ] || fail "rkipc 已被其他服务重新启动 (PID $current)，未重复接管。"
echo "CAMERA PAUSED"
IFS= read -r stop || :
"""


_SINGLE_CHECK = r"""
version=$(cat "$base/active-version" 2>/dev/null || :)
case "$version" in ""|*[!0-9a-f]*) version="";; esac
if [ -z "$version" ] || [ ! -r "$base/$version/start_single.sh" ]; then
    echo "CAMERA UNAVAILABLE 板端缺少单路 RGB 入口，请点「一键部署并预览」。原相机未中断。"
    exit 1
fi
"""


def camera_command(auto_camera, action, bus, *, single_rgb=False):
    from .transport import BOARD_RUNTIME

    command = f"base={BOARD_RUNTIME}\nallow={int(bool(auto_camera))}\n" + _PROBE_INIT
    if single_rgb and action == "preview":
        command += _SINGLE_CHECK
    command += _PROBE
    if not auto_camera:
        return command
    if action in ("rate", "preview"):
        command += 'if [ ! -r "$base/active-version" ]; then\n'
        if action == "preview" and bus == "i2c":
            command += "    [ -r /root/rv1103_v132_iic_h265_test/start_ipc_parameters.sh ] || "
        command += 'fail "请先一键部署，未中断原相机。"\nfi\n'
    return command + _TAKEOVER


class Camera:
    def __init__(self, channel, report):
        self.channel, self.report = channel, report
        self.stream = channel.makefile("rb")
        self.requested = self.paused = False
        self.pid = None

    def _lines(self):
        for raw in self.stream:
            line = raw.decode("utf-8", errors="replace").strip()
            if line == "CAMERA SKIPPED":
                self.requested = False
            elif line.startswith("CAMERA UNAVAILABLE "):
                raise RgbUnavailable(line.removeprefix("CAMERA UNAVAILABLE "))
            elif line.startswith("CAMERA ERROR "):
                raise RuntimeError(line.removeprefix("CAMERA ERROR "))
            else:
                yield line

    def inspect(self, auto_camera):
        self.channel.settimeout(8)
        for line in self._lines():
            if line == "CAMERA FREE":
                return False
            if match := re.fullmatch(r"CAMERA OWNER ([0-9 ]+)", line):
                self.report("camera_log", f"检测到相机进程 rkipc · PID {match[1]}")
            elif match := re.fullmatch(r"CAMERA READY ([0-9]+) ([01])", line):
                if not auto_camera:
                    raise RuntimeError("未勾选临时接管 rkipc，已取消。")
                self.pid = match[1]
                return True
        raise RuntimeError("无法核实 RGB / ToF 占用状态，请检查 SSH 和板端工具。")

    def acquire(self):
        if self.paused:
            return
        self.report("camera_log", f"正在临时停止 rkipc (PID {self.pid})，原视频将中断，最多等待 30 秒…")
        self.channel.settimeout(38)
        self.requested = True
        self.channel.sendall(b"TAKE\n")
        for line in self._lines():
            if line == "CAMERA PAUSED":
                self.paused = True
                self.report("camera_log", f"rkipc (PID {self.pid}) 已退出，相机可用于双路采集。")
                return
        raise RuntimeError("未确认 rkipc 释放相机，已取消采集。")

    def release(self):
        restored = False
        issues = []
        try:
            if self.requested:
                self.report("camera_log", "正在恢复原 rkipc，并检查原 RTSP 监听状态…")
            self.channel.settimeout(45 if self.requested else 2)
            if not self.channel.closed:
                self.channel.shutdown_write()
            for raw in self.stream:
                line = raw.decode("utf-8", errors="replace").strip()
                if match := re.fullmatch(r"CAMERA RESTORED ([0-9]+) ([01])", line):
                    restored = True
                    note = "RTSP 554 已恢复监听" if match[2] == "1" else "接管前未检测到 554 监听"
                    self.report("camera_log", f"rkipc 已恢复 · PID {match[1]} · {note}。")
                elif line.startswith("CAMERA WARN "):
                    issues.append(line.removeprefix("CAMERA WARN "))
        except (OSError, EOFError):
            pass
        finally:
            with suppress(OSError, EOFError):
                self.stream.close()
                self.channel.close()
        if self.requested and not restored and not issues:
            issues.append("SSH 未返回恢复结果，请核对相机服务。")
        if issues:
            label = "临时相机锁清理异常" if restored else "rkipc 未确认恢复"
            self.report("camera_warning", label + " · " + " · ".join(issues))


def inspect_camera(session, auto_camera, report, action, bus, *, single_rgb=False):
    if session.camera is not None:
        if session.camera.channel.closed or not session.camera.paused:
            raise RuntimeError("相机接管会话已中断，请先断开后重新连接。")
        return
    with session.deadline(15):
        camera = Camera(session.command(camera_command(auto_camera, action, bus, single_rgb=single_rgb)), report)
        session.camera = camera
        if not camera.inspect(auto_camera):
            session.camera = None
            camera.release()
