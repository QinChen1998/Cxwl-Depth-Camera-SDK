"""Run the selected bus's two paired-frame rate checks on the board."""
from hashlib import sha256
from pathlib import Path

from .camera import RECHECK
from .transport import BOARD_RUNTIME, BUS_DEVICES, HOST_APP_DIR


ARCHIVE = "rate_check_20261121.tar"
DIGEST = "7861bb15a5e5e17c04e2cbe8015bdeae2d962116be5ce28ceb8084a7c1fd3e5e"
REMOTE = f"""
set -eu
umask 077
base={BOARD_RUNTIME}
test -c "$device" || {{ echo "帧率校验缺少设备 $device"; exit 1; }}
test -L /sys/bus/i2c/devices/4-0030/driver || {{ echo '未识别到 SC3336 摄像头。'; exit 1; }}
{RECHECK}
lock=/run/rv1103_rgb_tof_v1_3.lock
mkdir "$lock" || {{ echo '采集设备正被占用，请先断开预览。'; exit 1; }}
trap 'rmdir "$lock"' EXIT
trap 'exit 1' HUP INT TERM
test -f "$base/active-version" || {{ echo '请先一键部署，然后断开预览。'; exit 1; }}
if [ -d "$base/.deploy-lock" ]; then
    echo "检测到部署锁 $base/.deploy-lock，请稍后重试。"
    exit 1
fi
dir="$base/rate-check-20261121"
mkdir -p "$dir"
cd -P "$dir"
[ "$(pwd -P)" = "$dir" ] || exit 1
cat > board_payload.tar
echo '{DIGEST}  board_payload.tar' | sha256sum -c -
tar xf board_payload.tar
rm board_payload.tar
if pids=$(pidof rkipc); then echo "rkipc 再次占用相机 (PID $pids)，取消校验。"; exit 1; fi
sh ./test_rgb_tof.sh 120 "$bus"
echo RATE_CHECK_COMPLETE
"""


def run_rate_check(session, bus, log):
    if bus not in BUS_DEVICES:
        raise ValueError("请选择 IIC 或 SPI 双路预览。")
    archive = Path(__file__).with_name(ARCHIVE)
    if HOST_APP_DIR.name == "tmf8829_host" and not archive.is_file():
        archive = HOST_APP_DIR.parent / "RV1103_IIC双路预览交付/app/tools/iic_h265_preview" / ARCHIVE
    data = archive.read_bytes()
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("帧率校验包的 SHA-256 不匹配，请重新解压交付包。")
    session.acquire_camera()
    if getattr(session, "health", None) is not None:
        from .vision_health import check_camera_memory
        check_camera_memory(session, session.health.auto_camera, session.health.report)
    remote = f"bus={bus}\ndevice={BUS_DEVICES[bus]}\n" + REMOTE
    complete = False

    def progress(line):
        nonlocal complete
        if line == "RATE_CHECK_COMPLETE":
            complete = True
        else:
            log(line)

    # The supplied runner has a 180 s watchdog for each profile.
    status, _ = session.run(remote, data, seconds=440, log=progress)
    if status or not complete:
        raise RuntimeError(f"校验未通过或未完成（SSH 退出码 {status}），请查看上面的板端日志。")
