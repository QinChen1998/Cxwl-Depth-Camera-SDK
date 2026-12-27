"""Offline ABI, callback ownership and geometry tests. No device or user registry required."""
import ctypes as c
from pathlib import Path
import sys
import threading
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sdk/bindings/python'))
from cxwl_depth import Camera, ColorFrame, DeviceCapabilities, IMU_DTYPE, ImuBatch, ImuRateLimiter, SdkError
from cxwl_depth import _native as n
from cxwl_depth.frames import _copy_frame, _copy_batch


def plane(array, pixel_format):
    return n.Image(array.ctypes.data, array.nbytes, array.shape[1] - 1, array.shape[0],
                   array.strides[0], pixel_format)


class FakeLibrary:
    def __init__(self, packet, cloud):
        self.packet = packet
        self.cloud = cloud
        self.calls = []

    def GetFramePointCloud(self, ptr, out):
        if c.cast(ptr, n.Ptr).value != c.addressof(self.packet.frame):
            raise AssertionError("Frame pointer must be borrowed")
        if self.cloud is None:
            return n.UNAVAILABLE
        result = c.cast(out, c.POINTER(n.Frame)).contents
        c.memmove(c.byref(result), ptr, c.sizeof(n.Frame))
        result.stream, result.coordinate, result.image = n.POINTS, 2, plane(self.cloud, n.XYZ)
        return n.OK

    def Close(self, _):
        self.calls.append("close")
        return n.BUSY if len(self.calls) == 1 else n.OK

    def WaitForEvent(self, session, timeout, dispatched):
        self.calls.append("wait")
        return n.OK

    def CloseDeviceManager(self, _):
        self.calls.append("manager")
        return n.OK


