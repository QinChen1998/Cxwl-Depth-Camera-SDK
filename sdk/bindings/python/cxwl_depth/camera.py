"""Single-owner camera session. Use as a context manager on the capture thread."""
from collections import deque
import ctypes as c
from dataclasses import dataclass
from pathlib import Path
import threading
import time
from typing import Optional, Union

from . import _native as n
from .frames import ColorFrame, DepthFrame, ImuBatch, _copy_batch, _copy_frame


@dataclass(frozen=True)
class DeviceCapabilities:
    platform: int
    rgb_count: int
    tof_count: int
    imu_count: int
    depth_modes: int
    imu_modes: int
    tof_mount_degrees: int
    mount_source: int

    def supports(self, mode: int, imu: bool = False) -> bool:
        if not isinstance(mode, int) or mode not in range(1, 7):
            return False
        bit = 1 << (mode - 1)
        return bool(self.depth_modes & bit and (not imu or self.imu_modes & bit))


# A busy native session can still call us. Hold callback references until Close succeeds.
_open_cameras = set()


def _open_manager(lib, registry):
    # A null options pointer selects the loaded library and the user's saved devices.
    # A non-null options structure must contain both absolute paths.
    options = None
    if registry is not None:
        if not str(registry) or "\0" in str(registry):
            raise ValueError("Expected a nonempty registry path without NUL")
        options = n.Options(c.sizeof(n.Options), 3, n.encode(lib.directory),
                            n.encode(Path(registry).expanduser().absolute()))
    manager = n.Ptr()
    n.check(lib.OpenDeviceManager(None if options is None else c.byref(options),
                                  None, None, c.byref(manager)), "OpenDeviceManager")
    return manager


