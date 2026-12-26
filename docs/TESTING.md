# 本地验证

## GitHub Actions

目标为 main 的 PR 和合并后的 main 提交运行 SDK 构建与离线验证。检查使用 GitHub 托管的 Windows Server 2022 x64、Ubuntu 22.04 x64 和 Ubuntu 22.04 ARM64 runner。PR 测试以与 main 合并后的代码为准，任务日志和保留七天的验证摘要可用于定位失败。

Windows 使用 VS 2022 和固定的 Qt/MSBuild 归档，构建解决方案并运行 ABI、桌面回归和从暂存目录构建的随包样例。Linux 在两个架构上分别从已校验的源码构建 Qt 和 FFmpeg，运行 CTest、SDK ABI、JSON 和样例验证。CI 暂存目录用于离线消费端测试。发布所需的 RV1103 实机验收仍按下文在对应架构执行。

## CX101 客户设备联调（开发预览）

- 为 Windows x64、Linux x86-64 和 ARM64 分别核对 55 个导出、ABI v3、本地档案兼容与离线禁用检查。旧版已发布包的导出数量按各自版本验证。
- `tests/test_cx101_loopback.py` 是工位隔离夹具的 ABI 客户端。只能使用专门编译的回环库和一次性测试信任根。分别测试空档案、256 条旧档案、换机、过期扫描、重复使用、六档停采、受限维护与校正。测试材料留在受控工位，不随 SDK 分发。
- 正式联调需在已配置网卡、无旧档案的系统上使用已签发客户相机。先运行 `CxwlDepthDeviceManagement attached` 核对标签和能力，再按号连接并验收六档。实测多机、陌生系统、断电重连、维护和经明确授权的白场校正。另行检查工程版和历史 CX2 设备不能冒充已签发客户机。
- 严格区分合成输入或仿真、实机回执与物理精度。回环验证无法替代相机断电、恢复入口、实际帧或成像质量验收。

## 单机接入验收

每个平台接入一台 RV1103。相机 `usb0` 的 IPv4 地址应为 `172.32.0.93/16`，USB 重枚举后复核该地址。按机身序号配置主机 USB 网卡，在空档案下扫描、登记，取得 RGB 和深度，再停止采集并释放。发布验收继续用同一台相机执行下文的六档、切档和重连检查。两台相机的选机与并发采集为可选验证。

## Windows x64

构建环境见 [项目首页](../README.md)。每次验收选用新的输出目录。正常构建后，使用下列命令验证 ABI 并构建带测试入口的桌面程序。

```powershell
python -B tests/test_depth_sdk_abi.py --dll x64/Release/CxwlDepthSdk.dll --output x64/validation/abi
./tools/build_desktop.ps1 -Configuration Release -Validation
python -B tools/run_offline_tests.py --configuration Release --qt-root $env:CXWL_QT_ROOT --local-runtime --output x64/validation/desktop
```

实机使用独立的相机档案。验证首次接入时，从空档案用设备管理示例扫描并登记，再将 `$profilePath` 指向登记后的档案。依赖 Python、NumPy 和 Pillow。从当前目录运行以下命令。

```powershell
python -B tools/validate_sdk_live_outputs.py --development-runtime --runtime x64/Release --registry $profilePath --output x64/validation/camera --all-modes --transitions --seconds 2
```

实测检查视频、深度、同帧质量图、板端 XYZ、PLY 字节、六档切换和释放。校正工具可用 `--check --serial <序列号> --device-store <档案>` 只读查询。可选双机检查在两个独立进程中分别选择各自登记的相机。

配准示例的离线基准为原生 ToF 点 `(0, 0, 1) m` 投到 RGB 像素 `(1256.623857, 687.355004)`。Windows、Linux x64 和 ARM64 分别运行其随包二进制，用 `--save` 实测 2304×1296 PNG、有效投影点数和退出码。Linux 的 `validate_live.sh` 将点数及样例二进制 SHA-256 写入 `samples.json`。

## Linux x86-64 与 ARM64

按 [Linux 接入说明](DEPTH_SDK_LINUX.md) 为两架构分别构建并安装一份待验运行目录。`ctest` 检查 C++ 封装与 Linux 主机授权文件的重开、权限和符号链接拒绝。`board_stream_freshness` 使用本地 TCP 回包验证深度迟到后的取帧顺序，检查重复帧不会再次触发回调、倒退的序号或时间戳会触发错误。使用对应架构的 Ubuntu 22.04 用户空间运行以下命令。离线入口需要 Python 3、支持 Draft 2020-12 的 jsonschema、C/C++ 编译器、CMake、pkg-config 和 binutils。CI 在独立 Python 环境中使用 jsonschema 4.26.0。

```bash
ctest --test-dir "$build" --output-on-failure
python3 -B tools/linux/validate_offline.py --arch x64 --stage "$stage" --output "$work/offline"
```

ARM64 将 `--arch` 改为 `arm64`。离线验收校验 ELF 架构、依赖与导出，重建随包样例，并实际运行 SDK 自检、ABI v3、JSON、C99/C11 pkg-config 客户端及离线禁用 USB 扫描检查。

在对应架构的 Linux 系统接入已授权 RV1103，按机身序列号配置 USB 网卡。实机使用隔离登记与授权目录，需要 Python 3、NumPy 和 Pillow。

```bash
bash tools/linux/validate_live.sh "$stage" "$work/live" 12
```

验收覆盖六档 RGB、径向深度、同帧质量图、板端 XYZ 和二进制 PLY，复核切换、重连、停采后重启及每次释放。另运行随包 PointCloud 和 CppQuickStart，核对 PGM、PLY 和 48×32 点位。各架构各自记录动态库与完整运行时 SHA-256。

## IMU 回归

在配套的独立运行库中运行原 ABI 测试。Linux CTest 包含 imu_decoder，Windows 可用 C++17 编译运行 tests/ImuDecoderTests.cpp。覆盖跨 24 位回绕、预热、时间边界、SI 换算、坏计数、断续和乱序拒绝。

实机使用 tools/validate_sdk_motion.py，指定 --runtime、--registry 和空的新 --output 路径。--registry 指向只供测试的档案副本，活动设备必须是本次验收目标。旧服务使用 --legacy 核对零掩码及拒绝显式开启。新服务使用 --modes 1 2 3 4 5 6 --transitions 检查六档、F6、SNR、有效图、板端同帧 XYZ、PLY、代次、停采和重连。另用 --slow 验证短队列压力，用 --seconds 120 验证连续采样。默认双流对照使用 tools/validate_sdk_live_outputs.py。场景数据和档案仅保留在本机验收目录，禁止提交。