class Bindings(unittest.TestCase):
    def test_default_and_custom_manager_paths(self):
        from unittest.mock import patch
        from cxwl_depth import list_devices

        observed = []

        def open_manager(options, event, user, result):
            if options is None:
                observed.append(None)
            else:
                paths = c.cast(options, c.POINTER(n.Options)).contents
                self.assertEqual((paths.size, paths.abi_version), (c.sizeof(n.Options), 3))
                observed.append((paths.runtime, paths.registry))
            c.cast(result, c.POINTER(n.Ptr))[0] = 7
            return n.OK

        with patch.object(n, "Library") as library:
            lib = library.return_value
            lib.directory = Path.cwd()
            lib.OpenDeviceManager.side_effect = open_manager
            lib.CloseDeviceManager.return_value = n.OK
            lib.snapshot.return_value = []
            lib.OpenSelectedDevice.return_value = n.UNAVAILABLE
            self.assertEqual(list_devices(runtime="SDK"), [])
            with self.assertRaises(SdkError):
                Camera(runtime="SDK", device_id="absent").open()
            self.assertEqual(list_devices(runtime="SDK", registry="devices.json"), [])
            with self.assertRaises(ValueError):
                list_devices(runtime="SDK", registry="")
            self.assertEqual(observed, [None, None, (n.encode(Path.cwd()), n.encode(Path.cwd()/"devices.json"))])
            self.assertEqual(lib.CloseDeviceManager.call_count, 3)

    def setUp(self):
        self.r = np.array([[5, 0, 99], [0, 5, 99]], dtype=np.float32)
        self.xyz = np.zeros((2, 3, 3), dtype=np.float32)
        self.xyz[0, 0] = [3, 0, 4]
        self.xyz[1, 1] = [-4, 0, 3]
        self.mask = np.array([[1, 1, 80], [0, 0, 80]], dtype=np.uint8)
        self.snr = self.mask * 2
        frame = n.Frame(size=104, stream=n.DEPTH, mode=1, coordinate=1, session_epoch=3,
                        sequence=10, timestamp_ns=133, clock_domain=2,
                        capture_generation=b"abc", image=plane(self.r, n.F32))
        self.packet = n.FrameEx(176, frame, plane(self.snr, n.U8), plane(self.mask, n.U8))
        self.lib = FakeLibrary(self.packet, self.xyz)

    def copy(self):
        return _copy_frame(self.lib, self.packet, True, True, True)

    def test_borrowed_stride_and_geometry(self):
        n.layout()
        depth = self.copy()
        self.r.fill(17)
        self.xyz.fill(19)
        self.snr.fill(1)
        self.mask.fill(0)
        np.testing.assert_array_equal(depth.depth("z"), [[4, 0], [0, 3]])
        np.testing.assert_array_equal(depth.depth(), [[5, 0], [0, 5]])
        np.testing.assert_array_equal(depth.valid, [[True, False], [False, False]])
        np.testing.assert_array_equal(depth.points(), [[3, 0, 4]])
        self.assertEqual(depth.snr[0, 0], 2)
        self.assertEqual(depth.capture_generation, "abc")
        self.assertTrue(depth.xyz_m.flags.owndata)
        with self.assertRaises(ValueError):
            depth.depth("Z")

    def test_zero_and_missing(self):
        self.r.fill(0)
        self.lib.cloud = None
        self.packet.valid_mask = n.Image()
        self.packet.snr = n.Image()
        frame = self.copy()
        self.assertIsNone(frame.valid_mask)
        self.assertFalse(frame.valid.any())
        with self.assertRaises(SdkError):
            frame.depth("z")
        self.packet.frame.image.byte_count = 1
        with self.assertRaises(SdkError):
            self.copy()

    def test_color(self):
        rgb = np.arange(18, dtype=np.uint8).reshape(2, 3, 3)
        self.packet.frame.stream = n.VIDEO
        self.packet.frame.image = plane(rgb, n.RGB8)
        self.assertIsNone(_copy_frame(self.lib, self.packet, False, True, True))
        frame = self.copy()
        rgb.fill(0)
        np.testing.assert_array_equal(frame.rgb[1, 0], [9, 10, 11])

    def test_imu(self):
        samples = np.zeros(2, IMU_DTYPE)
        samples["sequence"] = [123, 124]
        samples["gyro_rad_s"][1] = [1, 2, 3]
        batch = n.Batch(64, 2, 3, b"abc", 7, 2, 123, 1, 50, samples.ctypes.data)
        data = _copy_batch(batch)
        samples["sequence"].fill(0)
        self.assertEqual(data.samples["sequence"][1], 124)
        self.assertEqual(data.discontinuity, 2)
        self.assertEqual(data.samples["gyro_rad_s"][1, 2], 3)

    def test_queue_epoch_thread_and_close(self):
        from unittest.mock import patch
        with patch.object(n, 'Library', return_value=self.lib):
            cam = Camera(device_id="id", queue_size=1)
        cam._owner = threading.current_thread()
        cam._manager, cam._session = n.Ptr(1), n.Ptr(2)
        cam._receiving = True
        cam._on_frame(None, c.byref(self.packet))
        cam._on_frame(None, c.byref(self.packet))
        self.assertEqual(cam.dropped_events, 1)
        self.packet.frame.session_epoch = 4
        cam._on_frame(None, c.byref(self.packet))
        self.assertEqual(cam.read(0).session_epoch, 4)
        cam._on_frame(None, c.byref(self.packet))
        cam._on_event(None, 3)
        self.assertFalse(cam._pending)
        self.packet.frame.image.data = None
        cam._on_frame(None, c.byref(self.packet))
        with self.assertRaises(SdkError):
            cam.read()
        errors = []
        def wrong_thread():
            try:
                cam.close()
            except SdkError as e:
                errors.append(e.code)
        thread = threading.Thread(target=wrong_thread)
        thread.start()
        thread.join()
        self.assertEqual(errors, [3])
        cam.close()
        cam.close()
        self.assertEqual(self.lib.calls, ["close", "wait", "close", "manager"])

    def test_capability_filter(self):
        caps = DeviceCapabilities(1, 1, 1, 1, 63, 4, 90, 1)
        self.assertTrue(all(caps.supports(i) for i in range(1, 7)))
        self.assertTrue(caps.supports(3, imu=True))
        self.assertFalse(caps.supports(2, imu=True))
        self.assertFalse(caps.supports(7))
        with self.assertRaises(ValueError):
            Camera(device_id="a", product_sn="b")


