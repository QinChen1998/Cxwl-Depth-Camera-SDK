"""Assemble a Windows or Linux SDK using only customer-facing files.

Build receipts are inputs to the gates and never payloads. Both editions of a
given architecture use one SDK binary and one set of public headers.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

import sdk_extensions


ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = {'windows-x64': 'Windows x64', 'linux-x64': 'Linux x86-64', 'linux-arm64': 'Linux ARM64'}
EDITIONS = {'Base': '基础版', 'IMU': 'IMU 适配版'}
MODES = ['board', 'high', '8x8', '8x8-high', '16x16', '16x16-high']
HEADERS = ('DepthSdk.h', 'DepthSdk.hpp', 'DepthSdkVersion.h')
BANNED = re.compile(
    r'内测|测试|自检|验收|实测|回归|内部评估|实验室|实机记录|验证记录|测量报告|'
    r'build-validation|device-validation|self[-_ ]?test|offline[-_ ]?(checks?|tests?)|'
    r'\b(?:benchmarks?|validation|tests?)\b|rv_test_|CXWL_DESKTOP_VALIDATION|'
    r'(?<![\w.])(?!0123456789abcdef)(?=[a-f\d]{0,15}[a-f])[a-f\d]{16}(?![\w.])|'
    r'[\\/]Users[\\/](?!qt[\\/])[^\\/\s]+[\\/]|[\\/]mnt[\\/][a-z][\\/]Work|[\\/]root[\\/]\.cache|'
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----', re.I)
TEXT = {'.md', '.html', '.json', '.cpp', '.c', '.h', '.hpp', '.cmake', '.in', '.ps1', '.py',
        '.toml', '.cs', '.csproj', '.yaml', '.rviz', '.typed',
        '.sh', '.cmd', '.ts', '.pc', '.rc', '.qrc', '.xml', '.ini', '.txt', '.spdx', ''}


def ensure(flag, message):
    if not flag:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def put(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(data, encoding='utf-8', newline='')


def save(path, data):
    put(path, json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def copy(src, dst):
    dst.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(src, dst)
    if os.name != 'nt':
        dst.chmod(0o755 if src.stat().st_mode & 0o111 else 0o644)


def programs(windows, imu):
    result = {'QuickStart', 'CppQuickStart', 'ThreadedCapture', 'PointCloud',
              'DeviceManagement', 'Quality', 'RgbdOverlay'}
    if windows:
        result.add('Viewer')
    if imu:
        result.update(('Imu', 'CppImu'))
    return {'CxwlDepth' + p + ('.exe' if windows else '') for p in result}


def validate_modes(report):
    modes = report['modes']
    ensure([m['mode'] for m in modes] == MODES and
           all(m['stopped'] and m['released'] and m['single_generation'] and m['ply_matches_board_bytes']
               and m['depth_frames'] == m['board_clouds'] == m['quality_frames']
               and min(m['rgb_frames'], m['depth_frames'], m['valid_depth_pixels_max']) > 0
               for m in modes), 'Incomplete camera outputs')
    tx = report['transitions']
    ensure(tx['released'] and tx['distinct_generations'] == 8 and
           [s['operation'] for s in tx['steps']] == ['connect'] + ['switch']*5 + ['reconnect', 'restart']
           and [s['mode'] for s in tx['steps']] == [1, 2, 3, 4, 5, 6, 6, 6], 'Incomplete transitions')


def validate_motion(report, sha):
    ensure(report.get('passed') and report['library_sha256'] == sha, 'IMU runtime or capture mismatch')
    validate_modes(report)
    ensure(report.get('queue') == 256 and len(report['motion']) == 7, 'IMU modes or queue')
    for i, capture in enumerate(report['motion']):
        streams = capture['streams']
        ensure(len(streams) == (8 if i == 6 else 1), 'Incorrect generation count')
        ensure(all(s['rgb'] and s['depth'] and s['samples'] and s['valid']
                   and not s['gaps'] and not s['missing'] for s in streams), 'IMU gap or incomplete streams')
        status = capture['status']
        ensure(not any(status[k] for k in ('restarts','pipe_gaps','source_missing','dropped','queued','state')),
               'Incomplete motion shutdown or missing samples')
        ensure(status['received'] == status['dispatched'] + status['stop_discarded'], 'IMU counter mismatch')


def validate_windows(stage, camera, samples):
    product = load(ROOT/'sdk/product.json')
    sdk = stage/'SDK'
    runtime = sdk/'bin'
    sha = digest(runtime/'CxwlDepthSdk.dll')
    names = sorted(load(sdk/'runtime-components.json')['profiles']['STANDARD']['files'])
    rows = ''.join(f'{k}\t{digest(runtime/k)}\n' for k in names).encode()
    ensure(camera['dll_sha256'] == sha == samples['dll'] and
           camera['standard_runtime_sha256'] == hashlib.sha256(rows).hexdigest(), 'Windows runtime mismatch')
    ensure(camera['sdk_version'] == product['sdk_version'] and camera['abi_version'] == product['abi_version']
           and 'windows_build' in camera, 'SDK target mismatch')
    validate_modes(camera)
    ensure(samples['passed'] and samples['pointcloud_valid_points'] > 0 and samples['cpp_points'] == 1536
           and samples['rgbd_projected_points'] > 0, 'Missing application output')
    for key in ('QuickStart', 'CppQuickStart', 'PointCloud', 'RgbdOverlay'):
        app = samples['apps'][key]
        ensure(app['rc'] == 0 and digest(runtime / f'CxwlDepth{key}.exe') == app['sha'], key)
    return sha


def example_sources(src, dest, windows, imu):
    copy(src/'LICENSE', dest/'LICENSE')
    for p in ('SampleJson.h', 'SampleSupport.h') + (('ProductVersion.rc', 'DepthSdkVersion.h') if windows else ()):
        copy(src/'common'/p, dest/'common'/p)
    for key in ('c','cpp'):
        for p in (src/key).rglob('*'):
            if not p.is_file():
                continue
            rel = p.relative_to(src)
            if 'SelfTest' in rel.parts or p.stem == 'SelfTest' or (p.stem == 'Imu' and not imu):
                continue
            ensure(p.suffix in ('.cpp', '.c', '.h', '.json', '.ts', '.qm') or p.name == 'CMakeLists.txt',
                   f'Unknown example file {rel}')
            copy(p, dest/rel)
    cmake = (src/'CMakeLists.txt').read_text(encoding='utf-8')
    if windows:
        cmake = re.sub(r'(?ms)^if\(CXWL_BUILD_QT_VIEWER\).*?^endif\(\)\n?', '', cmake)
        cmake = re.sub(r'(?m)^option\(CXWL_BUILD_QT_VIEWER .*\n', '', cmake)
        cmake = re.sub(r'(?m)^.*(?:CxwlDepthSelfTest|offline example).*\n?', '', cmake)
    else:
        cmake = re.sub(r'(?ms)^add_executable\(CxwlDepthSelfTest .*?^install\(TARGETS CxwlDepthSelfTest [^\n]+\n?', '', cmake)
    if not imu:
        cmake = re.sub(r'(?m)^cxwl_example\(CxwlDepth(?:Cpp)?Imu .*\n', '', cmake)
    put(dest/'CMakeLists.txt', cmake.rstrip()+'\n')


def entry(root, windows, imu):
    if windows:
        command = 'CxwlDepthImu.exe --id' if imu else 'CxwlDepthDeviceManagement.exe connect-saved'
        # Applications with an explicit device store must not fall back to another camera.
        custom = (
            "if (!$env:CXWL_DEPTH_SAMPLE_ID) { Write-Host 'Set CXWL_DEPTH_SAMPLE_ID. See README.md'; exit 2 }; "
            "& .\\Example\\bin\\CxwlDepthImu.exe (Resolve-Path '.\\SDK\\bin').Path "
            "$env:CXWL_DEPTH_SAMPLE_STORE $env:CXWL_DEPTH_SAMPLE_ID; " if imu else
            "& .\\Example\\bin\\CxwlDepthQuickStart.exe board; ")
        # Read the ID as data in PowerShell. Do not interpolate terminal input in cmd.exe.
        text = ('@echo off\nsetlocal\npushd "%~dp0" || exit /b 1\n'
                'powershell.exe -NoLogo -NoProfile -Command "'
                "$ErrorActionPreference='Stop'; $p='.\\Example\\bin\\CxwlDepthDeviceManagement.exe'; "
                "if ($env:CXWL_DEPTH_SAMPLE_STORE) { " + custom + "exit $LASTEXITCODE }; "
                "$list=(& $p list | Out-String | ConvertFrom-Json); if ($LASTEXITCODE) { exit 1 }; "
                "$dev=@($list | Where-Object { $_.ready -and $_.selected }); "
                "if ($dev.Count -ne 1) { Write-Host 'Select a registered camera first. See README.md'; exit 2 }; "
                "Write-Host ('SDK ID  '+$dev[0].id); "
                f"& .\\Example\\bin\\{command} $dev[0].id; exit $LASTEXITCODE"
                '"\nset "status=%errorlevel%"\npopd\nif not defined CXWL_NO_PAUSE pause\nexit /b %status%\n')
        put(root/'StartCapture.cmd', text.replace('\n','\r\n'))
    else:
        target = 'CxwlDepthImu" --id' if imu else 'CxwlDepthDeviceManagement" connect-saved'
        put(root/'StartCapture.sh', '#!/bin/sh\nset -eu\nhere=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
            'if [ "$#" -ne 1 ] || [ -z "$1" ]; then\n'
            '  "$here/Example/bin/CxwlDepthDeviceManagement" list\n'
            '  echo "Usage: ./StartCapture.sh DEVICE_ID" >&2\n  exit 2\nfi\n'
            f'exec "$here/Example/bin/{target} "$1"\n')
        (root/'StartCapture.sh').chmod(0o755)

def start_page(platform, edition, product):
    win, imu = platform == 'windows-x64', edition == 'IMU'
    manager = r'.\Example\bin\CxwlDepthDeviceManagement.exe' if win else './Example/bin/CxwlDepthDeviceManagement'
    language = 'powershell' if win else 'bash'
    if win:
        setup = """使用 64 位 Windows。用 USB 数据线连接相机，在设备管理器中确认 RNDIS 网卡。
