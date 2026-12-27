"""Owned NumPy snapshots. All distances are in metres, with zero for missing values."""
import ctypes as c
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from . import _native as n


@dataclass(frozen=True)
class Frame:
    session_epoch: int
    capture_generation: str
    sequence: int
    timestamp_ns: int
    clock_domain: int
    device_id: str
    mode: int
    metadata_json: str

    @property
    def sync(self) -> Optional[dict]:
        """Board-time match for this pair, including the full-rate IMU measurement."""
        return json.loads(self.metadata_json or "{}").get("sync")


@dataclass(frozen=True)
class ColorFrame(Frame):
    rgb: np.ndarray

    @property
    def has_synced_tof(self) -> bool:
        """True only for an RGB frame with a board-matched ToF frame."""
        return self.sync is not None


@dataclass(frozen=True)
class DepthFrame(Frame):
    radial_m: np.ndarray
    xyz_m: Optional[np.ndarray]
    snr: Optional[np.ndarray]
    valid_mask: Optional[np.ndarray]

    def depth(self, depth_type: str = "radial") -> np.ndarray:
        """Return radial range R or optical-axis Z from this frame, in metres."""
        if depth_type == "radial":
            return self.radial_m
        if depth_type != "z":
            raise ValueError("depth_type must be 'radial' or 'z'")
        if self.xyz_m is None:
            raise n.SdkError("No board XYZ for this frame", n.UNAVAILABLE)
        return self.xyz_m[:, :, 2]

    @property
    def valid(self) -> np.ndarray:
        """A finite positive range is required even when the raw validity bit is set."""
        good = np.isfinite(self.radial_m) & (self.radial_m > 0)
        if self.valid_mask is not None:
            good &= self.valid_mask != 0
        return good

    def points(self) -> np.ndarray:
        """Compact valid board points to an N by 3 float32 array."""
        if self.xyz_m is None:
            raise n.SdkError("No board XYZ for this frame", n.UNAVAILABLE)
        good = self.valid & np.isfinite(self.xyz_m).all(axis=2) & (self.xyz_m[:, :, 2] > 0)
        return self.xyz_m[good]

    def save_ply(self, path: Path) -> None:
        points = self.points().astype("<f4", copy=False)
        header = ("ply\nformat binary_little_endian 1.0\ncomment coordinates in metres\n"
                  f"element vertex {len(points)}\nproperty float x\nproperty float y\n"
                  "property float z\nend_header\n")
        with open(path, "wb") as stream:
            stream.write(header.encode("ascii"))
            stream.write(points.tobytes())


TIME_VALID, INTERVAL_VALID = 1, 2
_CLOCK_RESET = 32
IMU_DTYPE = np.dtype([
    ("sequence", "<u8"), ("timestamp_ns", "<u8"), ("earliest_ns", "<u8"), ("latest_ns", "<u8"),
    ("tick24", "<u4"), ("flags", "<u4"), ("gyro_raw", "<i2", 3), ("accel_raw", "<i2", 3),
    ("gyro_rad_s", "<f4", 3), ("specific_force_m_s2", "<f4", 3), ("reserved", "<u4"),
])
if IMU_DTYPE.itemsize != 80 or IMU_DTYPE.fields["gyro_rad_s"][1] != 52:
    raise n.SdkError("IMU layout mismatch")


@dataclass(frozen=True)
class ImuBatch:
    session_epoch: int
    capture_generation: str
    imu_epoch: int
    discontinuity: int
    first_sequence: int
    known_missing_before: int
    fifo_done_ns: int
    samples: np.ndarray


