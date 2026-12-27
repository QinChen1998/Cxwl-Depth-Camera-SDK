"""ABI v3 declarations. The native SDK and its dependencies stay in SDK/bin or SDK/lib."""
import ctypes as c
import json
import os
from pathlib import Path
import sys

U32, U64, Ptr, Utf8 = c.c_uint32, c.c_uint64, c.c_void_p, c.c_char_p
OK, BUSY, UNAVAILABLE = 0, 2, 6
VIDEO, DEPTH, POINTS = 1, 2, 3
RGB8, F32, U8, XYZ = 1, 2, 3, 4


class Options(c.Structure):
    _fields_ = [("size", U32), ("abi_version", U32), ("runtime", Utf8), ("registry", Utf8)]


class Capabilities(c.Structure):
    _fields_ = [
        ("size", U32), ("platform", U32), ("rgb_count", U32), ("tof_count", U32),
        ("imu_count", U32), ("depth_modes", U32), ("imu_modes", U32),
        ("tof_mount_degrees", c.c_int32), ("mount_source", U32),
    ]


class Streams(c.Structure):
    _fields_ = [("size", U32), ("mode", U32), ("tof_index", U32),
                ("motion_profile", U32), ("queue_batches", U32)]


class SyncStreams(c.Structure):
    _fields_ = [("streams", Streams), ("imu_max_hz", U32)]


class Status(c.Structure):
    _fields_ = [(key, U32) for key in (
        "size", "state", "error_category", "mode", "connection_stage", "busy",
        "video_available", "depth_available", "retaining_display", "switch_active",
        "switch_estimated_ms", "board_files_required"
    )] + [("session_epoch", U64), ("video_fps", c.c_double),
         ("device_id", c.c_char * 128), ("maintenance_id", c.c_char * 128)]


class Image(c.Structure):
    _fields_ = [("data", Ptr), ("byte_count", U64), ("width", U32), ("height", U32),
                ("row_stride_bytes", U32), ("pixel_format", U32)]


class Frame(c.Structure):
    _fields_ = [
        ("size", U32), ("stream", U32), ("mode", U32), ("coordinate", U32),
        ("session_epoch", U64), ("sequence", U64), ("timestamp_ns", U64),
        ("clock_domain", U32), ("device_id", Utf8), ("capture_generation", Utf8),
        ("image", Image), ("metadata", Utf8),
    ]


class FrameEx(c.Structure):
    _fields_ = [("size", U32), ("frame", Frame), ("snr", Image), ("valid_mask", Image)]


class Batch(c.Structure):
    _fields_ = [
        ("size", U32), ("count", U32), ("session_epoch", U64), ("capture_generation", Utf8),
        ("imu_epoch", U32), ("discontinuity", U32), ("first_sequence", U64),
        ("known_missing_before", U64), ("fifo_done_ns", U64), ("samples", Ptr),
    ]


FrameCallback = c.CFUNCTYPE(None, Ptr, c.POINTER(FrameEx))
EventCallback = c.CFUNCTYPE(None, Ptr, U32)
ImuCallback = c.CFUNCTYPE(None, Ptr, c.POINTER(Batch))


class SdkError(RuntimeError):
    """A failed SDK call. code is the C result, or None for a binding error."""

    def __init__(self, operation, code=None):
        self.code = code
        names = ("OK", "INVALID_ARGUMENT", "BUSY", "WRONG_THREAD", "DEVICE_NOT_FOUND",
                 "BUFFER_TOO_SMALL", "UNAVAILABLE")
        if code is not None:
            name = names[code] if 0 <= code < len(names) else str(code)
            operation = f"{operation}: CXWL_DEPTH_{name}"
        super().__init__(operation)


def check(code, operation):
    if code != OK:
        raise SdkError(operation, code)


def encode(value):
    if value is None:
        return None
    value = str(value)
    if not value or "\0" in value:
        raise ValueError("Expected a nonempty string without NUL")
    return value.encode("utf-8")


def layout():
    for struct, size in ((Options, 24), (Image, 32), (Frame, 104), (FrameEx, 176),
                         (Batch, 64), (Capabilities, 36), (Streams, 20), (SyncStreams, 24), (Status, 320)):
        if c.sizeof(struct) != size:
            raise SdkError(f"ABI v3 layout mismatch: {struct.__name__}")
    if sys.byteorder != "little" or c.sizeof(Ptr) != 8:
        raise SdkError("Use a 64-bit little-endian Python interpreter")


class Library:
    def __init__(self, runtime):
        layout()
        runtime = runtime or os.environ.get("CXWL_DEPTH_RUNTIME")
        if not runtime:
            raise ValueError("Specify runtime or set CXWL_DEPTH_RUNTIME to SDK/bin or SDK/lib")
        self.directory = Path(runtime).expanduser().resolve(strict=True)
        if os.name == "nt":
            # The video backend loads codecs later, outside the SDK DLL's load call.
            self._codecs = [c.CDLL(str(self.directory / dll)) for dll in (
                "avutil-59.dll", "swresample-5.dll", "avcodec-61.dll",
                "avformat-61.dll", "swscale-8.dll")]
        name = "CxwlDepthSdk.dll" if os.name == "nt" else "libCxwlDepthSdk.so"
        self.dll = c.CDLL(str(self.directory / name))
        self._bind("AbiVersion", result=U32)
        if self.AbiVersion() != 3:
            raise SdkError("Expected SDK ABI v3")
        out = c.POINTER(Ptr)
        self._bind("OpenDeviceManager", c.POINTER(Options), Ptr, Ptr, out)
        self._bind("CloseDeviceManager", Ptr)
        self._bind("ListSavedDevicesAlloc", Ptr, out, c.POINTER(U32))
        self._bind("ListAttachedDevicesAlloc", Ptr, out, c.POINTER(U32))
        self._bind("FreeJson", Ptr)
        self._bind("OpenSelectedDevice", Ptr, Utf8, Utf8, out)
        self._bind("GetDeviceCapabilities", Ptr, c.POINTER(Capabilities))
        self._bind("GetSessionStatus", Ptr, c.POINTER(Status))
        self._bind("ConfigureStreams", Ptr, c.POINTER(Streams))
        self._bind("SubscribeEx", Ptr, FrameCallback, EventCallback, Ptr)
        self._bind("SubscribeImu", Ptr, ImuCallback, Ptr)
        self._bind("GetFramePointCloud", c.POINTER(Frame), c.POINTER(Frame))
        self._bind("Start", Ptr)
        self._bind("Stop", Ptr)
        self._bind("WaitForEvent", Ptr, U32, c.POINTER(U32))
        self._bind("Close", Ptr)

    def _bind(self, name, *args, result=c.c_int32):
        try:
            func = getattr(self.dll, "CxwlDepth_" + name)
        except AttributeError as exc:
            raise SdkError(f"Missing CxwlDepth_{name}. Use the matching SDK runtime") from exc
        func.argtypes, func.restype = args, result
        setattr(self, name, func)

    def snapshot(self, manager, attached):
        func = self.ListAttachedDevicesAlloc if attached else self.ListSavedDevicesAlloc
        pointer, count = Ptr(), U32()
        check(func(manager, c.byref(pointer), c.byref(count)), func.__name__)
        try:
            if not pointer or count.value < 2:
                raise SdkError("Invalid device snapshot")
            return json.loads(c.string_at(pointer, count.value - 1))
        finally:
            check(self.FreeJson(pointer), "FreeJson")