需要配置网卡时，在本目录打开管理员 PowerShell，输入相机的 16 位 USB 序号。

```powershell
$env:CXWL_DEPTH_USB_SERIAL = Read-Host '相机 USB 序号'
.\\Script\\configure_cxwl_depth_camera_usb.ps1 -Serial $env:CXWL_DEPTH_USB_SERIAL
```

网卡配置完成后，使用普通用户 PowerShell。也可以用 `Example/bin/CxwlDepthViewer.exe` 的「设备管理」登记相机并选择方向。Viewer 可预览 RGB、深度和点云，提供两档 48×32 模式。关闭 Viewer 后再运行采集程序。"""
        selector = "$env:CXWL_DEPTH_USB_SERIAL = Read-Host '相机 USB 序号'"
        capture = '在已登记设备列表中核对当前选择。双击根目录的 `StartCapture.cmd`，或在 PowerShell 执行 `.\\StartCapture.cmd`。如需切换相机，先执行 `.\\Example\\bin\\CxwlDepthDeviceManagement.exe select ID`。'
        capture += '\n\n如需使用单独的设备档案，可先在当前 PowerShell 把 `$env:CXWL_DEPTH_SAMPLE_STORE` 设为本机已登记档案的绝对路径。'
        capture += ('同时设置 `$env:CXWL_DEPTH_SAMPLE_ID` 为档案中的 SDK 设备 ID。' if imu else
                    '此时入口将通过 QuickStart 读取该档案中已选中的相机。')
        paths = '编译时加入 `SDK/include`，链接 `SDK/lib/CxwlDepthSdk.lib`。运行时使用 `SDK/bin` 中的 DLL 和插件子目录。不要只拷贝单个 DLL。使用 VS 2022 和 CMake 3.21 以上版本。'
        cmake = 'cmake -S Example -B ../cxwl-examples -G "Visual Studio 17 2022" -A x64\ncmake --build ../cxwl-examples --config Release'
        imu_c, imu_cpp = 'c/Imu/Imu.c', 'cpp/Imu/Imu.cpp'
        quick, cpp = 'c/QuickStart/QuickStart.c', 'cpp/QuickStart/CppQuickStart.cpp'
    else:
        setup = """适用于 Ubuntu 22.04。主机需支持 RNDIS、OpenSSL 3、相应架构的系统图形运行库和 C/C++ 运行库。保留符号链接，使用 `tar -xzf` 解压。相机通过 USB 枚举为独立网卡。只有配置网卡需要管理员权限。"""
        selector = """read -r -p '相机 16 位小写 USB 序号 ' CXWL_DEPTH_USB_SERIAL
