# RV1103 中间件 V1.3.3 · 上位机接口变更与适配清单

**给负责 Windows / Qt 上位机的开发者**　请在已有上位机中完成配置、启动、收数、显示、保存和验收适配。保留现有界面风格和算法边界。板端负责三路配对，上位机直接使用配对结果。

本次从 H.265 版 [a6d12f8](https://github.com/Alert123456/Technology/commit/a6d12f8) 升至 14 预设版 [789d44a](https://github.com/Alert123456/Technology/commit/789d44a)。两版的 `board/VERSION` 都是 V1.3.3，不能只看版本号。请确认板端 `sh run.sh --help` 已列出 `--tof-mode` 和 `--tof-signal`，上位机头文件包含 `set_mode()` 和 `frame_step()`。

## 1. 取代码与确定改动范围

在仓库根目录执行 `cd tools/rv1103-middleware`，先按[构建说明](BUILD.md)生成板端及 Windows 工具。已有工作台的 `--continuous` 扩展属于独立部署副本，请保留工作台侧持续采集构建流程。

| 位置 | 需要做的事 |
|---|---|
| 板端部署 | 更新整个 [board/](../board/)，包括启动脚本和二进制，给 `bin/*` 执行权限。使用独立目录，避免混用旧程序 |
| 配置和接收 | 更新 [tri_config.hpp](../include/tri_config.hpp) 并重新编译。沿用 [reader.hpp](../example/reader.hpp) 与 [tri.h](../src/tri.h) 的相对目录结构。自写 Qt 解析器按第 4 节修改 |
| 界面和算法输入 | 帧率与尺寸解耦，增加测距预设和光子开关。热力图、点云、测距表、鼠标取点、录像和导出均按实际尺寸处理 |
| 可沿用 | TRI1 包长、TCP 端口、H.265 接收器、IMU 全速批次、双绿 IQ 启动策略。保留原有解码、显示和算法线程分工 |

首次接入请同时阅读[上位机集成指南](INTEGRATION.md)。完整配置见[配置说明](CONFIGURATION.md)，可运行的接收和显示示例见 [tri_test.cpp](../example/tri_test.cpp)。

## 2. 配置界面和 14 个测距预设

频率提供 15、30 Hz。分辨率提供 Auto、8×8、16×16、32×32、48×32。默认 15 Hz、Auto、普通精度、光子开启、IMU 开启、Phase、沿用当前 IQ。Auto 在 15 Hz 下选 48×32，在 30 Hz 下选 16×16。显式选择的尺寸优先。切换频率后如需恢复自动尺寸，重新构造配置并保留 `Resolution::Auto`。

下表列的是 **驱动模式 ID**。下拉框请绑定 ID，不能用枚举序号或显示行号代替。仅 8×8 允许长距和长距双模式。改变尺寸时刷新可用选项，若旧选项失效则回到普通模式。

| 分辨率 | 普通 Standard | 高精度 High | 双模式 Dual | 长距 LongRange | 长距双模式 LongRangeDual |
|---|---:|---:|---:|---:|---:|
| 8×8 | 0 | 2 | 3 | 1 | 4 |
| 16×16 | 5 | 6 | 7 | — | — |
| 32×32 | 8 | 9 | 10 | — | — |
| 48×32 | 11 | 12 | 13 | — | — |

双模式是同一颗 TMF8829 的测距预设。当前每点仍只交付单峰距离、SNR 和可选光子强度，未开放多峰或直方图。

| 工作场景 | 建议配置 | 上位机行为 |
|---|---|---|
| 15 Hz 普通、高精度三路同步 | `Sync::Phase`、`Imu::I2C` | 等待有效 FRAME，允许按需开启 H.265 |
| 长距、双模式、长距双模式 | `Sync::Int` | 读取 PREVIEW，显示实收频率 |
| 30 Hz 任意预设 | `Sync::Int`、`h265=false` | 预览。可从 `Config::preview30()` 创建默认配置 |
| 轮询诊断 | `Sync::Off` | 只预览，关闭同步合格标记 |

ToF 固定 SPI0，INT 表示结果就绪。I²C3 供 IMU 使用。IMU 可关闭，关闭后三路同步状态应显示为不可用。H.265 仅允许 15 Hz。保留 `Saved`、`Verify`、`Recalibrate`，断线重试不要自动重复标定。

## 3. C++ 配置和板端启动

下面的函数把界面选择转换为一次采集配置。它使用上表的推荐同步策略。若界面允许手动覆盖同步方式，在生成命令前再次校验。

```cpp
#include "include/tri_config.hpp"

tri::Config makeCapture(unsigned hz, unsigned id, bool signal, bool hevc) {
    tri::Config cfg;
    cfg.hz = hz;
    cfg.set_mode(id);
    cfg.signal = signal;
    cfg.h265 = hevc;
    cfg.imu = tri::Imu::I2C;
    cfg.iq = tri::IQ::Saved;
    cfg.frames = 5120;
    cfg.take_camera = true;  // 仅在允许临时接管原厂相机时启用
    const bool phase = hz == 15 &&
        (cfg.accuracy == tri::Accuracy::Standard ||
         cfg.accuracy == tri::Accuracy::High);
    cfg.sync = phase ? tri::Sync::Phase : tri::Sync::Int;
    cfg.validate();
    return cfg;
}

// 在已核验的板端部署目录执行
// auto cfg = makeCapture(15, 12, true, true);
// auto command = "sh run.sh " + cfg.arguments();
```

- `set_mode(id)` 同时设置尺寸和测距预设，保留频率、同步及光子开关。若界面选择 Auto，跳过 `set_mode()`，用 `cfg.resolution = tri::Resolution::Auto` 和 `cfg.accuracy`。显式尺寸枚举为 `R8x8`、`R16x16`、`R32x32`、`R48x32`。
- 用 `mode()`、`dimensions()`、`resolution_name()`、`accuracy_name()`、`dual()` 和 `signal` 回显配置。捕获 `std::invalid_argument` 并提示非法组合。新会话默认 `period_ms=0`，避免继承上一档周期。只改 `hz` 不会切换同步模式。
- 用 `cfg.arguments()` 生成参数。若手写命令，`--tof-mode` 与 `--tof-resolution`、`--tof-accuracy` 互斥。下面两条等效，任选一条执行。

```sh
sh run.sh --take-camera --tof-hz 15 --tof-mode 12 --tof-signal on --sync-mode phase --imu i2c --h265
sh run.sh --take-camera --tof-hz 15 --tof-resolution 48x32 --tof-accuracy high --tof-signal on --sync-mode phase --imu i2c --h265
```

## 4. 接收与解析

**使用随包 Reader**　第一次 `next()` 成功后检查 `reader.config.profile() == cfg.profile()`。Reader 已将 `reader.h.kind` 拆成消息类型，直接读取 `reader.config`，不要再次移位。H.265、IQ 策略、相机接管及总组数不在配置字中，应另存本轮启动参数。

**自写 QTcpSocket 解析器**　按小端、1 字节对齐处理。先收齐 16 字节 Header，核对 magic、index 连续性、类型和对应长度，再按 bytes 读完整载荷。原始类型为 `header.kind & 0xff`，配置为 `tri::Config::decode(header.kind >> 8)`。配置变化、非法编码或长度错误均应报告。详细布局见 [PROTOCOL.md](PROTOCOL.md)。

| 配置字位 | 含义 |
|---|---|
| 0、1、2 | 依次表示 30 Hz、高精度、关闭 IMU |
| 3～4 | 0 为 Phase，1 为 Int，2 为 Off |
| 5 | 30 Hz 请求的 34 ms 对照周期 |
| **6～9** | 0 沿用原四档编码。1～14 减 1 得到 ID 0～13。15 非法 |
| **10** | 1 表示关闭光子强度。更高位保留为 0 |

| 类型 | 载荷字节 | 处理 |
|---|---:|---|
| IMU | 432 | 每批 24 个六轴样本，单独消费完整数据流 |
| FRAME | 132408 | 读取 Image，校验同步状态后交给算法 |
| PREVIEW | 132408 | 只预览。零跨度不能当作同步成功 |
| DIAG | 120 | 只有 Meta。计入同步统计，禁止读取上次残留的图像数组 |
| END | 0 | 随包 Reader 返回 false，进入退出和恢复检查 |

### 动态尺寸与光子强度

以下函数仅在收到 FRAME 或 PREVIEW 后调用。作用是遍历有效点，回调参数依次为点索引、距离毫米、SNR、光子开关、光子原码。

```cpp
#include "example/reader.hpp"

template<class EmitPoint>
void visitDepth(const Reader& reader, EmitPoint emitPoint) {
    if (reader.h.kind != FRAME && reader.h.kind != PREVIEW) return;
    const auto& cfg = reader.config;
    const Image& im = reader.image;
    const unsigned n = cfg.columns() * cfg.rows();
    for (unsigned i = 0; i < n; ++i) {
        if (!(im.mask[i / 8] & (1u << (i % 8)))) continue;
        emitPoint(i, im.range_q2[i] / 4.0f, im.snr[i], cfg.signal,
                  cfg.signal ? im.signal[i] : uint16_t{0});
    }
}
```

| 尺寸 | 有效数组长度 N | mask 有效字节 | 硬件帧号步长 |
|---|---:|---:|---:|
| 8×8 | 64 | 8 | 1 |
| 16×16 | 256 | 32 | 1 |
| 32×32 | 1024 | 128 | 2 |
| 48×32 | 1536 | 192 | 2 |

- 按行优先，`i = y * columns + x`。每帧先清空无效点区域，不能让上一帧的距离残留。数组容量固定，按实际 N 处理。RGB 预览保持 384×216 NV12。
- 关闭光子后 `signal[]` 全零，距离、SNR 和掩码仍有效，包长不变。用 `config.signal` 控制强度图和导出标记，不要从零值推断开关状态。
- 连续性检查包含 DIAG。同步采集时 `rgb_id`、`seq` 各加 1，`frame` 增量取 `reader.config.frame_step()`，双模式也按对应尺寸检查。不要用频率推断步长。
- Reader 在下一次 `next()` 会复用缓冲。跨线程传递前复制数据或转移到独立缓冲，界面刷新不能堵塞接收线程。

## 5. 同步、视频和会话管理

### 放行与统计

板端已修复预热跳号导致的映射错位。上位机沿用板端帧号和时间戳，不按电脑收包时间重新配对。三路同步可以使用以下检查。

```cpp
#include "example/reader.hpp"

bool readyForFusion(const Reader& reader) {
    if (reader.h.kind != FRAME || reader.config.sync != tri::Sync::Phase ||
        reader.config.imu != tri::Imu::I2C) return false;
    const Meta& m = reader.image.m;
    return m.reason == 0 && m.streak >= 15 && m.imu_seq != 0 &&
           m.bound < 5000000ULL;
}
```

- `m.span / 1e6` 为三路时间跨度毫秒，`m.bound / 1e6` 为计入 IMU 时钟换算范围的保守上界。首个 SOF 起前 30 秒单列，稳态判据为 `m.sof0 != 0 && m.rgb >= m.sof0 + 30000000000ULL`。启动实测约 9～10 秒首次放行，界面依据 FRAME 和状态切换，不能靠定时器宣告同步。
- 统计总组数、放行数、缺口、失锁、无效时间、≥5 ms 次数、最大跨度和最大上界。把 DIAG 计入分母，缺失时间单列。所有 `m.warning` 记录日志，普通告警不自动停采。
- IMU 保持全速，目标至少 1,704 样本/秒。每批 `first` 增量应为 24。发现 `epoch` 变化、`flags != 0` 或序号中断时记录并重置拟合及积分。界面绘图可降刷新率，采集、算法与保存必须保留全速六轴流。
- 分开显示设置频率、实收配对频率、RGB 和 ToF 数据频率、IMU 样本频率以及界面刷新率。用板端时间戳和序号核算，注明统计口径。PREVIEW 无有效积分中心，不能将配对频率直接当作传感器原生帧率。

### 启动、切档和断线

1. 用 ADB 核对设备序列号。为 TRI1 执行 `adb -s SERIAL forward tcp:0 tcp:18862`，启用 H.265 时另为 8840 转发。使用返回的本机端口。每块板每条流只接一个客户端，不要同时打开测试窗口和正式上位机。
2. 在工作线程构造 Reader，同时异步启动板端命令。不要等连接成功后才启动采集，也不要等板端进程退出后才开始读流。Qt 可用 QProcess，持续读取标准输出及错误。
3. H.265 用独立线程持续解码 2304×1296 画面，包括启动期。保留视频 PTS，按 `header.rgb_ns == image.m.rgb` 精确匹配。允许先后顺序不同，缺帧时记录并提示，不用附近帧替代。见 [H265.md](H265.md)。
4. 切档要停止旧会话。V1.3.3 没有 TCP STOP 命令，断开 Reader 不会停止板端。主动停止按[集成指南](INTEGRATION.md)核对本轮 PID、目录和命令再发送 TERM。不要强删运行锁。标定期间禁止重复启动。
5. 正常完成核对 END、退出码、SUMMARY、RUN_RESTORED、启用 IMU 时的 IMU RESTORED 及 TRI_STOPPED。只清理本轮端口转发。切档或重连时清空帧号、时钟拟合、图像及视频关联缓存，新建 Config 和 Reader。

## 6. 已有板测数据和上位机验收

下表供核对运行结果。15 Hz 为各档最近一轮首个 SOF 起满 30 秒后的 ToF 频率和三路跨度。30 Hz 为包含启动阶段的短测联合实收频率，每档 120 组，只验证功能。各档光子开关和完整数据见[实测报告](validation/VALIDATION_MODES.md)。

| 分辨率 | 15 Hz 普通 / 高精度实测 Hz | 两档最大跨度 ms | 30 Hz 普通 / 高精度实收 Hz |
|---|---:|---:|---:|
| 8×8 | 15.014 / 15.019 | 0.351 | 29.57 / 29.78 |
| 16×16 | 15.013 / 15.017 | 4.153 | 29.58 / 29.77 |
| 32×32 | 15.011 / 15.016 | 0.446 | 23.19 / 24.12 |
| 48×32 | 15.010 / 15.015 | 4.407 | 17.06 / 16.92 |

15 Hz 请求下，32×32 和 48×32 双模式实收约 12.19 和 8.67 Hz。界面应显示实际速度，不能把可选频率当作达标保证。

**验证边界**　最终构建 B5 只复测了 32×32 高精度及 48×32 普通和高精度，每档 900 组，稳态共 1,482/1,482 组达标，最大保守上界 4.535 ms。其余五档引用 B4。启动期曾有超限，未完成全档三轮长测。5 ms 指板端时间戳与 ToF 积分模型，实际光学曝光差未验证。表中数据不能代替新上位机自身验收。

### 交付前检查

- [ ] 编译通过。14 个 ID 均能正确回显，非法长距组合被拒绝，30 Hz 下禁用 H.265。
- [ ] 检查 Auto 默认值、手动切换尺寸、光子开关和重连。确认四种尺寸下取点、热力图、点云及保存数据一致，无旧帧残留。
- [ ] 检查 FRAME、PREVIEW、DIAG、IMU、END 分流。验证关闭 IMU 时不显示三路已同步，告警有日志。
- [ ] 确认独立 H.265 视频与同步组 PTS 精确匹配，六轴全速接收，显示线程不阻塞采集。
- [ ] 使用新上位机实板测试 15 Hz 普通和高精度，分别记录启动和稳态统计。30 Hz 只检查可选采集。无板时写明待测。
- [ ] 输出修改文件、构建结果、实测配置、日志位置及待验证项。若需要正式稳定性验收，每档独立启动三轮，每轮稳态至少 300 秒、4,500 组，至少一轮开启同源显示。逐组检查跨度及上界均小于 5 ms，稳态无缺口、漏配或失锁。

可先在中间件根目录用随包工具建立对照。按[运行说明](../README.md)取得 `$serial` 和 `$dir` 后执行。测试结束再启动正式上位机。

```powershell
$out = 'quick_' + (Get-Date -Format yyyyMMdd_HHmmss)
.\example\accept.ps1 -Serial $serial -BoardDir $dir -Output $out -Rounds view -Hz 15 -Resolution 48x32 -Accuracy high -Signal on -Sync phase -Frames 900 -Functional -H265
Get-Content "$out/view/monitor.log" -Tail 6
Get-Content "$out/view/h265_audit.log"
```

`FUNCTION_ONLY` 只说明短测完成。请查看 steady 的 n、ok、over、missing、gaps、invalid、max_ms 和 bound_ms，并复核板端日志及视频关联结果。
