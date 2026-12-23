# V1.3.3 构建与验证

从本仓库的 `feat/rv1103-rgb-tof-middleware` 分支检出，命令工作目录为 `tools/rv1103-middleware/`。参考代码版本为 [789d44a](https://github.com/Alert123456/Technology/commit/789d44a20e934a85be1f6d59a997cac59f1c66e2)。本目录独立构建，不需要编译仓库根目录的桌面 SDK，也不依赖上位机分支。

## 板端

使用 Ubuntu 22.04 或 WSL，准备与 RV1103 固件匹配的 Luckfox ARM uClibc 硬浮点交叉工具链。默认工具链目录为 `/opt/luckfox-pico-sdk/tools/linux/toolchain/arm-rockchip830-linux-uclibcgnueabihf/bin/`。自定义安装可设置 `CC`、`CXX`、`AR` 的绝对路径。

从授权使用的 Luckfox / Rockchip 媒体 SDK 准备以下布局。已有 V1.3.3 完整交付包时，可直接把 SDK_DROP 指向其中的 sdk_drop 目录。不要用桌面或 ARM64 版本的库代替。外部开发包和第三方动态库不纳入此分支。

```text
$SDK_DROP/
├── rkmpi/
│   ├── include/    # rk_mpi_sys.h、rk_mpi_vi.h、rk_mpi_venc.h、rk_mpi_mb.h 及依赖
│   └── lib/
│       ├── librockit.so
│       └── librga.so
└── mpp/lib/librockchip_mpp.so.0
```

```sh
export SDK_DROP=/path/to/sdk_drop
sh build.sh
ls -l board/bin/ board/calibration/lsc_probe
```

默认在 `board/bin/` 生成 tri_config、tof_sync_driver、tri_imu、tri_control、tri_consumer、lsc_raw 和 lsc_fit，另生成 `board/calibration/lsc_probe`。指定 `OUTPUT_BIN` 时，8 个程序都写入该目录，适合隔离复编，不更新部署目录。

试拍工具保留与原发布程序对应的独立 [RKAIQ 试拍源码](../src/lsc/trial/)，仅该工具定义 SC3336_LSC_PROBE，读取临时候选 IQ。正常采集继续使用 [algorithm/](../algorithm/) 下的采集接口。原厂 IQ、标定结果和设备凭据不随仓库提供。

按 [README 第 1 节](../README.md) 部署构建后的整个 board 目录。设备使用固件内置媒体库，不需要上传 SDK_DROP。默认沿用板上 IQ。先使用 saved 验证数据流，主动标定前核对[启动选项](CONFIGURATION.md)。

## Windows 示例

安装 VS2022 的 C++ 桌面开发组件和系统 ADB。在 x64 Native Tools 终端运行编译，然后在继承该环境的 PowerShell 中执行离线测试。已有 `cl.exe` 时脚本直接使用当前工具链。

```powershell
.\example\build.cmd
if ($LASTEXITCODE) { throw 'Windows 编译失败' }
.\tests\host.ps1
.\tests\h265.ps1
```

配置测试覆盖 14 个预设、频率、精度、光子开关、IMU、同步策略与旧配置兼容性。视频测试使用本机回环检查帧头、长度、序号和时间戳，不需要板子。若首次回环提示 No connection，请检查接收器是否能在当前临时目录创建 h265.csv。可将接收器复制到普通可写目录，再通过 `tests/h265.ps1 -Receiver <接收器绝对路径>` 复验。硬件复测见[分档报告](validation/VALIDATION_MODES.md)。

## 与持续运行工作台配套

本目录的 `run.sh` 使用有限帧数。工作台分支下的 `tools/rv1103-workstation/app/tri133/build_live.sh` 另行生成持续运行副本。它会比较两边的 `include/tri_config.hpp`，并使用 `$MW_DIR/sdk_drop`。请把 `MW_DIR` 指向本目录的绝对路径，在此目录本地准备被忽略的 `sdk_drop/`，保留工作台自己的 run.sh、capture.sh 和持续运行程序。不要把本目录的限帧脚本直接覆盖到工作台。