export CXWL_DEPTH_USB_SERIAL
sudo sh Script/cxwl-usb-network configure "$CXWL_DEPTH_USB_SERIAL"
"""
        capture = '在包根目录运行 `./StartCapture.sh ID`，把 ID 换成上一步取得的 SDK 设备 ID。'
        paths = '使用 `SDK/include` 和 `SDK/lib`。保持 `cxwl`、`tls`、`cmake` 和 `pkgconfig` 的相对位置，保留共享库符号链接。使用 CMake 3.22 以上版本。'
        cmake = 'cmake -S Example -B ../cxwl-examples -DCMAKE_BUILD_TYPE=Release\ncmake --build ../cxwl-examples --parallel'
        quick, cpp = 'c/DepthSdkExample.c', 'cpp/CppQuickStart.cpp'
        imu_c, imu_cpp = 'c/Imu.c', 'cpp/Imu.cpp'
    suffix = '.exe' if win else ''
    prefix = '.\\Example\\bin\\CxwlDepth' if win else './Example/bin/CxwlDepth'
    examples = f"""- [C 双流示例](Example/{quick}) 获取彩色帧与米制径向深度。
- [C++ 双流示例](Example/{cpp}) 复制当前深度帧和同帧板端 XYZ。
- [配准示例](Example/cpp/RgbdOverlay/) 把 ToF 点投影到彩色图。随附外参对应顺时针 90°，用于接口接入。0° 装配另配标定文件。"""
    if imu:
        intro = '适合需要同时获取 RGB、ToF 和六轴惯性数据的应用。需要具备 IMU 的相机和支持该档位运动流的设备服务。'
        flow = f"""入口运行 `CxwlDepthImu`，在 48×32 普通模式中显式开启 IMU，收到同一代次的三路数据后显示帧数、样本数、采样率及缺口数，然后退出。也可直接运行以下任一示例。

