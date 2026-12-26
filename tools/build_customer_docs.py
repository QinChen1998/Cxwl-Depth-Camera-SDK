"""Render the customer API surface from the public reference, without lab appendices."""
import argparse
import html
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote

from build_sdk_pdf import build

ROOT = Path(__file__).resolve().parents[1]
GUIDE = r"""<!-- pagebreak -->

## 采集与配准

先按 `README.md` 配置相机网卡。首次登记时只连接目标相机，在 `Example/bin` 中使用 `CxwlDepthDeviceManagement scan` 核对设备，执行 `connect-usb` 登记。再执行 `CxwlDepthDeviceManagement list`，记下所选设备的 `id`。SDK 设备 ID、USB 序号和整机序列号分别用于选择档案、定位网卡和整机证书接入。

### 从包根目录开始采集

| 主机 | 启动命令 | 参数 |
|---|---|---|
| Windows x64 | `.\StartCapture.cmd` | 使用当前已选择的相机 |
| Linux x86-64 / ARM64 | `./StartCapture.sh ID` | 将 ID 替换为登记列表中的设备 ID |

基础版采集 RGB 与 ToF。IMU 适配版的启动入口显式开启六轴数据，保留双流示例。自编程序默认关闭 IMU，请先查询 `imu_modes`，再用 `CxwlDepth_ConfigureStreams` 选择数据流。两个三流示例使用 256 批缓冲，SDK 默认值为 64 批。

### 对齐深度和彩色图

相机已上报 ToF 相对 RGB 的物理安装方向时采用设备值。未上报时只为当前设备设置已确认的 0° 或顺时针 90°。方向未知时仍可读取原始帧和同帧 XYZ。

配准示例将 48×32 普通模式的板端 XYZ 投影到 2304×1296 彩色图。随附参考外参对应顺时针 90° 装配。0° 需要独立的标定文件。使用本机标定时增加 `--calibration camera.json`。修改方向字段不会旋转原始帧，也不会重算外参。

在 `Example/bin` 中运行 `CxwlDepthRgbdOverlay --save overlay.png` 保存叠加图。Windows PowerShell 在程序名前加 `.\`，Linux 加 `./`。点云仍保持 ToF 坐标系。

## 部署与排障

Windows 使用 `SDK/include`、`SDK/lib/CxwlDepthSdk.lib` 和 `SDK/bin`。保留运行库的插件子目录。Viewer 提供两档 48×32 模式。Linux 使用对应架构的 `SDK/include` 和 `SDK/lib`，保留符号链接、`cxwl` 和 `tls` 子目录。

| 现象 | 处理 |
|---|---|
| 设备正忙 | 关闭占用相机的 Viewer 或其他采集程序。同一进程只持有一个采集会话。 |
| 没有 IMU 数据 | 确认硬件、固件和所选档位支持 IMU，检查订阅和时间有效位。无支持时只请求 RGB 与 ToF。 |
| 会话进入 ERROR | 恢复链路，核对同一台相机和登记身份，确认旧会话已释放。再在所有者线程调用 `CxwlDepth_Reconnect` 并检查新代次。 |
| 回调积压或样本有缺口 | 持续派发事件，回调内只复制所需数据，写盘和计算放在回调外。缺口或代次变化后重建惯性积分状态。 |
"""

CSS = """
:root{color-scheme:light;--navy:#102a40;--teal:#087263}
*{box-sizing:border-box}body{margin:0;color:#182f41;font:16px/1.75 'Segoe UI','Microsoft YaHei',sans-serif}
header{background:var(--navy);color:white;padding:1.1rem 5vw;font-weight:bold;letter-spacing:.05em}
nav{position:sticky;top:0;z-index:1;background:#edf7f6;display:flex;gap:1.25rem;padding:.65rem 5vw;overflow:auto;white-space:nowrap}
main{margin:auto;max-width:1070px;padding:1rem 5vw 5rem}h1,h2,h3,h4{scroll-margin-top:5rem;line-height:1.45;overflow-wrap:anywhere}
h1{font-size:1.8rem}h2{border-top:1px solid #d1dce1;padding-top:1.4em;margin-top:2.1em;font-size:1.35rem;color:var(--teal)}
a{color:#006a63;text-underline-offset:3px}a:hover{color:#883e00}table{width:100%;border-collapse:collapse;font-size:.94rem;display:block;overflow:auto}
td,th{text-align:left;padding:.55em .85em;border:1px solid #d3dfe5;min-width:6em}
th{background:#eaf3f7}tr:nth-child(even){background:#f8fafb}code{font: .91em/1.7 Consolas,monospace;overflow-wrap:anywhere}
:not(pre)>code{background:#eef4f8;padding:.12em .25em}pre{padding:1em;overflow:auto;border-radius:6px;background:#102a40;color:#eff}
@media print{nav,header{display:none}main{padding:0}pre{color:black;background:white;white-space:pre-wrap}}
"""

