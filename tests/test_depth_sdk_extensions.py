"""Additive ABI tests against a real DLL, without connecting to hardware."""
import ctypes as c
import json
from pathlib import Path
import threading
import time
from test_depth_sdk_abi import Options, Point, write_registry


class ConnectOptions(c.Structure):
    _fields_ = [(n, c.c_uint32) for n in ('size', 'abi', 'mode', 'target')] + [
        ('check', c.c_uint64), ('policy', c.c_uint32),
        ('runtime', c.c_char_p), ('store', c.c_char_p), ('device', c.c_char_p)]


class Version(c.Structure):
    _fields_ = [(n, c.c_uint32) for n in ('size', 'abi', 'major', 'minor', 'patch')] + [
        ('version', c.c_char * 32), ('build', c.c_char * 64)]


class Error(c.Structure):
    _fields_ = [('size', c.c_uint32), ('code', c.c_int32), ('function', c.c_char * 96), ('message', c.c_char * 512)]


class Status(c.Structure):
    _fields_ = [(n, c.c_uint32) for n in ('size', 'state', 'error', 'mode', 'stage', 'busy', 'video', 'depth',
                                        'retaining', 'switching', 'estimate', 'files')] + [
        ('epoch', c.c_uint64), ('fps', c.c_double), ('device', c.c_char * 128), ('repair', c.c_char * 128)]


class Device(c.Structure):
    _fields_ = [('size', c.c_uint32), ('ready', c.c_uint32), ('device', c.c_char * 128),
                ('name', c.c_char * 256), ('serial', c.c_char * 128), ('calibration', c.c_char * 96)]


class Capabilities(c.Structure):
    _fields_ = [('size', c.c_uint32), ('count', c.c_uint32), ('modes', c.c_uint32 * 6)] + [
        (n, c.c_uint32) for n in ('dw', 'dh', 'df', 'vw', 'vh', 'vf', 'snr', 'valid', 'sync', 'sessions')]