```{language}
{prefix}Imu{suffix} --id ID
{prefix}CppImu{suffix} --id ID
{prefix}CppImu{suffix} --id ID --sync --imu-max-hz 500
{prefix}CppImu{suffix} --id ID --sync --rgb-hz 30 --imu-max-hz 500
```

只需要双流时运行 `{prefix}QuickStart{suffix} board`。使用自己的程序时先查 `imu_modes`，再调用 `CxwlDepth_ConfigureStreams` 选择 `CXWL_MOTION_IMU`。示例使用 256 批缓冲。请及时派发事件，按样本检查时间有效位，遇到缺口、重连或代次变化时重建连续积分状态。"""
        examples += f"""
- [C 三流示例](Example/{imu_c}) 订阅 RGB、深度与独立的 IMU 批次。
- [C++ 三流示例](Example/{imu_cpp}) 管理会话与回调对象的生命周期。"""
    else:
        intro = '适合获取 RGB、ToF、质量图及板端 XYZ 点云。带 IMU 的相机也可使用，基础版入口保持 IMU 关闭。'
        flow = f"""入口在收到 RGB 和深度帧后提示两路就绪并退出。运行 `{prefix}QuickStart{suffix} board` 可查看当前选中相机的视频和深度尺寸。"""
    return f"""# CXWL 深度相机 SDK · {EDITIONS[edition]}

{product['sdk_version']} · ABI v{product['abi_version']} · {PLATFORMS[platform]} · C / C++17 / Python / ROS 2 / C#

{intro}

[浏览手册](Doc/index.html) · [PDF 手册](Doc/API_REFERENCE.pdf) · [接口参考](Doc/API_REFERENCE.md) · [C 头文件](SDK/include/DepthSdk.h) · [C++ 封装](SDK/include/DepthSdk.hpp)

## 1. 连接相机

{setup}

## 2. 登记并取得设备 ID

本包用于支持 USB 登记的单 ToF 相机。首次登记时只连接目标设备，核对 `scan` 的结果与目标相机一致后再执行 `connect-usb`。同一系统用户已登记时可直接执行 `list`。请在包根目录运行。

