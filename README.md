# CXWL 深度相机 SDK

**SDK 3.4.0 · C ABI v3 · C++17**　支持 Windows x64、Linux x86-64 和 Linux ARM64，适用于 RV1103 + RGB + 单 ToF 相机。相机支持 IMU 时，可在同一会话中获取六轴数据。

[Windows 接入](docs/DEPTH_SDK_WINDOWS.md) · [Linux 接入](docs/DEPTH_SDK_LINUX.md) · [公开 C 接口](sdk/DepthSdk.h) · [C++ 封装](sdk/DepthSdk.hpp) · [C/C++ 示例](sdk/examples) · [版本记录](tools/sdk_package/CHANGELOG.md)

[径向距离 R 与光轴深度 Z](docs/sdk/data.md) · [Python、ROS 2 和 C# 接入](docs/sdk/integrations.md) · [Python 源码](sdk/bindings/python) · [ROS 2 节点](sdk/bindings/ros2/cxwl_depth_camera) · [C# 工程](sdk/bindings/csharp)

## 选择 SDK

先按应用需要的数据选择版本，再按运行应用的电脑或开发板选择平台。

| 相机和应用需求 | 版本 | 采集入口的行为 |
|---|---|---|
| RV1103 + RGB + ToF，获取彩色、深度、质量图或点云 | 基础版 `Base` | 开启 RGB 和 ToF |
| 同款相机带 IMU，只使用图像和深度 | 基础版 `Base` | 保持 IMU 关闭 |
| 同款相机带 IMU，需要加速度和角速度 | IMU 适配版 `IMU` | 显式开启三流，另附 C 和 C++ 六轴示例 |

例如，**RV1103 + SC3336 + TMF8829 + LSM6DS3TR-C** 可以选择两版。两版在同一平台共用核心库与公开头文件。自行编写的程序默认关闭 IMU。三流还需相机固件支持，先确认目标档位在 `imu_modes` 中。[六轴 IMU 接入](docs/sdk/motion.md)

需要逐帧获取同组 RGB、ToF 和 IMU 时，使用支持 SYN1 的采集服务，按[三路同步](docs/sdk/motion.md#三路同步)开启。同步时彩色图默认 15 Hz，可选 30 Hz。两种设置均约每秒输出 15 组，30 Hz 时另有不带深度的中间彩色帧。独立 IMU 回调默认 1000 Hz，ROS 2 的 `imu/data_raw` 默认 500 Hz。修改输出频率不影响组内匹配。原有双流和独立 IMU 程序保留原采集方式。

| 应用运行平台 | 压缩包文件名后缀 | 登记后从包根目录启动 |
|---|---|---|
| Windows x64 | `Windows-x64.zip` | 双击 `StartCapture.cmd` |
| Ubuntu 22.04 x86-64 | `Linux-x86-64.tar.gz` | `./StartCapture.sh ID` |
| Ubuntu 22.04 ARM64 | `Linux-ARM64.tar.gz` | `./StartCapture.sh ID` |

本地交付目录的 `00-SDK选型指南.md` 列出六个压缩包。文件名为 `CXWL-Depth-SDK-<版本号>-<Base 或 IMU>-<平台后缀>`。Linux 用 `uname -m` 确认主机架构，`x86_64` 和 `aarch64` 分别对应上表两种 Linux 包。`ID` 取自设备管理示例输出的登记记录。已发布版本和附件见 [GitHub Releases](https://github.com/QinChen1998/Cxwl-Depth-Camera-SDK/releases)。

## 首次接入

1. 按包内 `README.md` 配置相机 USB 网卡，登记并选中设备。USB 直连服务使用相机地址 `172.32.0.93/16` 和 TCP 端口 8943。[登记与迁移](docs/sdk/usb.md)
2. 停采后运行 `CxwlDepthDeviceManagement profile ID` 查看设备能力和 ToF 相对 RGB 的安装角度。优先采用相机上报值。未上报时仅对已确认的设备追加 `0` 或 `90`，分别表示同向和顺时针 90°。未知时保留原生数据。Windows 也可在 Viewer 的「设备管理」中设置。[设备能力与安装角度](docs/sdk/device_profiles.md)
3. 运行上表中的采集入口。SDK 提供 48×32、8×8、16×16 各普通和高精度两档。Viewer 提供 48×32 两档。点云使用板端同帧 XYZ。要将点云叠加到彩色图，请使用与装配匹配的标定参数。[配准示例](docs/sdk/registration.md)随附顺时针 90° 参考外参。

## 从 3.1.2 迁移与后续维护

- 3.4.0 保留 3.3.0 的 C 导出和原有采集方式。三路同步需要配套的 IMU 硬件和采集服务。相机不支持所选同步方式时返回 `CXWL_DEPTH_UNAVAILABLE`，应用可在停采且空闲后重新选择独立流。

- 3.3.0 沿用 ABI v3 和 3.2.0 的 59 个 C 导出。原双流调用顺序、径向深度与停采回执语义保持不变。按帧选择 R 或 Z 使用头文件内联函数，无需改动已有调用。使用随附封装时部署配套的运行库。采集异常后先确认旧会话已释放，再由所有者线程调用 `CxwlDepth_Reconnect`。[会话与回调](docs/sdk/lifecycle.md)
- 后续功能从 `main` 开发，以 [sdk/product.json](sdk/product.json) 为版本依据。按主机平台构建，用应用入口和示例区分版本。安装角度、外参和 IMU 选流各自独立。新增机型先补齐[能力解析和平台适配](docs/ARCHITECTURE.md#产品配置与扩展)及[配置回归](docs/TESTING.md#统一-sdk-配置回归)。
- 当前仅支持 RV1103 单 ToF。RV1126 与 RV1103B 双 ToF 仅预留接口。按整机号连接的 CX3 需要对应的信任根和配套设备，详见[项目结构](docs/ARCHITECTURE.md)。
- 合入 `main` 后单独按[构建与分发流程](docs/SOURCE_DISTRIBUTION.md)准备客户包。固件、登记档案、内部工具和实机记录留在本地。[贡献与发布规则](CONTRIBUTING.md)

## Windows 本地构建

需要 VS 2022 v143、Windows SDK 10.0.22621.0、Qt VS Tools 和 Qt 6.11.1 MSVC x64。使用构建脚本还需要 PowerShell 7。

在项目根目录创建 `QtDevelopment.local.props`，将下面的示例路径改为本机包含 `bin\qmake.exe` 的 Qt 套件目录。Viewer、SDK 和 RGB 校正工具共用这份本地配置。

```xml
<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup>
    <QtInstall>C:\Qt\6.11.1\msvc2022_64</QtInstall>
  </PropertyGroup>
</Project>
```

也可以设置用户环境变量 `CXWL_QT_ROOT` 并重启 Visual Studio。若同时配置，项目优先使用环境变量。打开或重新加载解决方案后，选择 `Release | x64` 并生成解决方案。

如需构建并部署运行依赖，从项目根目录运行：

```powershell
./tools/build_desktop.ps1 -Configuration Release
./START_RELEASE.cmd
```

[Visual Studio 解决方案](<Cxwl Depth Camera.sln>) 包含 C SDK、C 示例、桌面 Viewer 和独立 RGB 校正工具。输出在 `x64/Release`。使用 [Windows SDK 接入说明](docs/DEPTH_SDK_WINDOWS.md) 和 [C/C++ 示例](sdk/examples) 开始开发。公开入口为 [DepthSdk.h](sdk/DepthSdk.h)，点云在深度回调内通过 `CxwlDepth_GetFramePointCloud` 取得。

## Linux 构建与集成

Linux 以 Ubuntu 22.04 x86-64 和小端 ARM64 为验收基线。使用 CMake 构建 `libCxwlDepthSdk.so.3`，客户程序可通过 CMake 或 pkg-config 集成。Linux 基础版提供七个独立 C/C++ 示例，IMU 适配版提供九个。两版都有 USB 网卡配置入口。[Linux SDK 接入说明](docs/DEPTH_SDK_LINUX.md)

三个平台均提供独立的 `CxwlDepthRgbdOverlay` 示例和参考标定 JSON，可将原生 ToF 点云投影到彩色图并保存。Windows 还提供实时叠加预览。 [示例源码](sdk/examples/RgbdOverlay) · [内外参与配准步骤](docs/sdk/registration.md)

- [项目结构与构建材料](docs/ARCHITECTURE.md)
- [离线及实机验证](docs/TESTING.md)
- [点云录制与读取](docs/POINT_CLOUD_RECORDING.md)
- [独立 RGB 校正工具](docs/sdk/rgb_lsc.md)
- [第三方许可](docs/OPEN_SOURCE_LICENSES.md)
- [提交、PR 与发布规则](CONTRIBUTING.md)
