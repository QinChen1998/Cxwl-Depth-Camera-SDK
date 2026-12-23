"""One verified SSH connection per workstation operation. No remote SSH setup."""
from base64 import b64decode
from contextlib import closing, contextmanager
import logging
from pathlib import Path
import socket
import struct
from tempfile import TemporaryDirectory
import threading

from . import ssh_credentials as credentials
from .transport import deployed_host_record

try:
    import paramiko
except ImportError as exc:
    raise ImportError("缺少 SSH 组件，请重新解压完整交付包或按 README 安装 Paramiko。") from exc


# A forwarding refusal during sensor startup is expected. The UI reports persistent failures.
logging.getLogger(__name__).addHandler(logging.NullHandler())


class Cancelled(RuntimeError):
    """The operator dismissed the fingerprint or password dialog."""


def deployed_keys(host):
    """The first line is the last deployment. A host may have many keys of the same type."""
    path = deployed_host_record(host)
    try:
        # HostKeys.lookup() groups keys by algorithm and can hide a second Ed25519 board.
        # Only trust our exact three-field records, never keys bundled in a package.
        rows = path.read_text(encoding="ascii").splitlines()
        keys = {}
        for row in rows:
            address, algorithm, encoded = row.split()
            key = paramiko.PKey.from_type_string(algorithm, b64decode(encoded, validate=True))
            if (address != host.lower() or key.get_name() != algorithm or key.get_base64() != encoded):
                raise ValueError
            keys[encoded] = key
        if keys:
            return tuple(keys.values())
    except FileNotFoundError:
        return ()
    except (ValueError, TypeError, OSError, IndexError, struct.error,
            paramiko.SSHException, paramiko.UnknownKeyType):
        pass
    raise ValueError("本机的 SSH 指纹记录损坏或不匹配，请核对 IP 和本机部署记录。")


def _known_key(host):
    """Return the most recently deployed board for callers displaying a single key."""
    keys = deployed_keys(host)
    return keys[0] if keys else None


def _client_keys():
    # Do not scan unrelated keys (e.g. id_ed25519_github) or request key passphrases.
    for name in ("id_ed25519", "id_ecdsa", "id_rsa"):
        path = Path.home() / ".ssh" / name
        if path.is_file():
            try:
                yield paramiko.PKey.from_path(path)
            except (OSError, ValueError, TypeError, paramiko.SSHException, paramiko.UnknownKeyType):
                continue
    try:
        with closing(paramiko.Agent()) as agent:
            yield from agent.get_keys()
    except (OSError, paramiko.SSHException):
        return


def _submit_password(transport, password, *, interactive=False):
    try:
        if not interactive:
            transport.auth_password("root", password, fallback=False)
        else:
            # Interactive prompts can request a second factor. Do not retain or replay them.
            answered = False

            def answer(title, instructions, fields):
                nonlocal answered
                if not fields:
                    return []
                if answered or len(fields) != 1 or fields[0][1]:
                    return [""] * len(fields)
                answered = True
                return [password]

            transport.auth_interactive("root", answer)
        if not transport.is_authenticated():
            raise RuntimeError("开发板要求额外的登录验证，请联系管理员。")
    finally:
        password = None
        if transport.auth_handler is not None:
            transport.auth_handler.password = None
            transport.auth_handler.interactive_handler = None


