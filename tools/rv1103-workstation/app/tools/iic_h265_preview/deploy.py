"""Install the packaged RV1103 preview and remember the SSH host used."""
from hashlib import sha256
from io import BytesIO
import tarfile

from .camera import RECHECK, TOF_RECHECK
from .transport import BOARD_RUNTIME, HOST_APP_DIR, VISION, bus_check


PAYLOAD_FILES = ("start_ipc_parameters.sh", "run_ipc_parameters.sh", "bin/tof_driver",
                 "bin/preview_consumer", "LICENSE", "LICENSE_DRIVER.txt")


def build_payload():
    payload_dir = "tools/iic_h265_preview/payload"
    soc = HOST_APP_DIR / payload_dir
    if HOST_APP_DIR.name == "tmf8829_host" and not soc.is_dir():
        soc = HOST_APP_DIR.parent / "RV1103_IIC双路预览交付" / "app" / payload_dir
    files = {name: (soc / name).read_bytes() for name in PAYLOAD_FILES}
    files["start_single.sh"] = (HOST_APP_DIR / "tools/iic_h265_preview/start_single.sh").read_bytes().replace(b"\r\n", b"\n")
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


def deploy_preview(session, bus, modules=VISION):
    version, payload = build_payload()
    if "rgb" in modules:
        session.acquire_camera()
    check = RECHECK if "rgb" in modules else TOF_RECHECK
    remote = "set -eu; " + (bus_check(bus) if "tof" in modules else "") + f"""
base={BOARD_RUNTIME}
version={version}
{check}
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
sh -n "$stage/start_single.sh"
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
echo "DEPLOYED $version"
"""
    status, lines = session.run(remote, payload)
    if status or not lines or lines[-1] != f"DEPLOYED {version}":
        raise RuntimeError("\n".join(lines[-3:]) or f"未收到板端部署确认，SSH 状态 {status}。")
    try:
        session.remember_deployment()
    except OSError as exc:
        raise RuntimeError("文件已部署，但 Windows 无法保存 SSH 指纹，请检查用户目录权限。") from exc
    return version


def remove_preview(session):
    """Remove every version in this workstation's dedicated installation directory."""
    remote = "set -eu; " + f"""
base={BOARD_RUNTIME}
capture_lock=/run/rv1103_rgb_tof_v1_3.lock
[ ! -L "$base" ] || {{ echo '部署路径是符号链接，已取消删除' >&2; exit 1; }}
if [ ! -e "$base" ]; then echo ABSENT; exit 0; fi
[ ! -e /run/rv1103_imu_workstation.lock ] || {{ echo 'IMU 正在使用，请先停止采集' >&2; exit 1; }}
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
    status, lines = session.run(remote)
    if status or not lines or lines[-1] not in ("REMOVED", "ABSENT"):
        raise RuntimeError("\n".join(lines[-3:]) or "未收到板端删除确认，请检查连接后重试。")
    return lines[-1] == "REMOVED"
