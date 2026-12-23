# RV1103 传感器工作台

Windows 上位机通过 USB ADB 接入 RV1103。默认使用 V1.3.3，ToF 走 SPI，IMU 走 I²C。顶部可以切换至 SoC V1.1 网络模式。已有完整交付包的用户解压后双击 [start_windows.cmd](start_windows.cmd)，在设备列表中选中目标板，再点「一键部署并预览」。

[ADB 操作指南](V1.3.3_操作指南.md) · [SoC V1.1 操作手册](操作手册.md) · [接收器与数据接口](app/tri133/README.md) · [验证记录和限制](V1.3.3_集成测试报告.md)

## 本次改动

工作台接入 [RV1103 V1.3.3 中间件 789d44a](https://github.com/Alert123456/Technology/commit/789d44a20e934a85be1f6d59a997cac59f1c66e2)。[完整改动说明](CHANGELOG.md) · [预设编号与操作步骤](V1.3.3_操作指南.md#档位与画面) · [各档实测速率](V1.3.3_集成测试报告.md)

- 先选 15 或 30 Hz，再选分辨率和测距预设。8×8 有五种预设，16×16、32×32 和 48×32 各有三种，共 14 种。光子强度可独立关闭，距离和 SNR 保留。
- 需要三路同步时选 15 Hz、普通或高精度、phase 和 IMU。可使用小图或 2304×1296 H.265。仅 FRAME 进入同步算法，H.265 通过板端原始 PTS 匹配。长距、双模式和 30 Hz 使用 int 或 off 预览。30 Hz 仅支持小图。
- 工作台会核对预设、周期、双模式和光强格式，并按分辨率检查帧号。32×32 和 48×32 双模式在本次 15 Hz 短测中分别约为 12.30 和 8.79 Hz。
- 保留持续预览和按时间测频。预览中点击「频率测试」后用 120 秒有效数据判定，结束后继续预览。空闲时单独启动测频则自动停止并恢复。提前停止不判定为通过。

## 怎样看结果

下图使用模拟数据展示界面。绿色表示本次测频通过。黄色的帧号跳变按整次连接累计，可能出现在测频窗口外。

![通过时的实时区和测频结果](status-passed.png)

未通过时先看红色项目，再看下方原因。即使各路平均值合格，局部频率超限、传输溢出等问题仍会影响总判定。

![未通过时显示 IMU 平均频率不足和断档](status-failed.png)

## 从源码启动

在 Windows x64 安装 Python 3.10（含 Tk）、Visual Studio 2022 C++ 桌面开发工具及 Android platform-tools。确保 `adb.exe` 可从 PATH 运行。打开 VS 的 x64 Native Tools 命令提示符，在本目录执行以下命令。

```bat
py -3.10-64 -m pip install -r requirements.txt --target app/vendor
app\tri133\build.cmd
start_windows.cmd
```

**从旧版升级时请重新编译接收器，并配齐 789d44a 对应的板端资源。** 旧版同名 V1.3.3 的 `tri_config` 仅返回 11 个字段，本版启动脚本需要 14 个。 按仓库分发规则，源码不附带板端驱动二进制、第三方运行库、实测样本或用户凭据。

| 使用场景 | 需从同版授权工作台交付包补齐的资源 |
|---|---|
| V1.3.3 实板 | 完整的 `app/tri133/board/`，包含新版 `bin/tri_config` 和支持持续采集的 `bin/tri_consumer`。保留本版 `run.sh` 和 `capture.sh`，避免混入旧版定帧程序 |
| SoC V1.1 网络部署及旧版校验 | `app/tools/iic_h265_preview/` 下的 `payload/`、`imu_fifo.arm` 和对应的校验 tar 文件 |
| 旧版 IMU 历史样例 | 可选的 `app/imu_example.csv` |

从中间件源码交叉构建持续采集程序时，先准备完整的本地 board 目录，再在 WSL 中将 `MW_DIR` 指向配套的 V1.3.3 H.265 源码根目录，从工作台目录运行 `sh app/tri133/build_live.sh`。脚本只调整采集循环退出条件，不改变同步算法。

## 开发验证

完成依赖安装与 C++ 构建后，在 `app` 目录执行 `py -3.10-64 -B -m unittest discover -s tests`。部分脚本测试依赖 Linux BusyBox。离线测试不需要连接实板，不代表硬件同步验收通过。