```{language}
{selector.rstrip()}
{manager} scan
{manager} connect-usb
{manager} list
```

后续命令中的 `ID` 取自 `list` 输出中该相机的 `id` 字段。不要填写网卡名或 USB 序号。设备身份变化后请重新登记。使用整机证书接入的产品应选择与该系列证书匹配的版本。

## 3. 确认 ToF 方向

方向表示 ToF 相对 RGB 的物理安装角度。停采后运行 `{manager} profile ID` 查看设备能力与方向。已明确上报方向的相机采用设备值。其他相机按实物选择一条命令。

| 装配 | 操作 |
|---|---|
| 同向 | `{manager} profile ID 0` |
| 按约定顺时针 90° | `{manager} profile ID 90` |
| 未知 | 保持未知。需要清除已有本地设置时用 `{manager} profile ID clear` |

角度按设备保存在本机。设置不会旋转原始深度、XYZ 或 IMU 轴。方向未知时仍可获取原始数据，叠加配准需要正确的方向和匹配的标定。

## 4. 采集

{capture}

{flow}

SDK 支持 48×32、8×8 和 16×16，每种分普通和高精度两档。回调返回前复制需要的数据。切档和重连后按新的采集代次读取。退出前等待停采回执并释放会话。

深度回调给出径向距离 R，单位为米。需要光轴方向的深度 Z 时，用 `CxwlDepth_CopyDepthImage` 从同帧板端 XYZ 读取。运行 `{prefix}Quality{suffix} --depth-type z` 查看 Z，省略参数仍显示 R。{'Viewer 可在深度图上方切换径向距离和光轴深度。' if win else ''}

## 5. 开发与部署

{examples}

{paths}

```{language}
{cmake}
```

默认构建控制台示例。需要重新编译配准示例时，为 CMake 增加 `-DCXWL_BUILD_RGBD_OVERLAY=ON` 和对应架构的 Qt 6.11.1 安装路径 `-DCMAKE_PREFIX_PATH=...`。产品许可见 [LICENSE](LICENSE)，示例许可见 [Example/LICENSE](Example/LICENSE)，第三方声明见 [Licenses](Licenses/)。

## 6. 其他接入方式

在包根目录执行下列命令。将 `ID` 换成登记列表中的设备 ID。各工程可单独使用，按需安装相应依赖。详细用法见[开发手册](Doc/index.html)的「Python、ROS 2 和 C#」。

