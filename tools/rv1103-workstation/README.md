# RV1103 传感器工作台

Windows 上位机通过 USB ADB 接入 RV1103。默认使用 V1.3.3，ToF 走 SPI，IMU 走 I²C。顶部可以切换至 SoC V1.1 网络模式。已有完整交付包的用户解压后双击 [start_windows.cmd](start_windows.cmd)，在设备列表中选中目标板，再点「一键部署并预览」。

[ADB 操作指南](V1.3.3_操作指南.md) · [SoC V1.1 操作手册](操作手册.md) · [接收器与数据接口](app/tri133/README.md) · [验证记录和限制](V1.3.3_集成测试报告.md)

## 这一版改了什么

- 普通预览一直采集到手动停止，不再设 5120 帧上限。切换配置时先恢复原会话，再重新部署。断线或设备异常会中断采集。
- 点击「频率测试」后，从有效数据到达开始计时 120 秒。预览中测频结束后继续显示，空闲时单独启动测频则自动停止并恢复。提前停止不判定为通过。
- 实时区显示 ToF、RGB、IMU、同步输出和本帧同步误差上界。右侧累计帧号跳变、IMU 断档及发送溢出。点「帧详情」查看帧号和时间跨度。
- 测频结果区保留总判定、各路平均频率、合格标准及未通过原因。停止预览会清空实时读数，保留本轮结果。历史结果见日志目录下的 `frequency_001.json` 等文件。
- 15 Hz 支持 48×32 普通和高精度、RGB 预览或 2304×1296 H.265。30 Hz 使用 16×16 和小图预览，只检查联合采集及频率。仅 FRAME 可用于同步算法。H.265 通过板端 PTS 匹配。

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

**连接实板前须配齐对应版本的本地资源。** 按仓库分发规则，源码不附带板端驱动二进制、第三方运行库、实测样本或用户凭据。

| 使用场景 | 需从同版授权工作台交付包补齐的资源 |
|---|---|
| V1.3.3 实板 | 完整的 `app/tri133/board/`，包含支持持续采集的 `bin/tri_consumer`。保留本版 `run.sh` 和 `capture.sh`，避免混入旧版定帧程序 |
| SoC V1.1 网络部署及旧版校验 | `app/tools/iic_h265_preview/` 下的 `payload/`、`imu_fifo.arm` 和对应的校验 tar 文件 |
| 旧版 IMU 历史样例 | 可选的 `app/imu_example.csv` |

从中间件源码交叉构建持续采集程序时，先准备完整的本地 board 目录，再在 WSL 中将 `MW_DIR` 指向配套的 V1.3.3 H.265 源码根目录，运行 `app/tri133/build_live.sh`。脚本只调整采集循环退出条件，不改变同步算法。

## 开发验证

完成依赖安装与 C++ 构建后，在 `app` 目录执行 `py -3.10-64 -B -m unittest discover -s tests`。部分脚本测试依赖 Linux BusyBox。离线测试不需要连接实板，不代表硬件同步验收通过。