class ImuRateLimiter:
    """Select timed, unmodified samples by sensor time. Use one instance per stream."""

    def __init__(self, max_hz: int = 0):
        if type(max_hz) is not int or not 0 <= max_hz <= 1000:
            raise ValueError("IMU maximum rate must be an integer from 0 to 1000 Hz")
        self._hz = max_hz
        self.reset()

    def reset(self):
        self._key = self._last_ns = None

    def select(self, batch: ImuBatch) -> np.ndarray:
        """Return a copy. Zero selects all time-valid samples, including after a gap."""
        key = (batch.session_epoch, batch.capture_generation, batch.imu_epoch)
        if key != self._key or batch.discontinuity or batch.known_missing_before:
            self._last_ns = None
            self._key = key
        flags = batch.samples["flags"]
        if not self._hz:
            return batch.samples[(flags & TIME_VALID) != 0]
        keep = []
        for i, (flag, ns) in enumerate(zip(flags, batch.samples["timestamp_ns"])):
            if int(flag) & _CLOCK_RESET:
                self._last_ns = None
            if not int(flag) & TIME_VALID:
                continue
            if self._last_ns is None:
                self._start = int(ns)
            if self._last_ns is None or ((int(ns) - self._start) * self._hz // 10**9 >
                                         (self._last_ns - self._start) * self._hz // 10**9):
                keep.append(i)
                self._last_ns = int(ns)
        return batch.samples[keep]


def _text(value):
    return value.decode("utf-8") if value else ""


def _image(image, pixel_format, shape=None):
    dtype, channels = {n.RGB8: ("u1", 3), n.U8: ("u1", 1),
                       n.F32: ("<f4", 1), n.XYZ: ("<f4", 3)}[pixel_format]
    height, width, stride = image.height, image.width, image.row_stride_bytes
    item = np.dtype(dtype).itemsize
    row = width * channels * item
    needed = stride * (height - 1) + row
    if (not image.data or image.pixel_format != pixel_format or not width or not height or
            (shape is not None and (height, width) != shape) or stride < row or
            needed > image.byte_count):
        raise n.SdkError("Inconsistent image shape, format or stride")
    raw = (c.c_ubyte * needed).from_address(image.data)
    array = np.ndarray((height, width, channels), dtype, raw, strides=(stride, item * channels, item))
    return (array[..., 0] if channels == 1 else array).copy(order="C")


def _copy_frame(lib, extended, color, points, quality):
    if extended.size < c.sizeof(n.FrameEx):
        raise n.SdkError("Truncated extended frame")
    frame = extended.frame
    if frame.size < c.sizeof(n.Frame):
        raise n.SdkError("Truncated frame")
    if frame.stream == n.VIDEO and not color:
        return None
    common = (frame.session_epoch, _text(frame.capture_generation), frame.sequence,
              frame.timestamp_ns, frame.clock_domain, _text(frame.device_id), frame.mode,
              _text(frame.metadata))
    if frame.stream == n.VIDEO:
        return ColorFrame(*common, _image(frame.image, n.RGB8))
    if frame.stream != n.DEPTH or frame.coordinate != 1:
        raise n.SdkError("Expected radial depth")
    radial = _image(frame.image, n.F32)
    xyz = None
    if points:
        cloud = n.Frame(size=c.sizeof(n.Frame))
        result = lib.GetFramePointCloud(c.byref(frame), c.byref(cloud))
        if result != n.UNAVAILABLE:
            n.check(result, "GetFramePointCloud")
            if (cloud.stream != n.POINTS or cloud.coordinate != 2 or
                    any(getattr(cloud, k) != getattr(frame, k) for k in (
                        "session_epoch", "capture_generation", "sequence", "timestamp_ns",
                        "clock_domain", "mode"))):
                raise n.SdkError("Point cloud does not match depth")
            xyz = _image(cloud.image, n.XYZ, radial.shape)
    snr = _image(extended.snr, n.U8, radial.shape) if quality and extended.snr.data else None
    mask = (_image(extended.valid_mask, n.U8, radial.shape)
            if quality and extended.valid_mask.data else None)
    return DepthFrame(*common, radial, xyz, snr, mask)


def _copy_batch(batch):
    if batch.size < c.sizeof(n.Batch) or not batch.samples or not batch.count:
        raise n.SdkError("Invalid IMU batch")
    raw = (c.c_ubyte * (batch.count * IMU_DTYPE.itemsize)).from_address(batch.samples)
    return ImuBatch(batch.session_epoch, _text(batch.capture_generation), batch.imu_epoch,
                    batch.discontinuity, batch.first_sequence, batch.known_missing_before,
                    batch.fifo_done_ns, np.frombuffer(raw, IMU_DTYPE).copy())
