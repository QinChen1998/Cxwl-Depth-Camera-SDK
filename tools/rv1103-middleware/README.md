# RV1103 RGB＋ToF＋IMU 实时同步中间件 V1.3.3

**源码交付**　当前目录为 `tools/rv1103-middleware/`。首次使用先读[构建说明](docs/BUILD.md)，再按第 1 节部署。仓库不附带预编译程序、第三方媒体库、IQ 文件或原始采集数据。[文档索引](docs/README.md) · [硬件与接线](docs/HARDWARE.md) · [上位机适配清单](docs/HOST_MIGRATION.md)

2026-12-23 更新。V1.3.3 是中间件版本号。基于 V1.3.2 的普通精度 phase 路径，新增板端 C/C++ 三路实时配对。默认使用板上已有的 IQ。可选启动前双绿重新标定，运行不依赖 Python。

**15 Hz 实板结果**　请先看[14 预设版分档实测](docs/validation/VALIDATION_MODES.md)。算法仅消费 FRAME。原[H.265 复测](docs/validation/VALIDATION_H265.md)和[未开启编码的历史报告](docs/validation/VALIDATION.md)保留供对照。

**选档建议**　15 Hz 默认 48×32，30 Hz 默认 16×16。可按分辨率、精度或模式号切换 [14 个 ToF 预设](docs/CONFIGURATION.md#tof-预设)。15 Hz 四种分辨率的普通和高精度用 phase 验收。其余预设和 30 Hz 建议用 int 预览。各档实测见[本次报告](docs/validation/VALIDATION_MODES.md)。

**从 V1.3.2 升级前请读[版本差异和迁移说明](CHANGELOG.md)**。三路版使用新的入口参数和 TRI1 协议。建议与旧版分目录部署。ToF 仅走 SPI。需要兼容旧 RSP1 上位机时保留 V1.3.2。

- **只运行板端**　编译后复制整个 `board/`，执行 `sh run.sh`。
- **集成其他上位机**　读取 [协议说明](docs/PROTOCOL.md) 和 [C++ 接收示例](example/reader.hpp)。独立测试程序不必随正式上位机安装。
- **读取 2304×1296 H.265**　15 Hz 启动命令增加 `--h265`，上位机额外接收板内 TCP 8840。详见[原图接入和逐帧验证](docs/H265.md)。原有 18862 端口和消息布局保持不变。
- **Windows 集成和本次复测**　见[上位机集成指南](docs/INTEGRATION.md)和[分档实测](docs/validation/VALIDATION_MODES.md)。
- **验收结果**　见 [实板报告](docs/validation/VALIDATION.md)。

## 1　连接并运行

适用本次自研 RV1103 的 Luckfox 固件，SC3336 为 MIPI，TMF8829 为 SPI0_M0、EN54 和 INT57，LSM6DS3TR-C 为 I²C3_M1、GPIO58/59 和 INT1 接 GPIO42。UART2 调试复用必须已释放。ToF 单峰输出距离和 SNR，光子强度默认开启，可独立关闭。IMU 六轴使用原高速档，全速 FIFO 读取，实际速率由硬件时钟决定。

电脑已安装 ADB。打开本目录的 PowerShell，在新目录部署，避免覆盖已有程序。先从 `adb devices -l` 选择当前板号。板端 `/tmp` 重启即清空。拔插后先看[冷启动检查](docs/H265.md#cold-start)，尤其要确认 GPIO42 已释放。

```powershell
adb devices -l
$serial = Read-Host "请输入当前板号"
if ($serial -notmatch '^[A-Za-z0-9_-]+$') { throw '板号格式错误' }
$cpu = ((adb -s $serial shell 'grep Serial /proc/cpuinfo') -join '').Trim()
if ($LASTEXITCODE -ne 0 -or !$cpu.EndsWith($serial)) { throw '板号不匹配' }
if (!(Test-Path board/bin/tri_consumer) -or !(Test-Path board/calibration/lsc_probe)) { throw '请先完成板端构建' }
$dir = ((adb -s $serial shell 'mktemp -d /tmp/tri_mw.XXXXXX') -join '').Trim()
if ($dir -notmatch '^/tmp/tri_mw\.[a-zA-Z0-9]+$') { throw '目录创建失败' }
adb -s $serial push board/. $dir
adb -s $serial shell "cd $dir && chmod 700 bin/*"
$dir
```

**从脚本直接接入**。先做端口转发，再启动采集。在另一个终端启动你的上位机或测试程序。客户端可提前运行，等候服务就绪。仅限一个客户端，避免同时打开两个接收程序。

```powershell
adb -s $serial forward tcp:18862 tcp:18862
adb -s $serial shell "cd $dir && sh run.sh --take-camera --frames 5120"
```

如果已通过 SSH 登录板子，进入刚才打印的目录后直接运行 `sh run.sh --take-camera --frames 5120`。服务仅监听板内 `127.0.0.1:18862`，上位机仍需 ADB 转发或等效本地隧道。用完可执行 `adb -s $serial forward --remove tcp:18862`。

| 参数 | 说明 |
|---|---|
| `--take-camera` | 只允许临时停止已识别的原厂 rkipc 命令。正常结束或收到可处理的终止信号时尝试恢复。未指定且相机被占用时拒绝启动。 |
| `--frames N` | 原始 RGB＋ToF 配对尝试数，包含启动诊断，范围 1 到 400000，默认 5120，15 Hz 时约 5 分 50 秒。建议使用不带前导零的正整数。 |
| `--tof-hz 15` 或 `30` | 请求频率，默认 15。实际出帧受积分耗时限制。 |
| `--tof-resolution` | `auto`（默认）、`8x8`、`16x16`、`32x32`、`48x32`。auto 按频率选默认尺寸。 |
| `--tof-period-ms 34` | 仅限 30 Hz 请求。16×16 实测约 29.1 Hz 的对照周期，给 RGB 调相留出余量。省略时为 15 Hz 用 66 ms、30 Hz 用 33 ms。 |
| `--tof-accuracy` | `standard`（默认）、`high`、`dual`。8×8 还支持 `long-range`、`long-range-dual`。SPI0，Mode 0、8 bit、10 MHz。 |
| `--tof-mode` | 直接指定 0～13 之一，不能同时传分辨率或精度。 |
| `--tof-signal on` 或 `off` | 默认为 on。off 关闭传感器光子强度输出，TRI1 固定数组补零。 |
| `--imu i2c` 或 `off` | 默认开启全速 IMU。关闭后跳过 I²C3 配置、检查和读数，仅有双路。相机仍使用自己的 I²C4 控制口。 |
| `--sync-mode phase`、`int` 或 `off` | 默认 phase。int 和 off 只发送未同步预览及状态。 |
| `--rgb-startup saved`、`verify` 或 `recalibrate` | 依次为沿用当前 IQ、只验证不写入、通过检查后写入。默认 saved。 |
| `--h265` | 可选，限 15 Hz。额外发送全分辨率视频。默认关闭，保留原三路同步和小图输出。 |

在板端目录可按下列示例任选一条。切换时先结束上一轮并确认恢复，再用新参数启动。当前不支持开流中热切换。

```sh
sh run.sh --take-camera --tof-hz 15 --tof-accuracy standard --imu i2c --sync-mode phase
sh run.sh --take-camera --tof-hz 15 --tof-accuracy high --imu i2c --sync-mode phase
sh run.sh --take-camera --tof-hz 30 --tof-accuracy standard --imu i2c --sync-mode int
sh run.sh --take-camera --tof-hz 30 --tof-accuracy high --imu i2c --sync-mode int
sh run.sh --take-camera --tof-hz 15 --tof-resolution 32x32 --tof-accuracy high --tof-signal off --imu i2c --sync-mode phase
sh run.sh --take-camera --tof-hz 15 --tof-mode 4 --sync-mode int
sh run.sh --take-camera --imu off --sync-mode int --frames 300
sh run.sh --take-camera --sync-mode off --frames 300
```

[配置接口与双绿 IQ 操作](docs/CONFIGURATION.md) 给出了 C++ 调用方式、预设对应关系、试拍条件和回退策略。实测限制见 [本次测试](docs/validation/VALIDATION.md)。

脚本对已验证的设备树临时启用 SPI0，开启 IMU 时再启用 I²C3。I²C3 已启用时须为 M1、400 kHz。若引脚、锁或其他使用者检查失败，先查占用。请不要强删运行锁。使用正常退出或 Ctrl+C，避免直接断电和强杀。退出核对 `IMU RESTORED`、`RUN_RESTORED` 和 `TRI_STOPPED`，同时查看是否有恢复报错。

## 2　C++ 独立测试窗口

在第二个 PowerShell 中用一个**新建的空目录**接收日志，防止覆盖旧的 `imu.bin` 和 `triplets.csv`。

```powershell
$exe = (Resolve-Path .\example\tri_test.exe).Path
$out = New-Item -ItemType Directory -Path ("check_" + (Get-Date -Format yyyyMMdd_HHmmss))
Push-Location $out.FullName
& $exe 18862 5120 show
Pop-Location
```

`ALIGNING` 显示最近一批六轴值。连续 15 组检查通过后，`LOCKED` 显示同一组的 RGB、深度、加速度、角速度和同步跨度。int 和 off 下显示 UNSYNCED，仅供预览。图像按所选档位刷新，全速 IMU 仍持续接收并保存。关闭窗口只隐藏显示，后台继续完成本轮。需要提前终止时在运行板端脚本的终端按 Ctrl+C。

**一键三轮验收**。从步骤 1 已完成复制和 chmod 之后开始，先结束其他采集。此命令自行创建转发并启停采集，无需另外启动 `run.sh`。第 1 轮带窗口，第 2、3 轮无界面接收相同数据。

```powershell
$out = "results_" + (Get-Date -Format yyyyMMdd_HHmmss)
.\example\accept.ps1 -Serial $serial -BoardDir $dir -Output $out
foreach ($r in 'view','second','third') { .\example\audit.exe "$out/$r" }
```

验收需要对照 `monitor.log`、`board.log`、`client.err` 和独立复核输出，不能用启动脚本退出码替代。每轮主机保留约 11 MB IMU 原始批次和逐组 CSV，板端不落连续图像和逐帧文本。长期运行注意电脑磁盘余量。

改分辨率加 `-Resolution 8x8`、`16x16`、`32x32` 或 `48x32`，关闭光子强度加 `-Signal off`。15 Hz 高精度沿用相同的三轮流程。30 Hz 只检查可选采集。每次使用独立输出目录。

```powershell
.\example\accept.ps1 -Serial $serial -BoardDir $dir -Output ("high15_"+(Get-Date -Format yyyyMMdd_HHmmss)) -Hz 15 -Accuracy high
# 约 60 秒的快速验证。每档独立输出，读取 monitor.log 的 boot 和 steady
.\example\accept.ps1 -Serial $serial -BoardDir $dir -Output ("quick_"+(Get-Date -Format yyyyMMdd_HHmmss)) -Rounds view -Hz 15 -Resolution 48x32 -Accuracy high -Signal on -Sync phase -Frames 900 -Functional -H265
.\example\accept.ps1 -Serial $serial -BoardDir $dir -Output ("check_"+(Get-Date -Format yyyyMMdd_HHmmss)) -Rounds view30 -Hz 30 -Accuracy high -Sync int -Frames 300 -Functional
```

快速验证的 `FUNCTION_ONLY` 仅表示已收数据。确认 steady 的 n 与 ok 相同且大于 0、over/missing/gaps/invalid 均为 0、max_ms 和 bound_ms 均严格小于 5，再核对 imu_hz、discontinuities、sample_errors、board.log 的 SUMMARY 和 H.265 审计。短测不替代三轮长测。

## 3　代码入口

| 文件 | 责任 |
|---|---|
| [include/tri_config.hpp](include/tri_config.hpp) | C++ 配置入口，生成板端参数和解码流配置 |
| [board/calibrate.sh](board/calibrate.sh) | 采集前的可选双绿 IQ 流程 |
| [src/lsc](src/lsc) | 板端 RAW 统计和双绿网格拟合 |
| [src/tof](src/tof) | TMF8829 驱动及 SPI、INT、轮询读出 |
| [board/run.sh](board/run.sh) | 资源检查、端口、进程和恢复 |
| [src/imu.c](src/imu.c) | C 语言六轴 FIFO 采集、24 位时间标签和异常处理 |
| [src/controller.c](src/controller.c) | C 语言 ToF 时间模型、RGB SOF 和 VBLANK 闭环 |
| [src/clock.c](src/clock.c) | C 语言时钟拟合、计数回绕和估计区间 |
| [src/tri.cpp](src/tri.cpp) | C++ 读取两路帧、选择真实 IMU 样本、同步判定及有界发送队列 |
| [src/tri.h](src/tri.h) | 板端和接收端共用结构 |
| [example/tri_test.cpp](example/tri_test.cpp) | 独立 C++ 诊断窗口和接收验收 |
| [example/audit.cpp](example/audit.cpp) | 原始六轴数据回查、另一套时钟拟合和逐组复算 |

## 4　从源码构建

见[构建与验证](docs/BUILD.md)。板端在 WSL / Linux 交叉编译，媒体头文件和库由本地 SDK_DROP 提供。Windows 用 VS2022 编译接收端。双绿试拍程序使用独立的 [trial 源码](src/lsc/trial)，随板端程序一起构建。

## 5　与工作台的关系

本目录由上游 [V1.3.3 / 789d44a](https://github.com/Alert123456/Technology/commit/789d44a20e934a85be1f6d59a997cac59f1c66e2) 的 14 预设版整理，保留原始有限组数采集。上位机分支 `feat/rv1103-rgb-tof-workstation` 在 `tools/rv1103-workstation/` 维护自己的持续采集扩展。不要用这里的 `board/` 覆盖工作台的持续采集副本。参见[上位机适配清单](docs/HOST_MIGRATION.md)。

许可证随对应组件保留，见 [board/LICENSE](board/LICENSE)、[双绿标定许可](board/calibration/LICENSE.txt)、[驱动许可](board/LICENSE_DRIVER.txt) 和 [TMF8829 MIT 文本](src/tof/LICENSE-MIT.TXT)。
