"""Explicit customer payload for optional SDK clients. Does not scan working directories."""
import base64
import hashlib
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo


SOURCE = Path(__file__).resolve().parents[1] / "sdk/bindings"
MODULE = ("__init__.py", "_native.py", "camera.py", "frames.py", "py.typed")
COMMON = {
    "python": ("Example/python/bindings", ("pyproject.toml", *(f"cxwl_depth/{name}" for name in MODULE))),
    "python/examples": ("Example/python", ("options.py", "capture.py", "opencv_view.py", "open3d_cloud.py")),
    "csharp": ("Example/csharp", ("Cxwl.Depth/Cxwl.Depth.csproj", "Cxwl.Depth/Native.cs",
                                  "Cxwl.Depth/Frames.cs", "Cxwl.Depth/Camera.cs",
                                  "Capture/Capture.csproj", "Capture/Program.cs")),
    "ros2/cxwl_depth_camera": ("Example/ros2/cxwl_depth_camera", (
        "package.xml", "CMakeLists.txt", "src/camera.cpp", "src/messages.hpp",
        "launch/camera.launch.py", "config/camera.yaml", "config/fastdds-local.xml",
        "config/fastdds-shm-only.xml", "rviz/camera.rviz")),
}
EXTRAS = {
    "Base": {},
    "IMU": {
        "python/examples": ("imu.py",),
        "ros2/cxwl_depth_camera": ("config/imu.yaml", "config/imu-record.yaml"),
    },
}


def files(edition):
    license_file = Path(__file__).parent / "sdk_package/Example.LICENSE"
    yield license_file, "Example/python/bindings/LICENSE"
    yield license_file, "Example/ros2/cxwl_depth_camera/LICENSE"
    yield SOURCE.parent / "examples/SampleJson.h", "Example/ros2/cxwl_depth_camera/src/SampleJson.h"
    extra = EXTRAS[edition]
    for source, (folder, names) in COMMON.items():
        for name in (*names, *extra.get(source, ())):
            yield SOURCE / source / name, f"{folder}/{name}"


def wheel_name(version):
    return f"cxwl_depth-{version}-py3-none-any.whl"


def wheel_bytes(source, version):
    """Generate an identical pure-Python wheel on all hosts, including offline builders."""
    project = (source / "pyproject.toml").read_text(encoding="utf-8")
    for field in ('name = "cxwl-depth"', f'version = "{version}"',
                  'requires-python = ">=3.9"', 'dependencies = ["numpy>=1.21"]'):
        if field not in project.splitlines():
            raise ValueError(f"Python package metadata mismatch: {field}")
    prefix = f"cxwl_depth-{version}.dist-info"
    payload = {}
    for name in MODULE:
        path = source / "cxwl_depth" / name
        data = path.read_bytes()
        if path.suffix == ".py":
            compile(data, name, "exec")
        payload[f"cxwl_depth/{name}"] = data
    license_file = source / "LICENSE"
    if not license_file.exists() and source == SOURCE / "python":
        license_file = Path(__file__).parent / "sdk_package/Example.LICENSE"
    payload[f"{prefix}/LICENSE"] = license_file.read_bytes()
    payload[f"{prefix}/METADATA"] = (
        "Metadata-Version: 2.1\nName: cxwl-depth\n"
        f"Version: {version}\nLicense: MIT\nRequires-Python: >=3.9\nRequires-Dist: numpy>=1.21\n\n"
    ).encode()
    payload[f"{prefix}/WHEEL"] = (
        "Wheel-Version: 1.0\nGenerator: cxwl-depth\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    ).encode()
    record = []
    for name, data in payload.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{name},sha256={digest},{len(data)}\n")
    record.append(f"{prefix}/RECORD,,\n")
    payload[f"{prefix}/RECORD"] = "".join(record).encode()
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in payload.items():
            item = ZipInfo(name)
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            archive.writestr(item, data)
    return stream.getvalue()


def audit_extensions(root, edition, version):
    expected = {name for _, name in files(edition)}
    wheel = f"Example/python/{wheel_name(version)}"
    expected.add(wheel)
    actual = {path.relative_to(root).as_posix()
              for folder in ("Example/python", "Example/csharp", "Example/ros2")
              for path in (root / folder).rglob("*") if path.is_file()}
    if actual != expected:
        raise ValueError(f"SDK integration file set differs: {sorted(actual ^ expected)}")
    if (root / wheel).read_bytes() != wheel_bytes(root / "Example/python/bindings", version):
        raise ValueError("Python wheel does not match SDK sources")
    ros = root / "Example/ros2/cxwl_depth_camera"
    if f"<version>{version}</version>" not in (ros / "package.xml").read_text(encoding="utf-8"):
        raise ValueError("ROS 2 version mismatch")
    for name in expected:
        if name.endswith(".csproj") and not re.search(
                rf"<Version>{re.escape(version)}</Version>", (root / name).read_text(encoding="utf-8")):
            raise ValueError(f"C# version mismatch: {name}")


def install(root, edition, version):
    for source, name in files(edition):
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    folder = root / "Example/python"
    (folder / wheel_name(version)).write_bytes(wheel_bytes(folder / "bindings", version))
    audit_extensions(root, edition, version)
