# 在上位机选择采集配置

一次启动选择一组参数。上位机先停止上一轮，确认收到 END、板端退出且资源恢复，再生成新的启动命令。每次启动都重新初始化传感器，帧号、时钟拟合和同步状态重新开始。请清空上一轮配对缓存。

## C++ 接入

把 `include/tri_config.hpp` 加到上位机工程，使用 C++14 或更高版本。下面的函数生成板端工作目录中执行的命令。上位机仍负责选择设备、启动进程和读取输出。

```cpp
#include "tri_config.hpp"
std::string startCommand() {
    tri::Config c;
    c.take_camera = true;              // 仅允许接管已识别的原厂 rkipc
    c.frames = 5120;
    c.hz = 15;                         // 48×32，三路同步
    c.period_ms = 0;                    // 自动选周期，30 Hz 可指定 34 作对照
    c.resolution = tri::Resolution::Auto; // R8x8、R16x16、R32x32、R48x32
    c.signal = true;                    // false 关闭光子强度
    c.accuracy = tri::Accuracy::High;   // 或 Standard
    c.imu = tri::Imu::I2C;             // 或 Off
    c.sync = tri::Sync::Phase;         // 或 Int、Off
    c.iq = tri::IQ::Saved;             // 或 Verify、Recalibrate
    return "sh run.sh " + c.arguments();
}
```

`arguments()` 会校验配置，非法配置抛出 `std::invalid_argument`。板端 `bin/tri_config` 在占用相机前再次校验。以选中的 ADB 序列号在板端目录执行命令，转发端口 18862 后按 [TRI1](PROTOCOL.md) 读取。若只希望启动中间件，按 [README](../README.md) 直接运行脚本即可。

## ToF 预设

频率与模式独立。保留 `resolution = tri::Resolution::Auto` 时，15 Hz 默认选 48×32，30 Hz 默认选 16×16。指定尺寸后，改频率会保留该尺寸。要回到默认档，重新构造配置。模式号属于本项目的 TMF8829 驱动，和加载命令、双模式寄存器分开。

| ID | 分辨率 | 预设 | C++ Accuracy | 脚本 --tof-accuracy | 加载命令 | 0x4C |
|---:|---|---|---|---|---|---:|
| 0 | 8×8 | 普通 | Standard | standard | 0x40 | 0 |
| 1 | 8×8 | 长距 | LongRange | long-range | 0x41 | 0 |
| 2 | 8×8 | 高精度 | High | high | 0x42 | 0 |
| 3 | 8×8 | 双模式 | Dual | dual | 0x40 | 1 |
| 4 | 8×8 | 长距双模式 | LongRangeDual | long-range-dual | 0x41 | 2 |
| 5 | 16×16 | 普通 | Standard | standard | 0x43 | 0 |
| 6 | 16×16 | 高精度 | High | high | 0x44 | 0 |
| 7 | 16×16 | 双模式 | Dual | dual | 0x43 | 1 |
| 8 | 32×32 | 普通 | Standard | standard | 0x45 | 0 |
| 9 | 32×32 | 高精度 | High | high | 0x46 | 0 |
| 10 | 32×32 | 双模式 | Dual | dual | 0x45 | 1 |
| 11 | 48×32 | 普通 | Standard | standard | 0x47 | 0 |
| 12 | 48×32 | 高精度 | High | high | 0x48 | 0 |
| 13 | 48×32 | 双模式 | Dual | dual | 0x47 | 1 |

板端二选一。可传 `--tof-mode 9`，或传 `--tof-resolution 32x32 --tof-accuracy high`。两种写法不能混用。C++ 用 `c.set_mode(9)` 等价于同时设置分辨率与预设，不改频率、同步或信号开关。用 `c.mode()` 回读。双模式是同一颗传感器的测距预设，本版每点仍只交付一个峰，未开放多峰或直方图。

