"""Run the selected bus's two paired-frame rate checks on the board."""
from hashlib import sha256
from pathlib import Path
import subprocess
import threading

from .transport import BOARD_RUNTIME, BUS_DEVICES, HOST_APP_DIR, ssh_options


ARCHIVE = "rate_check_20261121.tar"
DIGEST = "7861bb15a5e5e17c04e2cbe8015bdeae2d962116be5ce28ceb8084a7c1fd3e5e"
REMOTE = f"""
set -eu
umask 077
base={BOARD_RUNTIME}
test -c "$device" || {{ echo "帧率校验缺少设备 $device"; exit 1; }}
test -L /sys/bus/i2c/devices/4-0030/driver || {{ echo '未识别到 SC3336 摄像头。'; exit 1; }}
lock=/run/rv1103_rgb_tof_v1_3.lock
mkdir "$lock" || {{ echo '采集设备正被占用，请先断开预览。'; exit 1; }}
trap 'rmdir "$lock"' EXIT
trap 'exit 1' HUP INT TERM
test -f "$base/active-version" || {{ echo '请先一键部署，然后断开预览。'; exit 1; }}
if [ -d "$base/.deploy-lock" ] || [ -d /run/rv1103_tof_mw.lock ] ||
   pidof rkipc tof_driver preview_consumer algorithm_consumer >/dev/null; then
    echo '部署、相机或 ToF 正在使用，请停止后重试。'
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
sh ./test_rgb_tof.sh 120 "$bus"
echo RATE_CHECK_COMPLETE
"""


def run_rate_check(host, bus, log):
    if bus not in BUS_DEVICES:
        raise ValueError("请选择 IIC 或 SPI 双路预览。")
    options = ssh_options(host)
    archive = Path(__file__).with_name(ARCHIVE)
    if HOST_APP_DIR.name == "tmf8829_host" and not archive.is_file():
        archive = HOST_APP_DIR.parent / "RV1103_IIC双路预览交付/app/tools/iic_h265_preview" / ARCHIVE
    with archive.open("rb") as source:
        if sha256(source.read()).hexdigest() != DIGEST:
            raise ValueError("帧率校验包的 SHA-256 不匹配，请重新解压交付包。")
        source.seek(0)
        remote = f"bus={bus}\ndevice={BUS_DEVICES[bus]}\n" + REMOTE
        command = options + ["--", f"root@{host}", remote]
        with subprocess.Popen(command, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", errors="replace") as process:
            # The supplied runner has a 180 s watchdog for each profile.
            timeout = threading.Timer(440, process.kill)
            timeout.start()
            complete = False
            try:
                for line in process.stdout:
                    line = line.strip()
                    if line == "RATE_CHECK_COMPLETE":
                        complete = True
                    elif line:
                        log(line)
                status = process.wait()
            finally:
                timeout.cancel()
            if status or not complete:
                raise RuntimeError(f"校验未通过或未完成（SSH 退出码 {status}），请查看上面的板端日志。")