class Camera:
    """Set synchronized=True to request matched frames and up to 1000 Hz IMU.

    Choose rgb_hz=15 (default) or 30. Matched depth stays at 15 Hz.
    Set imu_max_hz to 1..1000 for timed samples, or 0 for complete FIFO batches.
    Legacy imu=True alone continues to return the original independent streams.
    """

    def __init__(self, *, device_id: Optional[str] = None, product_sn: Optional[str] = None,
                 runtime=None, registry=None, mode: int = 1, imu: bool = False,
                 color: bool = True, points: bool = True, quality: bool = True,
                 queue_size: int = 16, synchronized: bool = False, imu_max_hz: Optional[int] = None,
                 rgb_hz: Optional[int] = None):
        if (device_id is None) == (product_sn is None):
            raise ValueError("Specify exactly one of device_id and product_sn")
        if type(synchronized) is not bool:
            raise ValueError("synchronized must be True or False")
        if rgb_hz is not None and (not synchronized or type(rgb_hz) is not int or rgb_hz not in (15, 30)):
            raise ValueError("rgb_hz requires synchronized=True and 15 or 30")
        if not isinstance(queue_size, int) or queue_size < 1:
            raise ValueError("queue_size must be a positive integer")
        self._id = n.encode(device_id if device_id is not None else product_sn)
        self._attached = product_sn is not None
        if imu_max_hz is not None and (not synchronized or type(imu_max_hz) is not int or not 0 <= imu_max_hz <= 1000):
            raise ValueError("imu_max_hz requires synchronized=True and an integer from 0 to 1000")
        self._lib = n.Library(runtime)
        self._registry = registry
        self._mode, self._imu = mode, imu or synchronized
        self._synchronized = synchronized
        self._rgb_hz = 15 if rgb_hz is None else rgb_hz
        self._imu_max_hz = 1000 if imu_max_hz is None else imu_max_hz
        self._color, self._points, self._quality = color, points, quality
        self._pending = deque(maxlen=queue_size)
        self.dropped_events = 0
        self._generation = None
        self._failure = None
        self._receiving = False
        self._owner = None
        self._manager, self._session = n.Ptr(), n.Ptr()
        self._on_frame = n.FrameCallback(self._frame)
        self._on_event = n.EventCallback(self._event)
        self._on_imu = n.ImuCallback(self._batch)
        self.capabilities: Optional[DeviceCapabilities] = None

    def __enter__(self):
        return self.open()

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _require_owner(self):
        if self._owner is not threading.current_thread():
            raise n.SdkError("Use the thread that opened the camera", 3)

    def open(self):
        if self._owner is not None:
            raise n.SdkError("Camera already open", n.BUSY)
        self._owner = threading.current_thread()
        _open_cameras.add(self)
        try:
            lib = self._lib
            self._manager = _open_manager(lib, self._registry)
            token = n.encode(lib.snapshot(self._manager, True)["scan_id"]) if self._attached else None
            n.check(lib.OpenSelectedDevice(self._manager, self._id, token, c.byref(self._session)),
                    "OpenSelectedDevice")
            caps = n.Capabilities(size=c.sizeof(n.Capabilities))
            n.check(lib.GetDeviceCapabilities(self._session, c.byref(caps)), "GetDeviceCapabilities")
            self.capabilities = DeviceCapabilities(
                **{k: getattr(caps, k) for k in DeviceCapabilities.__annotations__})
            n.check(lib.SubscribeEx(self._session, self._on_frame, self._on_event, None), "SubscribeEx")
            if self._imu:
                n.check(lib.SubscribeImu(self._session, self._on_imu, None), "SubscribeImu")
            self._start(self._mode)
            return self
        except BaseException:
            self.close()
            raise

    def _start(self, mode):
        if self.capabilities is None or not self.capabilities.supports(mode, self._imu):
            raise n.SdkError("Unsupported capture mode or IMU profile", n.UNAVAILABLE)
        options = n.Streams(c.sizeof(n.Streams), mode, 0, int(self._imu), 256 if self._imu else 0)
        if self._synchronized:
            profile = 3 if self._rgb_hz == 30 else 2
            config = n.SyncStreams(n.Streams(c.sizeof(n.SyncStreams), mode, 0, profile, 256), self._imu_max_hz)
            options = config.streams
        n.check(self._lib.ConfigureStreams(self._session, c.byref(options)), "ConfigureStreams")
        self._mode = mode
        self._generation = self._failure = None
        self._pending.clear()
        self._receiving = True
        try:
            n.check(self._lib.Start(self._session), "Start")
        except BaseException:
            self._receiving = False
            raise

    def set_mode(self, mode: int, timeout_ms: int = 30000) -> None:
        """Stop, wait for acknowledgement, then start the selected mode."""
        self._require_owner()
        if self.capabilities is None or not self.capabilities.supports(mode, self._imu):
            raise n.SdkError("Unsupported capture mode or IMU profile", n.UNAVAILABLE)
        if mode == self._mode and self._receiving:
            return
        deadline = _deadline(timeout_ms)
        self._receiving = False
        self._pending.clear()
        n.check(self._lib.Stop(self._session), "Stop")
        while True:
            status = self._status()
            if not status.state and not status.busy:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Waiting for stop acknowledgement. Close the camera before retrying")
            self._wait(50)
        self._start(mode)

    def _push(self, event):
        if event is None:
            return
        key = (event.session_epoch, event.capture_generation)
        if self._generation != key:
            self._pending.clear()
            self._generation = key
        if len(self._pending) == self._pending.maxlen:
            self.dropped_events += 1
        self._pending.append(event)

    def _frame(self, _, pointer):
        try:
            if self._receiving and self._failure is None:
                self._push(_copy_frame(self._lib, pointer.contents, self._color,
                                       self._points, self._quality))
        except BaseException as exc:
            self._failure = exc

    def _batch(self, _, pointer):
        try:
            if self._receiving and self._failure is None:
                self._push(_copy_batch(pointer.contents))
        except BaseException as exc:
            self._failure = exc

    def _event(self, _, event):
        if event in (2, 3):  # video/depth cleared
            self._pending.clear()
            self._generation = None

    def _status(self):
        status = n.Status(size=c.sizeof(n.Status))
        n.check(self._lib.GetSessionStatus(self._session, c.byref(status)), "GetSessionStatus")
        if status.state == 5 or status.board_files_required:
            raise n.SdkError(f"Capture failed (category {status.error_category})")
        return status

    def _wait(self, timeout_ms):
        dispatched = n.U32()
        n.check(self._lib.WaitForEvent(self._session, timeout_ms, c.byref(dispatched)), "WaitForEvent")

    def read(self, timeout_ms: int = 10000) -> Optional[Union[ColorFrame, DepthFrame, ImuBatch]]:
        """Return one owned event, or None on timeout. Zero polls once."""
        self._require_owner()
        if not self._receiving:
            raise n.SdkError("Camera is stopped")
        deadline = _deadline(timeout_ms)
        while True:
            if self._failure is not None:
                raise self._failure
            if self._pending:
                return self._pending.popleft()
            remaining = max(0, int((deadline - time.monotonic()) * 1000 + 0.999))
            self._wait(min(100, remaining))
            if self._failure is None and not self._pending:
                self._status()
                if time.monotonic() >= deadline:
                    return None

    def close(self) -> None:
        """Close on the owner thread. Keep the native handle alive while stopping."""
        if self._owner is None:
            return
        self._require_owner()
        self._receiving = False
        self._pending.clear()
        while self._session:
            result = self._lib.Close(self._session)
            if result == n.BUSY:
                self._wait(50)
                continue
            n.check(result, "Close")
            self._session = n.Ptr()
        if self._manager:
            n.check(self._lib.CloseDeviceManager(self._manager), "CloseDeviceManager")
            self._manager = n.Ptr()
        self._owner = None
        _open_cameras.discard(self)


def _deadline(timeout_ms):
    if not isinstance(timeout_ms, int) or not 0 <= timeout_ms <= 2147483647:
        raise ValueError("timeout_ms must be an integer from 0 to 2147483647")
    return time.monotonic() + timeout_ms / 1000.0


def list_devices(*, runtime=None, registry=None, attached: bool = False) -> Union[list, dict]:
    """List saved devices, or request a fresh attached USB scan without enrollment."""
    lib = n.Library(runtime)
    manager = _open_manager(lib, registry)
    try:
        return lib.snapshot(manager, attached)
    finally:
        n.check(lib.CloseDeviceManager(manager), "CloseDeviceManager")