```sh
# 15 Hz 8×8 普通，光子开
sh run.sh --take-camera --tof-hz 15 --tof-resolution 8x8 --tof-accuracy standard --tof-signal on --sync-mode phase
# 15 Hz 32×32 高精度，光子关
sh run.sh --take-camera --tof-hz 15 --tof-mode 9 --tof-signal off --sync-mode phase
# 30 Hz 请求，16×16 默认尺寸，普通预览
sh run.sh --take-camera --tof-hz 30 --sync-mode int
# 48×32 双模式功能预览，实际输出可能低于请求频率
sh run.sh --take-camera --tof-hz 15 --tof-mode 13 --sync-mode int
```

`signal=true` / `--tof-signal on` 请求单峰距离、SNR 和光子强度，结果格式为 9。关闭后格式为 1，距离和 SNR 仍在，TRI1 的 signal 数组填零。上位机用 `reader.config.signal` 决定是否显示。实际频率以采集结果为准，特别是双模式和大分辨率的 30 Hz 请求。建议只在 15 Hz 普通和高精度使用 phase，其他用 int 观察 PREVIEW。分档结果见[实测报告](validation/VALIDATION_MODES.md)。

### 默认分辨率的四种组合

| C++ 参数 | 板端参数 | 预设号 | 加载命令 | 周期 | 帧结构 |
|---|---|---:|---|---:|---|
| 15，Standard | `--tof-hz 15 --tof-accuracy standard` | 11 | 0x47 | 66 ms | 48×32，A＋B |
| 15，High | `--tof-hz 15 --tof-accuracy high` | 12 | 0x48 | 66 ms | 48×32，A＋B |
| 30，Standard | `--tof-hz 30 --tof-accuracy standard` | 5 | 0x43 | 33 ms | 16×16，单帧 |
| 30，High | `--tof-hz 30 --tof-accuracy high` | 6 | 0x44 | 33 ms | 16×16，单帧 |

**30 Hz 只需采集时**，用 `auto c = tri::Config::preview30(tri::Accuracy::High);` 选择高精度或用 `auto c = tri::Config::preview30();` 选择普通档，再按需设 `c.take_camera` 和 `c.frames`。两者均选 int，输出 PREVIEW 与全速 IMU。若直接修改 `hz` 或使用脚本，须同时指定 `Sync::Int` 或 `--sync-mode int`，否则沿用默认 phase。

在 30 Hz 档可显式加 `--tof-period-ms 34`。实测约 29.1 Hz，只用于需要给 RGB 留出调相余量时。Windows 对照短测使用 `-Hz 30 -Accuracy high -Period34 -Functional`，不得把结果记为 30 Hz 达标。相位控制对 16×16 在启动时只选一次测距中心之前的 RGB SOF 为锚点，随后按帧号递增，不逐帧重选。若 ToF 持续快于 RGB 硬件帧率上限，时间差会累积，33 ms 模式可能停止放行同步帧。可切换到 int 检查原始预览和六轴流。

所有预设均请求长积分 600k、短积分 100k、置信阈值 6、单峰，光子信号可选。日志 `TOF_PRESET` 表示请求加载的预设，另查退出时的 verified、实际周期、积分数、结果格式与帧尺寸。固件 1.2.194.0 在 48×32 下允许读回值比请求少 1k。相同分辨率的普通与高精度可有相同 fp_mode，不能仅凭它判断精度。测距精度要用已知距离、反射率和照度的靶标另测。

## 选择同步方式

