"""Check the delivery matrix without a camera, build tree or native runtime."""
import base64
import csv
import hashlib
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import sdk_extensions as extensions

VERSION = json.loads((ROOT / "sdk/product.json").read_bytes())["sdk_version"]
WHEEL = "Example/python/" + extensions.wheel_name(VERSION)


class ExtensionFiles(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for edition in ("Base", "IMU"):
            extensions.install(self.root / edition, edition, VERSION)

    def test_common_inputs_and_editions(self):
        def files(edition):
            folder = self.root / edition
            return {p.relative_to(folder).as_posix(): p.read_bytes()
                    for p in folder.rglob("*") if p.is_file()}
        base, imu = files("Base"), files("IMU")
        self.assertEqual(imu.keys() - base.keys(),
                         {"Example/python/imu.py", "Example/ros2/cxwl_depth_camera/config/imu.yaml",
                          "Example/ros2/cxwl_depth_camera/config/imu-record.yaml"})
        for name, data in base.items():
            self.assertEqual(data, imu[name], name)
            if name.endswith(".py"):
                compile(data, name, "exec")
            if name.endswith(".csproj"):
                self.assertEqual(ElementTree.fromstring(data).findtext(".//Version"), VERSION)
        ros = "Example/ros2/cxwl_depth_camera/"
        self.assertEqual(ElementTree.fromstring(base[ros+"package.xml"]).findtext("version"), VERSION)
        self.assertIn(b"enable_imu: false", base[ros+"config/camera.yaml"])
        self.assertIn(b"enable_imu: true", imu[ros+"config/imu.yaml"])
        self.assertIn(b"color_max_fps: 5", imu[ros+"config/imu.yaml"])
        self.assertIn(b"color_max_fps", base[ros+"launch/camera.launch.py"])
        for edition in (base, imu):
            self.assertIn(b"imu_max_hz", edition[ros+"launch/camera.launch.py"])
            self.assertIn(b"imu_max_hz: 500", edition[ros+"config/camera.yaml"])
            self.assertIn(b"synchronized: false", edition[ros+"config/camera.yaml"])
            self.assertIn(b"rgb_hz: 15", edition[ros+"config/camera.yaml"])
            self.assertIn(b"rgb_hz", edition[ros+"launch/camera.launch.py"])
        self.assertIn(b"imu_max_hz: 500", imu[ros+"config/imu.yaml"])
        profile = ElementTree.fromstring(base[ros+"config/fastdds-local.xml"])
        self.assertEqual(profile.findtext(".//{*}segment_size"), "33554432")
        self.assertEqual(profile.findtext(".//{*}address"), "127.0.0.1")
        self.assertEqual(profile.findtext(".//{*}useBuiltinTransports"), "false")
        local = ElementTree.fromstring(base[ros+"config/fastdds-shm-only.xml"])
        self.assertEqual(local.findtext(".//{*}segment_size"), "134217728")
        self.assertEqual(local.findtext(".//{*}useBuiltinTransports"), "false")
        self.assertEqual([t.text for t in local.findall(".//{*}type")], ["SHM"])
        recording = imu[ros+"config/imu-record.yaml"].decode().splitlines()
        self.assertEqual({line for line in recording if not line.startswith(" ")},
                         {"/camera/" + name + ":" for name in
                          ("imu/data_raw", "imu/timing", "tof/radial_m", "depth/image", "tof/points")})
        self.assertEqual(recording.count("  reliability: best_effort"), 5)
        self.assertIn(b"depth_output: z", base[ros+"config/camera.yaml"])
        self.assertEqual(base[ros+"src/SampleJson.h"], (ROOT/"sdk/examples/SampleJson.h").read_bytes())
        self.assertEqual(base[WHEEL], extensions.wheel_bytes(extensions.SOURCE / "python", VERSION))
        self.assertIn(extensions.wheel_name(VERSION), (ROOT / "docs/sdk/integrations.md").read_text(encoding="utf-8"))

    def test_wheel_integrity(self):
        prefix = f"cxwl_depth-{VERSION}.dist-info/"
        with ZipFile(self.root / "Base" / WHEEL) as z:
            rows = list(csv.reader(StringIO(z.read(prefix + "RECORD").decode())))
            self.assertEqual(len(rows), len(set(z.namelist())))
            self.assertEqual(set(z.namelist()), {row[0] for row in rows})
            self.assertIn("cxwl_depth/py.typed", z.namelist())
            self.assertIn("Requires-Dist: numpy>=1.21", z.read(prefix+"METADATA").decode())
            self.assertEqual(z.read(prefix+"LICENSE"), (ROOT/"tools/sdk_package/Example.LICENSE").read_bytes())
            for name, digest, size in rows:
                if name == prefix + "RECORD":
                    self.assertEqual((digest, size), ("", ""))
                    continue
                data = z.read(name)
                actual = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
                self.assertEqual(digest, "sha256=" + actual)
                self.assertEqual(int(size), len(data))
                if name.startswith("cxwl_depth/"):
                    self.assertEqual(data, (self.root/"Base/Example/python/bindings"/name).read_bytes())

    def test_unexpected_or_changed_file(self):
        root = self.root / "Base"
        extra = root / "Example/python/extra.py"
        extra.write_text("print(1)", encoding="utf-8")
        with self.assertRaises(ValueError):
            extensions.audit_extensions(root, "Base", VERSION)
        extra.unlink()
        (root / WHEEL).write_bytes((root / WHEEL).read_bytes() + b"changed")
        with self.assertRaises(ValueError):
            extensions.audit_extensions(root, "Base", VERSION)


if __name__ == "__main__":
    unittest.main()
