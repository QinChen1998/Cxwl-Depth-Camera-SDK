"""V1.3.3 ADB deployment receipts. No board I/O until an explicit deployment."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets


APP = re.compile(r"/tmp/tri_app\.[a-zA-Z0-9]{6}")
BOOT = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
OWNER = ".rv1103-owner"
MOUNT_CHECK = """awk -v d="$d" '$5==d || index($5,d"/")==1 {exit 1}' /proc/self/mountinfo"""
# Only these payload files can be removed. Do not recurse into unknown subtrees.
FILES = ("VERSION LICENSE LICENSE_DRIVER.txt calibrate.sh capture.sh i2c3.dtbo.txt "
         "imu.sh imu_uart.sh run.sh spi.sh bin/lsc_fit bin/lsc_raw bin/tof_sync_driver "
         "bin/tri_config bin/tri_consumer bin/tri_control bin/tri_imu "
         "calibration/board_iq.sh calibration/capture_raw_session.sh "
         "calibration/LICENSE.txt calibration/lsc_probe calibration/trial.sh")
IDLE = """test ! -e /run/tri_middleware.lock &&
test ! -e /run/rv1103_rgb_tof_v1_3.lock &&
test ! -e /run/rv1103_imu_workstation.lock &&
command -v pidof >/dev/null &&
! pidof tri_imu tri_consumer tri_control tof_driver tof_sync_driver irq_driver preview_consumer algorithm_consumer imu_fifo lsc_fit lsc_raw lsc_probe >/dev/null"""


class Deployment:
    def __init__(self, job):
        self.job = job
        self.root = job.directory.parent / ".deployments" / job.serial
        self.lock = None
        self.ticket = None
        self.path = ""
        self.report = {"status": "not_deployed", "previous": []}

    def acquire(self):
        # The OS releases this lock on process exit, including a forced window close.
        self.root.mkdir(parents=True, exist_ok=True)
        handle = (self.root / "session.lock").open("a+b")
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise RuntimeError("本机无法独占该板的部署记录，请检查其他工作台窗口") from exc
        self.lock = handle

    def close(self):
        if self.lock:
            self.lock.close()
            self.lock = None

    def identity(self):
        j = self.job
        if not BOOT.fullmatch(j.boot_id) or not re.fullmatch(r"[a-zA-Z0-9_-]+", j.serial):
            raise RuntimeError("板端身份格式错误")
        return (f'test "$(cat /proc/sys/kernel/random/boot_id)" = "{j.boot_id}" && '
                f"""test "$(awk '/^Serial/ {{print $NF}}' /proc/cpuinfo)" = "{j.serial}" """)

    def allocate(self):
        j = self.job
        path = j.shell(self.identity()+"&& mktemp -d /tmp/tri_app.XXXXXX")
        if not APP.fullmatch(path):
            raise RuntimeError("临时目录校验失败")
        self.path = j.remote = path
        self.report.update(path=path, status="pending")
        self.ticket, digest = self._mark(path)
        j.log(f"临时部署 {path}")
        return path, digest

    def _mark(self, path):
        if not APP.fullmatch(path):
            raise RuntimeError("未识别的部署目录")
        j = self.job
        token = secrets.token_hex(16)
        suffix = path.rsplit(".",1)[1]
        ticket = self.root / f"{j.boot_id}.{suffix}.{token}.pending"
        # Write ahead of the first upload. The token must also be present on the board.
        ticket.touch(exist_ok=False)
        marker = f"tri133-{j.serial}-{j.boot_id}-{token}"
        reply = j.shell(self.identity()+f"""&&
d={path} && test -d "$d" && test ! -L "$d" && cd "$d" &&
test "$(pwd -P)" = "$d" && {MOUNT_CHECK} && test ! -e {OWNER} && test ! -L {OWNER} &&
(umask 077; set -C; echo {marker} > {OWNER}) &&
test "$(cat {OWNER})" = "{marker}" && echo OWNED""")
        if reply != "OWNED":
            raise RuntimeError("无法核对部署目录标记，未上传程序")
        return ticket, hashlib.sha256((marker+"\n").encode("ascii")).hexdigest()

    def _record(self, path, status, detail, previous):
        item = dict(path=path, status=status, detail=detail)
        if previous:
            self.report["previous"].append(item)
        else:
            self.report.update(item)
        prefix = "上轮残留" if previous else "板端部署"
        self.job.log(f"{prefix} · {detail} · {path}")

    def unconfirmed(self, reason):
        if self.path and self.report["status"]=="pending":
            self._record(self.path,"unconfirmed","删除未确认 · "+reason,False)

    def _verify(self, path):
        # A separate ADB call must positively identify the boot and report absence.
        # Old Rockchip adbd may return process status 0 even if a shell command fails.
        reply = self.job.shell(self.identity()+f"""&& test -d /tmp && test -x /tmp || exit 1