- **Phase** 使用 GPIO57 下降沿通知数据就绪，按传感器时钟和帧尾标记估计测距中心，用 RGB 帧起始事件和 VBLANK 闭环调相。15 Hz 在首个 SOF 后第 7 秒起使用最新连续 8 组中的末组建立候选映射。预热跳号就废弃该候选。控制器校验 VI 的 PTS 与 SOF 相差小于 1 ms、候选不早于 3 帧前、目标 SOF 已存在后一次锁定帧号关系。此后只按帧号推进。模型假定各次积分等长，以首标记加首末跨度 × N/[2(N−1)] 估算中心。8×8 和 16×16 取 N=2。32×32 和 48×32 分别按每半帧 N=4、6，再取 A、B 中心均值。30 Hz 16×16 保留原实验系数 0.6。模型精度需外部仪器另验。
- **Int** 保留 GPIO57 下降沿取数，关闭相位闭环。INT 表示结果就绪，不能当作曝光或测距起点。
- **Off** 通过 SPI 轮询取数，跳过 GPIO57 中断检查，关闭相位闭环。Int 和 Off 可查看 PREVIEW，不能用来验收同步。
- **IMU** 默认使用 I²C3_M1，24 条一批，持续发送全速 FIFO。目标至少 1704 条/秒，不做软件抽取。选择 Off 时不接管 I²C3，phase 的同步判定只覆盖 RGB 和 ToF。

## 双绿 IQ

默认 `saved` 沿用板上文件。无均匀光源时优先用 `verify`。它与重新标定共用采集和质量检查，即使通过试拍也不写 Flash。

```sh
sh run.sh --take-camera --rgb-startup verify --frames 600
```

正式重新标定前，用均匀照亮的无纹理白墙或白纸充满画面，固定相机，避免屏幕、阴影、贴镜头和反光。下列命令在检查通过后会更新板端持久 IQ。

```sh
sh run.sh --take-camera --rgb-startup recalibrate --frames 5120
```

1. 关闭已识别的原厂相机进程，取得采集锁。只支持当前 SC3336 文件 `sc3336_CMK-OT2119-PC1_30IRC-F16.json` 和原厂 SHA-256 `8c816c0f83c6d4d951d5d4335e9c63a0893cd4f99c501f3f3558bbbca9d2c94a`。已有标定时须有对应原厂备份，避免叠加修正。
2. 依次设置曝光 4、48、160、480、960、1280、160，每阶段丢弃前 6 帧，采集 3 帧，逐帧核对寄存器。21 帧 RAW 在内存中分块统计，临时目录只保存约 3.74 MiB 的网格统计量和日志。
3. 恢复并核对相机控制。17×17 网格要求至少 145 个充分支持节点、至少 100 个独立验证窗口、验证残差中位数降低至少 20%。不达标时打印 `IQ_FALLBACK` 和原因，沿用原 IQ 继续采集。无法证明相机已恢复或文件完整时中止。
4. 通过后只改 normal/day 的 14 对双绿系数，其他字段必须一致。试拍进程由脚本监控，约 15 秒超时。Windows 示例启动等待上限约 90 秒。临时试拍成功后，verify 打印 `IQ_VERIFIED`。recalibrate 使用 `/oem/sc3336-iq-backup/` 保存并校验原厂文件，再在同一文件系统内替换、读回校验，打印 `IQ_INSTALLED`。安装出现错误时停止，保留备份，不能以采集启动代替安装成功。
5. 标定阶段结束后才启动 RGB、SPI ToF 和可选 IMU。临时统计量随流程清理。不需要另启 Windows 标定服务。算法交付前应对照原始 IQ 实拍检查横纹、色彩和亮度。

主机回归测试可在 PowerShell 执行 `./tests/host.ps1 -Factory <原厂IQ路径>`，在装有 g++ 的 Linux 系统也可执行 `bash tests/host.sh <原厂IQ路径>`。测试用合成 BGGR10 数据，原厂文件只读。

## 2304×1296 编码输出

在 15 Hz 配置中设置 `cfg.h265 = true`，调用 `cfg.arguments()` 会生成 `--h265`。默认值为 `false`。30 Hz 预览和此开关不能同时启用。它控制独立的板内回环端口 8840，TRI1 的配置字不变，所以 `Reader::config` 无法报告视频开关。以启动参数、`RKMPI H265 ready` 及实际视频为准。详见 [H265.md](H265.md)。