class ImuRates(unittest.TestCase):
    def test_synchronized_configuration(self):
        for hz in (0, 14, 16, 31, True, 30.0, "30"):
            with self.assertRaises(ValueError):
                Camera(device_id="id", synchronized=True, rgb_hz=hz)
        with self.assertRaises(ValueError):
            Camera(device_id="id", rgb_hz=30)
        for hz in (-1, 1001, True, 500.0):
            with self.assertRaises(ValueError):
                Camera(device_id="id", synchronized=True, imu_max_hz=hz)
        with self.assertRaises(ValueError):
            Camera(device_id="id", imu=True, imu_max_hz=500)
        with self.assertRaises(ValueError):
            Camera(device_id="id", synchronized="false")

    def test_color_sync(self):
        def color(meta):
            return ColorFrame(1, "A", 7, 8, 2, "cam", 1, meta, np.zeros((1, 1, 3), dtype=np.uint8))
        self.assertFalse(color("").has_synced_tof)
        self.assertFalse(color('{"sync_role":"intermediate"}').has_synced_tof)
        frame = color('{"sync":{"rgb_sequence":7,"tof_sequence":3}}')
        self.assertTrue(frame.has_synced_tof)
        self.assertEqual(frame.sync["tof_sequence"], 3)

    def test_fractional_rate_does_not_round_down_to_a_divisor(self):
        a = np.zeros(1713, IMU_DTYPE)
        a["sequence"] = np.arange(len(a))
        a["timestamp_ns"] = a["sequence"] * 10**9 // len(a) + (2**63 + 100)
        a["flags"] = 1
        b = ImuBatch(1, "A", 1, 0, 0, 0, 0, a)
        for target in (1, 333, 500, 1000):
            chosen = ImuRateLimiter(target).select(b)
            self.assertEqual(len(chosen), target)
            np.testing.assert_array_equal(chosen, a[chosen["sequence"]])

    def test_timed_selection_across_batches(self):
        from dataclasses import replace
        a = np.zeros(5, IMU_DTYPE)
        a["sequence"] = np.arange(5)
        a["flags"] = [0, 1, 1, 1, 1]
        a["timestamp_ns"] = [0, 100, 1000099, 1000100, 1600000]
        b = ImuBatch(1, "A", 1, 0, 0, 0, 2000000, a)
        self.assertEqual(ImuRateLimiter().select(b)["sequence"].tolist(), [1, 2, 3, 4])
        rate = ImuRateLimiter(1000)
        chosen = rate.select(b)
        self.assertEqual(chosen["sequence"].tolist(), [1, 3])
        self.assertFalse(np.shares_memory(chosen, a))
        self.assertEqual(len(rate.select(replace(b, samples=a[-1:]))), 0)
        for update in (dict(discontinuity=4), dict(known_missing_before=24), dict(imu_epoch=2),
                       dict(capture_generation="B"), dict(session_epoch=2)):
            b = replace(b, discontinuity=0, known_missing_before=0)
            b = replace(b, **update)
            self.assertEqual(rate.select(b)["sequence"].tolist(), [1, 3])
        a["flags"][0] = 32
        self.assertEqual(rate.select(b)["sequence"].tolist(), [1, 3])
        rate.reset()
        self.assertEqual(len(rate.select(replace(b, samples=a[:0]))), 0)
        for v in (-1, 1001, 500.0, True):
            with self.assertRaises(ValueError):
                ImuRateLimiter(v)


if __name__ == "__main__":
    unittest.main()