if [ -e {path} ] || [ -L {path} ]; then echo PRESENT; else echo ABSENT; fi""")
        if reply not in ("PRESENT","ABSENT"):
            raise RuntimeError("目录回读无有效应答")
        return reply

    def _delete(self, path, token, require_camera):
        j = self.job
        if not APP.fullmatch(path) or not re.fullmatch("[0-9a-f]{32}",token):
            raise RuntimeError("部署路径或标记格式不符")
        camera = "pidof rkipc >/dev/null" if require_camera else "true"
        marker = f"tri133-{j.serial}-{j.boot_id}-{token}"
        # Never follow a substituted directory, delete a lock, or remove a mount.
        # Work relative to the checked directory so renaming it cannot redirect rm.
        return j.shell(self.identity()+f"""&& test -x /tmp || exit 1
d={path}
if [ -L "$d" ]; then echo UNSAFE; exit; fi
if [ ! -e "$d" ]; then echo GONE; exit; fi
{IDLE} && {camera} || {{ echo BUSY; exit; }}
test -d "$d" && cd "$d" && test "$(pwd -P)" = "$d" &&
test ! -L {OWNER} && test -f {OWNER} && test "$(cat {OWNER})" = "{marker}" &&
test ! -L bin && test ! -L calibration &&
{MOUNT_CHECK} ||
{{ echo UNSAFE; exit; }}
rm -f {FILES} || {{ echo LEFT; exit; }}
for n in bin calibration; do
    if [ -d "$n" ]; then rmdir "$n" 2>/dev/null || {{ echo EXTRA; exit; }}; fi