def _password_login(transport, ask, host, host_key, methods, log):
    interactive = "password" not in methods
    can_save = credentials.SUPPORTED and not interactive
    kind = "password_once" if interactive else "password"
    saved = None
    if can_save:
        try:
            saved = credentials.read(host, host_key)
        except (OSError, ValueError):
            can_save, kind = False, "password_once"
            log("无法读取 Windows 凭据管理器，本次请手动登录，密码不会保存。")
    if saved:
        try:
            _submit_password(transport, saved)
            return "已保存密码"
        except paramiko.AuthenticationException as exc:
            # Timeouts, disconnects and policy changes must not erase a valid password.
            if not transport.is_active() or str(exc) != "Authentication failed.":
                raise
            try:
                credentials.forget(host, host_key)
            except OSError:
                log("无法清除旧密码，请在 Windows 凭据管理器中检查本板的记录。")
            kind = "password_rejected"
            log("这块板已保存的密码未通过认证，请重新输入。")
        finally:
            saved = None

    reply = ask(kind)
    # Callers supplying a plain string have not opted in to credential storage.
    if isinstance(reply, str):
        reply = credentials.PasswordReply(reply)
    if not isinstance(reply, credentials.PasswordReply) or not reply.value:
        raise Cancelled("已取消 SSH 登录。")
    try:
        _submit_password(transport, reply.value, interactive=interactive)
        if can_save and reply.remember:
            try:
                credentials.save(host, host_key, reply.value)
            except (OSError, ValueError):
                log("登录成功，但 Windows 未能保存密码。下次连接仍需手动输入。")
            else:
                log("本板密码已保存到当前 Windows 用户的凭据管理器。")
        return "密码"
    except paramiko.AuthenticationException:
        raise RuntimeError("root 登录被拒绝，请核对密码及板端登录策略。未自动重试。") from None
    finally:
        reply = None


def _authenticate(transport, ask, host, host_key, log):
    try:
        transport.auth_none("root")
    except paramiko.BadAuthenticationType as exc:
        methods = exc.allowed_types
    else:
        raise RuntimeError("目标板未要求身份认证，请先核对板卡的 SSH 登录策略。")

    if "publickey" in methods:
        seen = set()
        with closing(_client_keys()) as keys:
            for key in keys:
                if key.fingerprint in seen:
                    continue
                seen.add(key.fingerprint)
                try:
                    methods = transport.auth_publickey("root", key)
                except paramiko.BadAuthenticationType as exc:
                    methods = exc.allowed_types
                    break
                except paramiko.AuthenticationException:
                    if not transport.is_active():
                        raise RuntimeError("公钥登录期间连接中断，请核对开发板后重试。") from None
                    if len(seen) >= 3:
                        break
                    continue
                if transport.is_authenticated():
                    transport.auth_handler.private_key = None
                    return "公钥"
                break  # Partial success requires a second factor, not another key.

    if not {"password", "keyboard-interactive"}.intersection(methods):
        raise RuntimeError("公钥未获授权，开发板未提供密码登录。请联系管理员配置 root 登录权限。")
    return _password_login(transport, ask, host, host_key, methods, log)


def login(host, prompt, *, allow_new=False, report=None):
    """Check identity before any credentials. Only deployment may commit a pin."""
    known = deployed_keys(host)
    if not known and not allow_new:
        raise ValueError("该地址还没有部署记录，请先点击「一键部署并预览」。")
    sock = socket.create_connection((host, 22), timeout=5)
    transport = None
    try:
        if hasattr(socket, "SIO_KEEPALIVE_VALS"):
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 10000, 2000))
        transport = paramiko.Transport(sock)
        transport.set_log_channel(__name__)
        transport.banner_timeout = transport.auth_timeout = 8
        transport.start_client(timeout=10)
        key = transport.get_remote_server_key()

        def ask(kind):
            previous = known[0].fingerprint if known else None
            return prompt(kind, host, key.fingerprint, previous, key.get_name())

        def log(message):
            if report is not None:
                report("ssh_log", message)

        if key not in known:
            if not allow_new:
                raise ValueError("SSH 主机指纹已变化，已阻止连接。确认换板后请点击「一键部署并预览」。")
            if not ask("fingerprint"):
                raise Cancelled("已取消指纹确认，未登录开发板。")
        method = _authenticate(transport, ask, host, key, log)
        transport.set_keepalive(5)
        return BoardSession(host, key, method, transport)
    except BaseException:
        if transport is not None:
            transport.close()
        sock.close()
        raise