def run_extensions(dll_path, work):
    dll = c.CDLL(str(dll_path))
    handle = c.c_void_p

    def bind(name, *args):
        f = getattr(dll, 'CxwlDepth_' + name)
        f.argtypes, f.restype = args, c.c_int32
        return f

    version = bind('GetVersionInfo', c.POINTER(Version))
    error = bind('GetLastError', c.POINTER(Error))
    caps = bind('GetCapabilities', c.POINTER(Capabilities))
    state = bind('GetSessionStatus', handle, c.POINTER(Status))
    device = bind('GetDeviceInfo', handle, c.POINTER(Device))
    connect = bind('ConnectWithOptions', c.POINTER(ConnectOptions), handle, handle, handle, c.POINTER(handle))
    open_sdk = bind('Open', c.POINTER(Options), c.POINTER(handle))
    close = bind('Close', handle)
    stop = bind('Stop', handle)
    wait = bind('WaitForEvent', handle, c.c_uint32, c.POINTER(c.c_uint32))
    subscribe = bind('SubscribeEx', handle, handle, handle, handle)
    logger = bind('SetLogCallback', c.c_uint32, handle, handle)
    logs = []

    @c.CFUNCTYPE(None, handle, c.c_uint32, c.c_char_p)
    def log(user, severity, message):
        # Logger reentrancy must return BUSY instead of deadlocking.
        logs.append((user, severity, message, version(c.byref(Version(size=c.sizeof(Version))))))

    assert logger(3, log, handle(17)) == 0
    v = Version(size=c.sizeof(Version))
    product = json.loads((Path(__file__).resolve().parents[1] / 'sdk/product.json').read_text(encoding='utf-8'))
    assert version(c.byref(v)) == 0 and v.abi == product['abi_version']
    assert (v.major, v.minor, v.patch) == tuple(map(int, product['sdk_version'].split('.')))
    assert v.version.decode() == product['sdk_version'] and v.build
    v.size = 4
    assert version(c.byref(v)) == 5
    e = Error(size=c.sizeof(Error))
    assert error(c.byref(e)) == 0 and e.code == 5 and e.function == b'CxwlDepth_GetVersionInfo' and e.message
    assert logs[-1][0:2] == (17, 1) and logs[-1][3] == 2
    cp = Capabilities(size=c.sizeof(Capabilities))
    assert caps(c.byref(cp)) == 0
    assert cp.count == 6 and list(cp.modes) == list(range(1, 7)) and (cp.dw, cp.dh, cp.snr, cp.valid, cp.sync, cp.sessions) == (48, 32, 1, 1, 0, 1)
    assert error(c.byref(e)) == 0 and e.code == 5  # Success did not erase failure.
    co = ConnectOptions(size=c.sizeof(ConnectOptions), abi=3, mode=1)
    session = handle(123)
    simple_connect = bind('Connect', c.c_uint32, handle, handle, handle, c.POINTER(handle))
    previous = len(logs)
    assert simple_connect(0, None, None, None, c.byref(session)) == 1 and not session.value
    assert len(logs) == previous + 1 and logs[-1][2].startswith(b'CxwlDepth_Connect:')
    assert error(c.byref(e)) == 0 and e.function == b'CxwlDepth_Connect'
    co.target, co.policy = 2, 1
    assert connect(c.byref(co), None, None, None, c.byref(session)) == 1 and not session.value
    co.target, co.policy = 0, 2  # Retired calibration-offer policy.
    assert connect(c.byref(co), None, None, None, c.byref(session)) == 1 and not session.value
    co.target, co.policy = 0, 0
    assert connect(c.byref(co), None, None, None, c.byref(session)) == 6 and not session.value
    assert logger(2, log, handle(17)) == 0
    assert close(None) == 1 and logs[-1][1] == 1 and b'CxwlDepth_Close:' in logs[-1][2]
    assert logger(3, log, handle(17)) == 0
    assert open_sdk(None, c.byref(session)) == 1
    assert error(c.byref(e)) == 0 and e.function == b'CxwlDepth_Open'
    registry = work / 'extensions-devices.json'
    write_registry(registry)
    paths = Options(c.sizeof(Options), 3, str(dll_path.parent).encode(), str(registry).encode())
    assert open_sdk(c.byref(paths), c.byref(session)) == 0
    try:
        # IMU extensions must remain optional and respect the session's owner
        # even on a registered fixture with all network access disabled.
        motion_status = bind('GetMotionStatus', handle, handle)
        motion_caps = bind('GetMotionCapabilities', handle, handle)
        set_motion = bind('SetMotionOptions', handle, handle)
        subscribe_imu = bind('SubscribeImu', handle, handle, handle)
        raw_status = (c.c_uint32 * 28)(112)
        raw_caps = (c.c_uint32 * 14)(56)
        motion = (c.c_uint32 * 4)(16, 0, 0, 0)
        assert motion_status(session, None) == 1 and motion_caps(session, None) == 1
        assert motion_status(session, raw_status) == 0 and list(raw_status) == [112] + [0] * 27
        raw_status[0] = raw_caps[0] = 4
        assert motion_status(session, raw_status) == 5 and motion_caps(session, raw_caps) == 5
        raw_status[0], raw_caps[0] = 112, 56
        assert motion_caps(session, raw_caps) == 6
        assert set_motion(session, None) == 1 and set_motion(session, motion) == 0
        for bad in ((4, 0, 0, 0), (16, 2, 0, 0), (16, 1, 257, 0), (16, 0, 0, 1)):
            assert set_motion(session, (c.c_uint32 * 4)(*bad)) == 1
        motion[1] = 1
        assert set_motion(session, motion) == 6 and motion_status(session, raw_status) == 0
        assert not raw_status[1] and subscribe_imu(session, None, None) == 0
        foreign = []
        worker = threading.Thread(target=lambda: foreign.extend([
            motion_status(session, raw_status), motion_caps(session, raw_caps),
            set_motion(session, motion), subscribe_imu(session, None, None)]))
        worker.start()
        worker.join()
        assert foreign == [3, 3, 3, 3]
        print("PASS IMU layout, defaults, invalid sizes, offline guard and owner thread")
        profile = bind('GetDeviceCapabilities', handle, handle)
        streams = bind('ConfigureStreams', handle, handle)
        set_mount = bind('SetTofMount', handle, c.c_uint32, c.c_int32)
        info = (c.c_uint32 * 9)(4)
        request = (c.c_uint32 * 5)(20, 1, 0, 0, 0)
        assert profile(session, None) == 1 and profile(session, info) == 5
        info[0] = c.sizeof(info)
        assert profile(session, info) == 6 and list(info) == [36] + [0] * 8
        assert streams(session, None) == 1 and streams(session, request) == 6
        for i, value, expected in ((0, 16, 1), (1, 0, 1), (1, 7, 1), (2, 1, 6), (3, 2, 6), (3, 3, 6), (3, 4, 1), (4, 257, 1)):
            invalid = (c.c_uint32 * 5)(*request)
            invalid[i] = value
            assert streams(session, invalid) == expected
        for size, hz, expected in ((21, 500, 1), (24, 0, 6), (24, 500, 6), (24, 1000, 6), (24, 1001, 1)):
            for motion_profile in (2, 3):
                config = (c.c_uint32 * 6)(size, 1, 0, motion_profile, 256, hz)
                assert streams(session, config) == expected
        assert all(set_mount(session, 0, value) == 1 for value in (-90, 45, 180, 270))
        assert all(set_mount(session, 0, value) == 6 for value in (-1, 0, 90))
        assert set_mount(session, 1, 90) == 6
        foreign = []
        worker = threading.Thread(target=lambda: foreign.extend([
            profile(session, info), streams(session, request), set_mount(session, 0, 90)]))
        worker.start()
        worker.join()
        assert foreign == [3, 3, 3]
        assert not Path(str(registry) + '.mounts').exists()
        print("PASS device capabilities, stream selection, ToF angle validation and offline ownership")
        st = Status(size=c.sizeof(Status))
        assert state(session, c.byref(st)) == 0 and st.state == 0 and st.device == b'fixture-1'
        assert logger(3, log, handle(19)) == 0
        assert version(None) == 1  # Logger can be updated during a live handle.
        assert logs[-1][0] == 19
        di = Device(size=c.sizeof(Device))
        assert device(session, c.byref(di)) == 0 and di.ready and not di.calibration
        assert subscribe(session, None, None, None) == 0
        wrong = []
        def thread_test():
            local = Error(size=c.sizeof(Error))
            wrong.append(state(session, c.byref(Status(size=c.sizeof(Status)))))
            assert logger(3, None, None) == 3
            assert error(c.byref(local)) == 0 and local.code == 3
        thread = threading.Thread(target=thread_test)
        thread.start(); thread.join()
        assert wrong == [3]
        assert error(c.byref(e)) == 0 and e.code == 1  # Main thread's error is unchanged.
        dispatched = c.c_uint32(99)
        assert wait(session, 0, c.byref(dispatched)) == 0 and dispatched.value == 0
        # GetTickCount64 can quantize a 25 ms Windows wait to 16 ms. Use the performance counter.
        start = time.perf_counter()
        assert wait(session, 25, c.byref(dispatched)) == 0 and dispatched.value == 0
        assert time.perf_counter() - start >= 0.020
        assert error(c.byref(e)) == 0 and e.function == b'CxwlDepth_GetVersionInfo'
        assert wait(session, 1, None) == 1
        dispatched.value = 99
        assert wait(session, 0xffffffff, c.byref(dispatched)) == 1 and dispatched.value == 0
        wrong = []
        thread = threading.Thread(target=lambda: wrong.append(wait(session, 0, c.byref(dispatched))))
        thread.start(); thread.join()
        assert wrong == [3] and dispatched.value == 0
        assert stop(session) == 0 and state(session, c.byref(st)) == 0 and st.state == 0
    finally:
        assert close(session) == 0
    assert logger(3, None, None) == 0
    recover = bind('RecoverDevice', handle, c.c_char_p)
    manager_open = bind('OpenDeviceManager', c.POINTER(Options), handle, handle, c.POINTER(handle))
    manager_close = bind('CloseDeviceManager', handle)
    manager = handle()
    assert recover(None, b'device') == 1 and recover(None, None) == 1
    assert manager_open(c.byref(paths), None, None, c.byref(manager)) == 0
    registry_before_recovery = registry.read_bytes()
    try:
        assert recover(manager, None) == 1 and recover(manager, b'') == 1
        assert recover(manager, b'offline-device') == 6
        wrong = []
        thread = threading.Thread(target=lambda: wrong.append(recover(manager, b'offline-device')))
        thread.start(); thread.join()
        assert wrong == [3]
        assert registry.read_bytes() == registry_before_recovery
    finally:
        assert manager_close(manager) == 0
    print('PASS additive SDK version, typed status, six-mode capabilities, device calibration receipt, errors, logger, wait and offline options')