def render(path):
    script = "(ConvertFrom-Markdown -Path $env:CXWL_MANUAL_PATH).Html"
    import os
    body = subprocess.check_output(["pwsh", "-NoProfile", "-Command", script],
                                   env=dict(os.environ, CXWL_MANUAL_PATH=str(path)), encoding="utf-8")
    # Use portable heading IDs, matching the Markdown links in each API index.
    taken = set()
    def heading(m):
        title = html.unescape(re.sub('<[^>]+>', '', m[2])).strip().lower()
        mark = re.sub(r'[^\w \-\u3400-\u9fff]', '', title).replace(' ', '-')
        prefix, count = mark, 0
        while mark in taken:
            count += 1
            mark = f"{prefix}-{count}"
        taken.add(mark)
        return f'<h{m[1]} id="{mark}">{m[2]}</h{m[1]}>'
    body = re.sub(r'<h([1-6])[^>]*>(.*?)</h\1>', heading, body)
    nav = ''.join(f'<a href="#{slug}">{name}</a>' for slug, name in
                  [('选择连接方式','连接'),('接口索引','接口索引'),('结构体成员','结构体'),('枚举值','枚举'),
                   ('径向距离-r-与光轴深度-z','R 与 Z'),('设备能力与-tof-安装角度','安装方向'),('六轴-imu-采集','六轴 IMU'),
                   ('python-采集','Python'),('ros-2-节点','ROS 2'),('c-采集','C#'),
                   ('采集与配准','配准'),('部署与排障','部署与排障')])
    missing = {unquote(anchor) for anchor in re.findall('href="#([^"]+)"', nav+body)} - taken
    if missing:
        raise ValueError(f"Unknown link targets {sorted(missing)[:10]}")
    return ('<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>CXWL 深度相机 SDK · 开发手册</title><style>'+CSS+'</style>'
            '<header>CXWL &nbsp; / &nbsp; 深度相机 SDK &nbsp; / &nbsp; 开发手册</header><nav>'+nav+'</nav>'
            '<main>'+body+'</main></html>')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--font', type=Path, default=Path('C:/Windows/Fonts/msyh.ttc'))
    parser.add_argument('--bold', type=Path, default=Path('C:/Windows/Fonts/msyhbd.ttc'))
    args = parser.parse_args()
    version = json.loads((ROOT/'sdk/product.json').read_bytes())
    ref = args.source.read_text(encoding='utf-8')
    block = ref[ref.index('## 选择连接方式'):ref.index('## 用内参和外参将 ToF 深度配准到彩色图')]
    block = block.replace('实测标定', '逐机标定').replace('两份示例都', 'IMU 适配版的两份示例都')
    block = block.replace('](#用内参和外参将-tof-深度配准到彩色图)', '](#采集与配准)')
    block = block.replace('详细调用见 C 和 C++ 的', '详细调用见 IMU 适配版中 C 和 C++ 的')
    for heading in ('### 径向距离 R 与光轴深度 Z', '## Python、ROS 2 和 C#', '#### 选机与输出',
                    '#### 订阅、录制与回放', '### C# 采集'):
        block = block.replace(f'\n{heading}\n', f'\n<!-- pagebreak -->\n\n{heading}\n')
    public = (ROOT/'sdk/DepthSdk.h').read_text(encoding='utf-8')
    symbols = sorted(re.findall(r'CXWL_DEPTH_CALL\s+(CxwlDepth_\w+)\s*\(', public))
    functions = sorted(re.findall(r'^## (CxwlDepth_\w+)(?: \((?:buffer|Alloc)\))?$', block, re.M))
    if not symbols or functions != symbols:
        raise ValueError('Unexpected public header or reference')
    platform = "Windows x64、Linux x86-64 和 Linux ARM64"
    doc = ('# CXWL 深度相机 SDK · 开发手册\n\n'
           f'SDK {version["sdk_version"]} · ABI v{version["abi_version"]} · {platform} · {len(symbols)} 个公开函数\n\n'
           + block.rstrip() + '\n\n' + GUIDE)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    md = out/'API_REFERENCE.md'
    md.write_text(doc,encoding='utf-8')
    (out/'index.html').write_text(render(md), encoding='utf-8')
    build(md, out/'API_REFERENCE.pdf', args.font, args.bold, platform=platform, edition='USB 直连')
    print(len(symbols), 'public APIs')

if __name__ == '__main__':
    main()