class BoardSession:
    def __init__(self, host, key, method, transport):
        self.host, self.key, self.method = host, key, method
        self.transport = transport
        self.port = None
        self.camera = None
        self.imu = None
        self.closing_app = None
        self.health = None

    def acquire_camera(self):
        if self.closing_app is not None and self.closing_app.is_set():
            raise Cancelled("工作台正在关闭，已取消采集。")
        if self.camera is not None and not self.camera.paused:
            with self.deadline(42):
                self.camera.acquire()
        if self.closing_app is not None and self.closing_app.is_set():
            raise Cancelled("工作台正在关闭，已取消采集。")

    def remember_deployment(self):
        record = deployed_host_record(self.host)
        record.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=record.parent) as temp:
            candidate = Path(temp) / "known_hosts"
            keys = [self.key] + [k for k in deployed_keys(self.host) if k != self.key]
            entries = "".join(f"{self.host.lower()} {key.get_name()} {key.get_base64()}\n" for key in keys)
            candidate.write_text(entries, encoding="ascii", newline="\n")
            candidate.replace(record)

    def release_camera(self):
        if self.camera is not None:
            camera, self.camera = self.camera, None
            try:
                camera.release()
            except (paramiko.SSHException, OSError, EOFError):
                if camera.requested:
                    camera.report("camera_warning", "rkipc 未确认恢复 · SSH 连接已中断，请核对相机服务。")

    def release_port(self):
        if self.port is not None:
            port, self.port = self.port, None
            port.release()

    def close(self):
        try:
            # The IMU overlay is set up before SPI. Release them in reverse order.
            try:
                self.release_port()
            finally:
                if self.imu is not None:
                    imu, self.imu = self.imu, None
                    imu.release()
        finally:
            try:
                self.release_camera()
            finally:
                self.transport.close()

    @contextmanager
    def deadline(self, seconds):
        # An SSH channel's I/O timeout does not cover waiting for an exec reply.
        expired = threading.Event()

        def expire():
            expired.set()
            self.transport.close()

        timer = threading.Timer(seconds, expire)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            if expired.is_set():
                raise TimeoutError("板端 SSH 操作超时，请核对网络和板端状态。")

    def command(self, remote):
        channel = self.transport.open_session(timeout=8)
        try:
            channel.set_combine_stderr(True)
            channel.exec_command(remote)
            return channel
        except BaseException:
            channel.close()
            raise

    def run(self, remote, data=b"", *, seconds=25, log=None):
        """Bounded upload and streaming output. The caller checks its completion marker."""
        with self.deadline(seconds), self.command(remote) as channel:
            channel.settimeout(seconds)
            try:
                if data:
                    channel.sendall(data)
                channel.shutdown_write()
            except OSError:
                # Early board checks can close stdin before the upload finishes.
                if not channel.closed and not channel.exit_status_ready():
                    raise
            lines = []
            with channel.makefile("rb") as stream:
                for raw in stream:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line:
                        if log:
                            log(line)
                        else:
                            lines.append(line)
            return channel.recv_exit_status(), lines

    def open_stream(self, port):
        try:
            channel = self.transport.open_channel("direct-tcpip", ("127.0.0.1", port),
                                                  ("127.0.0.1", 0), timeout=5)
        except (paramiko.SSHException, EOFError) as exc:
            raise ConnectionError(f"板端端口 {port} 尚未就绪或 SSH 转发受限。") from exc
        channel.settimeout(3)
        return channel