| 工程 | 用途 |
|---|---|
| [Python 源码](Example/python/bindings/) 与 [采集示例](Example/python/capture.py) | 读取 NumPy 数组、质量图和点云。另附 [OpenCV 显示](Example/python/opencv_view.py) 和 [Open3D 点云](Example/python/open3d_cloud.py) |
| [ROS 2 节点](Example/ros2/cxwl_depth_camera/) | 通过 `depth_output` 选择 `z`、`radial` 或 `both`，附启动文件、参数和 RViz 配置 |
| [C# 工程](Example/csharp/Capture/) | 使用 .NET 8 读取独立的彩色帧、深度帧和点云 |

```{language}
{'python' if win else 'python3'} -m pip install ./Example/python/{sdk_extensions.wheel_name(product['sdk_version'])}
{'python' if win else 'python3'} Example/python/capture.py --id ID --depth-type z
dotnet run --project Example/csharp/Capture -- SDK/{'bin' if win else 'lib'} --id ID --depth-type z
```

{'三流采集可运行 [Python IMU 示例](Example/python/imu.py)，C# 命令末尾可加 `--imu`，ROS 2 启动时可用 [IMU 参数文件](Example/ros2/cxwl_depth_camera/config/imu.yaml)。采集服务支持 SYN1 时，C、C++、Python 和 C# 示例加 `--sync` 开启三路同步。彩色默认 15 Hz，可加 `--rgb-hz 30`。两档均约每秒输出 15 组，30 Hz 时另有不带配对深度的中间彩色帧。独立 IMU 默认 1000 Hz，可加 `--imu-max-hz 500` 调整。ROS 2 启动时用 `synchronized:=true`，彩色 30 Hz 时加 `rgb_hz:=30 color_max_fps:=0`。独立 IMU 默认 500 Hz，可用 `imu_max_hz:=1000` 调整，不影响组内匹配。' if imu else '以上示例默认采集 RGB 和 ToF。'}
"""


def build_files(stage, root, platform, edition, manual):
    product = load(ROOT/'sdk/product.json')
    ensure(not root.exists(), f'Refusing to replace {root}')
    win, imu = platform == 'windows-x64', edition == 'IMU'
    for h in HEADERS:
        ensure((stage/'SDK/include'/h).read_bytes() == (ROOT/'sdk'/h).read_bytes(), f'Stale header {h}')
    copy(ROOT/'LICENSE', root/'LICENSE')
    expected = programs(win, imu)
    if win:
        for folder in ('cmake', 'lib', 'include'):
            shutil.copytree(stage/'SDK'/folder, root/'SDK'/folder)
        for file in ('CMakeLists.txt', 'runtime-components.json'):
            copy(stage/'SDK'/file, root/'SDK'/file)
        components = load(stage/'SDK/runtime-components.json')['profiles']
        for name in set().union(*(profile['files'] for profile in components.values())):
            ensure('..' not in Path(name).parts and not Path(name).is_absolute(), name)
            copy(stage/'SDK/bin'/name, root/'SDK/bin'/name)
        for name in expected:
            copy(stage/'SDK/bin'/name, root/'SDK/bin'/name)
        for name in ('configure_cxwl_depth_camera_usb.ps1', 'verify-sdk.ps1', 'generate_runtime_components.py'):
            copy(stage/'Script'/name, root/'Script'/name)
        shutil.copytree(root/'SDK/bin/licenses', root/'Licenses')
    else:
        shutil.copytree(stage/'SDK', root/'SDK', symlinks=True)
        copy(stage/'Script/cxwl-usb-network', root/'Script/cxwl-usb-network')
    for name in expected:
        copy(stage/'Example/bin'/name, root/'Example/bin'/name)
    example_sources(stage/'Example', root/'Example', win, imu)
    sdk_extensions.install(root, edition, product['sdk_version'])
    for name in ('index.html', 'API_REFERENCE.md', 'API_REFERENCE.pdf'):
        copy(manual/name, root/'Doc'/name)
    for name in ('SDK/include/DepthSdk.h', 'SDK/include/DepthSdk.hpp', 'Doc/API_REFERENCE.md'):
        ensure((root/name).stat().st_size > 10000, name)
    entry(root, win, imu)
    put(root/'README.md', start_page(platform, edition, product))
    return dict(sdk_version=product['sdk_version'], abi_version=product['abi_version'], platform=platform,
                edition=edition, audience='customer', entry='StartCapture.cmd' if win else 'StartCapture.sh',
                streams=['RGB', 'ToF'] + (['IMU'] if imu else []),
                exported_functions=len(public_names(root)))


def public_names(root):
    h = (root/'SDK/include/DepthSdk.h').read_text(encoding='utf-8')
    return set(re.findall(r'CXWL_DEPTH_CALL\s+(CxwlDepth_\w+)\s*\(', h))

def hash_map(root):
    return {p.relative_to(root).as_posix(): digest(p) for p in sorted(root.rglob('*'))
            if p.is_file() and p.relative_to(root).as_posix() not in ('sdk-manifest.json','SHA256SUMS')}


def audit(root):
    meta = load(root/'sdk-manifest.json')
    win = meta['platform']=='windows-x64'
    imu = meta['edition']=='IMU'
    ensure(meta['platform'] in PLATFORMS and meta['edition'] in EDITIONS and meta['audience']=='customer',
           'Unknown package')
    expected = programs(win, imu)
    ensure({p.name for p in (root/'Example/bin').iterdir()} == expected, 'Wrong sample set')
    if win:
        ensure({p.name for p in (root/'SDK/bin').glob('*.exe')} == expected, 'Wrong application set')
        for spec in load(root/'SDK/runtime-components.json')['profiles'].values():
            ensure(sum((root/'SDK/bin'/name).stat().st_size for name in spec['files']) == spec['bytes'],
                   'Runtime component mismatch')
    else:
        ensure((root/'StartCapture.sh').stat().st_mode & 0o111, 'Entry needs execute permission')
    ensure((root/meta['entry']).is_file(), 'Missing entry')
    if tuple(map(int, meta['sdk_version'].split('.'))) >= (3, 3, 0):
        sdk_extensions.audit_extensions(root, meta['edition'], meta['sdk_version'])
    hdr = public_names(root)
    doc = (root/'Doc/API_REFERENCE.md').read_text(encoding='utf8')
    functions = re.findall(r'^## (CxwlDepth_\w+)(?: \((?:buffer|Alloc)\))?$', doc, re.M)
    ensure(len(functions) == meta['exported_functions'] == len(hdr) and set(functions)==hdr, 'API manual mismatch')
    ensure((root/'Doc/API_REFERENCE.pdf').read_bytes().startswith(b'%PDF-'), 'Manual missing')
    files = hash_map(root)
    ensure(meta['sha256'] == files, 'Package checksums differ')
    ensure({p.name for p in (root/'Doc').iterdir()} == {'index.html', 'API_REFERENCE.md', 'API_REFERENCE.pdf'},
           'Unexpected documentation')
    ensure(not win or not (root/'SHA256SUMS').exists(), 'Unexpected Windows checksum file')
    links = 0
    for name in [*files,'sdk-manifest.json']:
        path = root/name
        ensure(path.resolve().is_relative_to(root.resolve()) and not BANNED.search(name)
               and not name.lower().endswith(('.pdb','.key','.pem','.pfx','.dpapi','.log','.private.json',
                                                'devices.json','.pyc','.dmp','.pgm','.ply','.zip','.tar')),
               'Unexpected file '+name)
        if path.suffix.lower() == '.json':
            load(path)
        if path.suffix.lower() in TEXT:
            content = path.read_bytes()
            if content.startswith(b'\x7fELF'):
                continue
            decoded = content.decode('utf-8-sig')
            # Neither a PowerShell cmdlet nor a third-party component name is lab evidence.
            check_text = re.sub(r'\bTest-Path\b', '', decoded)
            if path.suffix == '.spdx':
                check_text = re.sub(r'(?i)\btests?\b', '', check_text)
            match = BANNED.search(check_text)
            if match:
                raise ValueError(f'Non-customer text in {name}, line {decoded[:match.start()].count(chr(10))+1}: {match.group()}')
            if path.suffix.lower() == '.md':
                for link in re.findall(r'\]\(([^)]+)\)', decoded):
                    if link.startswith(('#','https://','http://')):
                        continue
                    dst=(path.parent/link.split('#')[0].strip('<>')).resolve()
                    ensure(dst.is_relative_to(root.resolve()) and dst.exists(), 'Missing link '+link)
                    links += 1
    return dict(files=len(files), public_exports=len(hdr), applications=len(expected),
                edition=meta['edition'], platform=meta['platform'], markdown_links=links)


def finish(root, meta):
    save(root/'sdk-manifest.json', dict(meta, sha256=hash_map(root)))
    return audit(root)


def windows(args):
    stage = args.stage.resolve()
    camera, samples = load(args.camera), load(args.samples)
    sha = validate_windows(stage, camera, samples)
    if args.edition == 'IMU':
        validate_motion(load(args.motion), sha)
        for k in ('Imu', 'CppImu'):
            v = samples['apps'][k]
            ensure(v['rc']==0 and min(v['rgb'], v['depth'], v['samples'])>0 and v['gaps']==0 and
                   v['hz']>=1704 and v['samples']>=3456 and
                   digest(stage/f'SDK/bin/CxwlDepth{k}.exe') == v['sha'], 'IMU sample mismatch')
    out = args.output.resolve()
    ensure(not out.exists(), 'Choose an empty destination')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix='cxwl-') as temp:
        root = Path(temp)/'Windows-x64'
        meta = build_files(stage, root, 'windows-x64', args.edition, args.manual)
        print(json.dumps(finish(root, meta)))
        root.rename(out)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('stage','output','manual','camera','samples'):
        p.add_argument('--'+key, type=Path, required=True)
    p.add_argument('--motion', type=Path)
    p.add_argument('--edition', choices=EDITIONS, required=True)
    args = p.parse_args()
    if args.edition=='IMU' and not args.motion:
        p.error('IMU edition requires a matching capture report')
    windows(args)
