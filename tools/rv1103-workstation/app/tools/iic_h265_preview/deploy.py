"""Install the packaged RV1103 preview and remember the SSH host used."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from .transport import BOARD_RUNTIME, HOST_APP_DIR, bus_check, deployed_host_record, ssh_options


PAYLOAD_FILES = ("start_ipc_parameters.sh", "run_ipc_parameters.sh", "bin/tof_driver",
                 "bin/preview_consumer", "LICENSE", "LICENSE_DRIVER.txt")


def build_payload():
    payload_dir = "tools/iic_h265_preview/payload"
    soc = HOST_APP_DIR / payload_dir
    if HOST_APP_DIR.name == "tmf8829_host" and not soc.is_dir():
        soc = HOST_APP_DIR.parent / "RV1103_IIC双路预览交付" / "app" / payload_dir
    files = {name: (soc / name).read_bytes() for name in PAYLOAD_FILES}
    manifest = "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in files.items()).encode("ascii")
    files["SHA256SUMS"] = manifest
    payload = BytesIO()
    with tarfile.open(fileobj=payload, mode="w", format=tarfile.USTAR_FORMAT) as stream:
        for name, data in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o700 if name.startswith("bin/") else 0o600
            stream.addfile(entry, BytesIO(data))
    return sha256(manifest).hexdigest(), payload.getvalue()


def deploy_preview(host, bus):
    version, payload = build_payload()
    remote = "set -eu; " + bus_check(bus) + f"""
base={BOARD_RUNTIME}
version={version}
if [ -d /run/rv1103_rgb_tof_v1_3.lock ] ||
   pidof rkipc tof_driver tof_sync_driver time_driver irq_driver algorithm_consumer preview_consumer >/dev/null; then
    echo 'RGB or ToF is already in use' >&2
    exit 1
fi
umask 077
mkdir -p "$base"
mkdir "$base/.deploy-lock" || {{ echo 'Another preview deployment is running' >&2; exit 1; }}
stage=''
cleanup() {{
    if [ -n "$stage" ]; then rm -rf "$stage"; fi
    rmdir "$base/.deploy-lock"
}}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
stage=$(mktemp -d "$base/.incoming.XXXXXX")
tar -xf - -C "$stage"
(cd "$stage" && sha256sum -c SHA256SUMS)
sh -n "$stage/start_ipc_parameters.sh"
sh -n "$stage/run_ipc_parameters.sh"
chmod u+x "$stage/bin/tof_driver" "$stage/bin/preview_consumer"
if [ -d "$base/$version" ]; then
    cmp "$stage/SHA256SUMS" "$base/$version/SHA256SUMS"
    (cd "$base/$version" && sha256sum -c SHA256SUMS)
else
    mv "$stage" "$base/$version"
    stage=''
fi
printf '%s\\n' "$version" > "$base/.deploy-lock/active-version"
mv -f "$base/.deploy-lock/active-version" "$base/active-version"
"""
    record = deployed_host_record(host)
    record.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=record.parent) as temp:
        candidate = Path(temp) / "known_hosts"
        command = ssh_options(host, enrollment_file=candidate) + ["--", f"root@{host}", remote]
        result = subprocess.run(command, input=payload, capture_output=True, timeout=25)
        if result.returncode:
            output = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
            raise RuntimeError(output or f"SSH 部署退出，状态 {result.returncode}")
        if not candidate.is_file() or not candidate.stat().st_size:
            raise RuntimeError("板端已完成部署，但 SSH 未记录主机密钥，无法确认后续预览连接。")
        candidate.replace(record)
    return version


def remove_preview(host):
    """Remove every version in this workstation's dedicated installation directory."""
    remote = "set -eu; " + f"""
base={BOARD_RUNTIME}
capture_lock=/run/rv1103_rgb_tof_v1_3.lock
[ ! -L "$base" ] || {{ echo '部署路径是符号链接，已取消删除' >&2; exit 1; }}
if [ ! -e "$base" ]; then echo ABSENT; exit 0; fi
mkdir "$capture_lock" || {{ echo '板端采集锁已占用，请先停止预览' >&2; exit 1; }}
trap 'rmdir "$capture_lock"' EXIT
trap 'exit 1' HUP INT TERM
if pidof tof_driver preview_consumer >/dev/null; then echo '板端预览程序仍在运行' >&2; exit 1; fi
cd -P "$base"
[ "$(pwd -P)" = "$base" ] || exit 1
mkdir .deploy-lock || {{ echo '有部署正在进行，请稍后重试' >&2; exit 1; }}
retired=''
cleanup() {{
    rmdir .deploy-lock 2>/dev/null || true
    if [ -n "$retired" ]; then rmdir "$retired" 2>/dev/null || true; fi
    rmdir "$capture_lock"
}}
trap cleanup EXIT
retired=$(mktemp -d "$base.removing.XXXXXX")
mv "$base" "$retired/installed"
rm -rf "$retired/installed"
echo REMOVED
"""
    result = subprocess.run(ssh_options(host) + ["--", f"root@{host}", remote],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=25)
    status = result.stdout.strip()
    if result.returncode or status not in (b"REMOVED", b"ABSENT"):
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(message or "未收到板端删除确认，请检查连接后重试。")
    return status == b"REMOVED"