def perform(action, host, config, prompt, report, closing_app, session=None, *,
            auto_port=True, auto_camera=True, modules=None):
    """Run on a worker. Only a live preview takes ownership of the session."""
    from .deploy import deploy_preview, remove_preview
    from .bus_port import prepare_port
    from .camera import inspect_camera
    from .rate_check import run_rate_check
    from .vision_health import RgbUnavailable, VisionHealth, check_camera_memory
    from .transport import WorkstationPreview, VISION, v11_modules

    try:
        parallel = action == "parallel_rate"
        if parallel:
            from . import parallel_rate
            if not modules:
                raise ValueError("请至少勾选一个模块。")
            config = dict(config or parallel_rate.CONFIG)
        selected = VISION if modules is None else v11_modules(modules, config)
        reuse = session is not None
        if session is None:
            session = login(host, prompt, allow_new=action in ("deploy", "verify"), report=report)
            report("ssh_log", f"{host} · SSH {session.method}登录成功 · {session.key.fingerprint}")
        elif action != "preview" or session.host != host:
            raise ValueError("已中止跨设备复用 SSH，请重新连接目标板。")
        if closing_app.is_set():
            raise Cancelled("工作台正在关闭。")
        if action == "verify":
            return f"root@{host} · {session.method}登录成功。已断开，未部署或启动采集。"
        if action == "imu_remove":
            from .imu import perform as perform_imu
            return perform_imu(session, action, config, report, closing_app)
        if action == "remove":
            return remove_preview(session)
        if action not in ("preview", "deploy", "rate", "parallel_rate"):
            raise ValueError("未知的上位机操作。")
        session.closing_app = closing_app
        if modules is not None:
            if not reuse or session.health is None:
                session.health = VisionHealth(report, auto_camera)
            # Changing ToF settings must not retry a failed camera.
            selected = selected.difference(session.health.failures)
            if not selected:
                raise RuntimeError("所选模块均未就绪，请先断开后重新连接。")
        if "rgb" in selected:
            try:
                inspect_camera(session, auto_camera, report, "preview" if parallel else action,
                               config["bus"], single_rgb="tof" not in selected)
            except RgbUnavailable as error:
                if session.health is None or action == "rate":
                    raise
                session.release_camera()
                selected = session.health.isolate("rgb", str(error), selected)
        if "imu" in selected and session.imu is None:
            from .imu import ImuStream
            session.imu = ImuStream()
            try:
                session.imu.begin(session, action == "deploy", report, closing_app, remember=not (selected & VISION))
            except RuntimeError as error:
                if (not parallel or not selected & VISION or closing_app.is_set()
                        or not session.imu.done.is_set() or not session.imu.safe_to_continue):
                    raise
                session.imu = None
                selected = session.health.isolate("imu", str(error), selected)
            else:
                report("imu_log", "IMU 已收到采样数据 · IIC3 已就绪。")
        elif "imu" in selected and session.imu.done.is_set():
            raise RuntimeError(session.imu.error or "IMU 已退出，请重新连接。")
        if closing_app.is_set():
            raise Cancelled("工作台正在关闭，已取消采集。")
        if "tof" in selected:
            prepare_port(session, config["bus"], auto_port, report)
        if closing_app.is_set():
            raise Cancelled("工作台正在关闭，已取消采集。")
        if action == "rate":
            return run_rate_check(session, config["bus"], lambda line: report("rate_check_log", line))
        if action == "deploy" and selected & VISION:
            report("ssh_log", "正在准备所选模块的预览文件…")
            deploy_preview(session, config["bus"], selected)
            report("ssh_log", "板端文件已部署并通过 SHA-256 校验，开发板指纹已保存到本机。")
        if closing_app.is_set():
            raise Cancelled("工作台正在关闭，未启动预览。")
        if "rgb" in selected:
            session.acquire_camera()
            if session.health is not None:
                try:
                    session.health.stamp = check_camera_memory(session, auto_camera, report)
                except RgbUnavailable as error:
                    selected = session.health.isolate("rgb", str(error), selected)
                    session.release_camera()
        if closing_app.is_set():
            raise Cancelled("工作台正在关闭，未启动预览。")
        preview = WorkstationPreview(session, config, selected)
        session = None
        return preview
    except paramiko.AuthenticationException:
        raise RuntimeError("SSH 认证失败，请检查 root 登录权限。") from None
    except (paramiko.SSHException, EOFError):
        raise RuntimeError("SSH 会话中断或握手失败，请核对 IP、网络及板端 SSH 服务。") from None
    finally:
        if session is not None:
            session.close()