done
# Keep the marker until all other entries are gone, even after a partial removal.
for file in ./* ./.[!.]* ./..?*; do
    [ "$file" = "./{OWNER}" ] && continue
    if [ -e "$file" ] || [ -L "$file" ]; then echo EXTRA; exit; fi
done
rm -f {OWNER} || {{ echo LEFT; exit; }}
if rmdir "$d"; then
    echo REMOVED
else
    (umask 077; set -C; echo {marker} > {OWNER})
    echo LEFT
fi""")

    def remove(self, ticket, previous=False):
        parts = ticket.name.split(".")
        if len(parts)!=4 or ticket.is_symlink() or not ticket.is_file():
            raise RuntimeError("待清理记录格式错误，未删除")
        boot,suffix,token,_ = parts
        path = "/tmp/tri_app."+suffix
        if not (BOOT.fullmatch(boot) and APP.fullmatch(path) and re.fullmatch("[0-9a-f]{32}",token)):
            raise RuntimeError("待清理记录格式错误，未删除")
        if not previous and path!=self.path:
            raise RuntimeError("本轮目录与记录不一致")
        result = ""
        problem = ""
        try:
            if boot==self.job.boot_id:
                result = self._delete(path,token,not previous and self.job.had_camera)
            else:
                result = "REBOOT"
        except Exception as exc:
            problem = str(exc)
        try:
            state = self._verify(path)
        except Exception as exc:
            detail = f"删除未确认，等待下次部署重查 · {exc}"
            self._record(path,"unconfirmed",detail,previous)
            raise RuntimeError(f"{detail} · {path}") from exc
        if state=="ABSENT":
            detail = "文件删除成功，已回读确认目录不存在" if result=="REMOVED" else "已回读确认目录不存在，无残留"
            self._record(path,"verified_absent",detail,previous)
            try:
                ticket.unlink(missing_ok=True)
            except OSError as exc:
                self.job.log(f"本地待清理记录未移除，下次将再次确认 · {exc}")
            return
        reason = {"BUSY":"采集占用或相机未恢复","UNSAFE":"标记、路径或挂载检查未通过",
                  "LEFT":"文件删除不完整","EXTRA":"存在其他文件或目录未清空，已保留",
                  "REBOOT":"启动标识变化，禁止跨启动删除"}.get(result,problem or "删除后仍存在")
        self._record(path,"residual","删除未完成，目录仍存在 · "+reason,previous)
        if result in ("UNSAFE","REBOOT","EXTRA") and previous:
            # Do not touch unrelated content or a different deployment reusing this name.
            return
        raise RuntimeError(f"板端部署文件残留 · {path} · {reason}")

    def _legacy_logs(self, paths):
        """Only completed local sessions from this boot can identify an unmarked deployment."""
        proven = set()
        for log in self.job.directory.parent.glob("*/monitor.log"):
            if proven==paths:
                break
            try:
                result = log.with_name("result.json")
                if not result.is_file() or log.is_symlink() or result.is_symlink():
                    continue
                with log.open(encoding="utf-8") as f:
                    lines = f.read(8192).splitlines()
                if self.job.boot_id not in {line.strip() for line in lines}:
                    continue
                names = {m[1] for line in lines if
                         (m := re.fullmatch(r"\d\d:\d\d:\d\d 临时部署 (.+)",line))}
                if len(names)!=1 or not names.intersection(paths):
                    continue
                record = json.loads(result.read_text(encoding="utf-8"))
                if (isinstance(record,dict) and record.get("serial")==self.job.serial and
                        "deployment_cleanup" not in record and any("完整 board 部署校验通过" in s for s in lines)):
                    proven.update(names)
            except (OSError,ValueError):
                continue
        return proven

    def _legacy_matches(self, path):
        # A log alone or an identically named folder is insufficient. Verify the
        # entire payload, including the optional UART guard, before adopting it.
        root = Path(__file__).resolve().parent
        expected = {p.relative_to(root/"board").as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in (root/"board").rglob("*") if p.is_file()}
        reply = self.job.shell(self.identity()+f"""&&
d={path} && test ! -L "$d" && cd "$d" && test "$(pwd -P)" = "$d" &&
{MOUNT_CHECK} && {IDLE} && test ! -e {OWNER} && test ! -L {OWNER} &&
test -z "$(find . -type l -print)" || exit 1
find . -type f -exec sha256sum {{}} \\;
echo DIGESTS_DONE""")
        lines = [line.strip() for line in reply.splitlines() if line.strip()]
        if not lines or lines[-1]!="DIGESTS_DONE":
            return False
        actual = {}
        for line in lines[:-1]:
            match = re.fullmatch(r"([a-f0-9]{64})\s+\./([a-zA-Z0-9_./-]+)",line)
            if not match:
                return False
            actual[match[2]] = match[1]
        if "imu_uart.sh" in actual:
            guard = root.parent/"tools"/"iic_h265_preview"/"imu_uart.sh"
            expected[guard.name] = hashlib.sha256(guard.read_bytes()).hexdigest()
        return actual==expected

    def retry_pending(self):
        tickets = sorted(self.root.glob("*.pending"))
        if tickets:
            self.job.log(f"部署前检查 · 有 {len(tickets)} 条待清理记录")
        for ticket in tickets:
            self.remove(ticket,previous=True)
        # Enumerate only. Never pass a pattern to a deletion command.
        reply = self.job.shell(self.identity()+"""|| exit 1
for d in /tmp/tri_app.??????; do
    if [ -e "$d" ] || [ -L "$d" ]; then echo "$d"; fi
done
echo SCAN_DONE""")
        lines = [s.strip() for s in reply.splitlines() if s.strip()]
        if not lines or lines[-1]!="SCAN_DONE":
            raise RuntimeError("板端部署目录检查未确认，已暂停部署")
        paths = {s for s in lines[:-1] if APP.fullmatch(s)}
        paths.difference_update(item["path"] for item in self.report["previous"])
        if not paths:
            if not tickets:
                self.job.log("部署前检查 · 未发现部署目录残留")
            return
        known = self._legacy_logs(paths)
        for path in sorted(paths):
            if path in known and self._legacy_matches(path):
                ticket,_ = self._mark(path)
                self.remove(ticket,previous=True)
            else:
                self._record(path,"preserved","无法核实归属或文件内容，已保留",True)
