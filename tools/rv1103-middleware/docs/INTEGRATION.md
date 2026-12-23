# RV1103 中间件 V1.3.3 · Windows 上位机 C++ 集成指南

**集成目标**　把下述配置、启停、收数和状态显示接入已有上位机。沿用现有界面和算法边界。先跑通 15 Hz 普通精度三路同步，再验证高精度与断连恢复。30 Hz 只做可选预览。保留全速 IMU 流，告警记日志，禁止把诊断包或未同步预览送入同步算法。

| 决策 | 本版约定 |
|---|---|
| 默认采集 | SC3336 ＋ TMF8829 SPI0 ＋ LSM6DS3TR-C I²C3。48×32、15 Hz、普通精度、phase、IMU 开、沿用当前 IQ |
| 同步帧 | 由板端选帧。上位机直接使用 `FRAME` 及其 `Meta`。禁止按电脑收包时间重新配对 |
| 全速六轴 | 独立消费每个 `IMU` 包的 24 条样本。目标至少 1,704 条/秒。界面刷新频率与采样频率分开 |
| 原图视频 | 15 Hz 可增加 `cfg.h265 = true`，独立读取 TCP 8840 的 2304×1296 H.265。按板端 PTS 精确匹配，详见 [H265.md](H265.md) |
| 测距配置 | [14 个 ToF 预设及编号](CONFIGURATION.md#tof-预设)。默认 15 Hz 48×32，30 Hz 16×16。可选光子强度，默认开。分档结果见[实测报告](validation/VALIDATION_MODES.md) |
| 30 Hz | 推荐 `tri::Config::preview30()`，读 `PREVIEW`，不给出同步合格判定 |
| 版本 | V1.3.3 是中间件版本。Windows 侧用 C++ 头文件和系统 ADB，无需 Python、旧版 Windows SDK 或另一个标定服务 |

## 1. 从哪里取代码

请进入 [中间件根目录](../README.md)，以下命令以这个目录为工作目录。先按[构建说明](BUILD.md)编译，再部署完整 board 目录，确认 `sh run.sh --help` 已列出 `--tof-mode` 和 `--tof-signal`。视频可选，旧上位机可继续只接入 18862 使用默认档。

| 文件 | 用途 | 随正式上位机分发 |
|---|---|---|
| [include/tri_config.hpp](../include/tri_config.hpp) | 跨平台配置、参数生成和流配置解码 | 编译时引用 |
| [example/reader.hpp](../example/reader.hpp) | Windows Winsock 单连接接收器 | 编译时引用 |
| [example/h265_reader.hpp](../example/h265_reader.hpp) | 可选的 `tri::HevcReader`，独立线程读取全分辨率 Annex B 包 | 显示原图时编译引用，另配 HEVC 解码器 |
| [src/tri.h](../src/tri.h) | 线协议结构、类型和诊断位 | 编译时引用 |
| [src/clock.c](../src/clock.c) | 可选。还原全速 IMU 逐样本的板端时刻 | 需要时按 C 编译链接 |
| [board/](../board/run.sh) | ARM 程序、启动脚本、端口和标定工具 | 上位机负责部署时携带整个目录 |
| [example/tri_test.cpp](../example/tri_test.cpp)、[accept.ps1](../example/accept.ps1)、[audit.cpp](../example/audit.cpp) | 可运行对照程序、长测编排和复核 | 开发验收使用，正式界面无需启动它们 |

保留三份基础头文件的目录层级。使用 H.265 时额外加入 `example/h265_reader.hpp`。VS2022 建议 C++17、UTF-8、链接 `ws2_32.lib`，在 `windows.h` 之前引入 `reader.hpp`。Qt/CMake 工程可在独立适配层源文件中包含它，给已有目标添加 `target_link_libraries(目标名 PRIVATE ws2_32)`。`algorithm/` 和外部 `SDK_DROP` 用于编译 ARM 采集程序，Windows 工程只需上表所列的接入文件。旧双路 RSP1 的 18861 端口和解析器不能复用。

掉电后请重新核对板号和 [GPIO42 及相机状态](H265.md#cold-start)，重新部署临时文件，清空两路旧缓存。本轮测试数据见 [实板复测报告](validation/VALIDATION_H265.md)。

## 2. 上位机该怎么调用

控制和数据分开。**`Config::arguments()` 只生成参数字符串，`Reader` 只负责收包。** 设备选择、ADB 部署、进程管理、转发、取消和日志归上位机管理。

```text
界面设置 → tri::Config → arguments() → adb shell → board/run.sh
                                                   │
                板端采集、IMU 全速 FIFO、相位控制与配对
                                                   │
上位机 Reader ← 127.0.0.1:动态端口 ← adb forward ← 127.0.0.1:18862
   ├─ IMU       → 全速样本缓存、积分、六轴曲线
   ├─ FRAME     → 同步算法、RGB 和深度显示
   ├─ DIAG      → 等待锁定、丢帧及异常统计
   └─ PREVIEW   → 未同步预览
```

### 2.1 将界面参数映射到 C++

```cpp
#include "include/tri_config.hpp"

tri::Config make15(bool high) {
    tri::Config c;
    c.hz = 15;
    c.accuracy = high ? tri::Accuracy::High : tri::Accuracy::Standard;
    c.sync = tri::Sync::Phase;
    c.imu = tri::Imu::I2C;
    c.iq = tri::IQ::Saved;
    c.take_camera = true;  // 允许临时接管已识别的原厂 rkipc
    c.frames = 5120;
    c.validate();
    return c;
}

auto normal = make15(false);
auto high = make15(true);
auto preview = tri::Config::preview30(tri::Accuracy::Standard);
auto previewHigh = tri::Config::preview30(tri::Accuracy::High);
```

界面建议分别提供频率、分辨率、测距预设和光子强度。频率切换时将分辨率恢复为 Auto，用户也可以显式选择。每个尺寸提供普通、高精度、双模式，8×8 额外提供长距和长距双模式。若使用单个下拉框，请用 [0～13 模式号表](CONFIGURATION.md#tof-预设) 绑定选项，避免把 Accuracy 枚举值当成模式号。

```cpp
// 用界面选择的 ID 创建新会话。例如 9 为 32×32 高精度。
tri::Config fromUi(unsigned hz, unsigned id, bool signal, bool hevc) {
    tri::Config c;
    c.hz = hz;
    c.set_mode(id);    // 已设置具体尺寸；默认尺寸请保留 Auto，改用 accuracy
    c.signal = signal;
    c.h265 = hevc;     // 仅 15 Hz
    c.take_camera = true;
    const bool phase = hz == 15 && (c.accuracy == tri::Accuracy::Standard ||
                                    c.accuracy == tri::Accuracy::High);
    c.sync = phase ? tri::Sync::Phase : tri::Sync::Int;
    c.validate();
    return c;
}
// auto cfg = fromUi(15, 9, false, true);
// auto command = "sh run.sh " + cfg.arguments();
```

`preview30()` 选择 30 Hz 和 Int。只改 `hz` 会保留原同步方式。使用新预设时，板端 board、C++ 头文件和接收器要成套更新。旧接收器可能拒绝扩展配置字。启动后校验 `reader.config.profile() == cfg.profile()`，界面显示解码出的 `mode()`、`columns()`、`rows()` 和 `signal`。请求频率和实测数据频率分别显示。

当前板在 600k/100k 积分、光子开启的 15 Hz 请求下，32×32 双模式约 12.19 Hz，48×32 双模式约 8.67 Hz。建议显示“请求 15 Hz / 实收 xx Hz”，不要把双模式与普通或高精度共用达标标记。关闭光子强度时仍可用距离和 SNR，隐藏强度图即可。

| C++ 字段 | 允许值和默认值 | 对应启动参数 |
|---|---|---|
| `hz` | 15 或 30，默认 15 | `--tof-hz 15` 或 `30` |
| `resolution` | `Auto`（默认）、`R8x8`、`R16x16`、`R32x32`、`R48x32` | `--tof-resolution auto`、`8x8`、`16x16`、`32x32`、`48x32` |
| `signal` | 默认 true。false 时隐藏强度图和读数 | `--tof-signal on` 或 `off` |
| `accuracy` | 默认 Standard，可选 High、Dual。LongRange 和 LongRangeDual 仅限 8×8 | `--tof-accuracy standard`、`high`、`dual`、`long-range`、`long-range-dual` |
| `set_mode(id)` | 直接设置尺寸和测距预设。生成命令会展开为上述两项 | 脚本也可单独传 `--tof-mode 0` 到 `--tof-mode 13`，与尺寸及精度参数互斥 |
| `sync` | 默认 `Phase` 闭环，`Int` 中断读出，`Off` SPI 轮询 | `--sync-mode phase`、`int`、`off` |
| `imu` | 默认 `I2C`，可选 `Off`。关闭后跳过 I²C3 并停止发送 Batch | `--imu i2c` 或 `off` |
| `iq` | 默认 `Saved`，可选 `Verify`、`Recalibrate` | `--rgb-startup saved`、`verify`、`recalibrate` |
| `frames` | 1～400000，默认 5120。包含启动诊断，不能设 0 表示永久运行 | `--frames 5120` |
| `take_camera` | 默认 false。原厂相机服务占用且允许临时接管时勾选 | true 时追加 `--take-camera` |
| `period_ms` | 默认 0，自动选 66 或 33 ms。15 Hz 仅可显式设 66，30 Hz 可显式设 33 或 34。34 为约 29.1 Hz 的实验对照，建议隐藏 | 默认省略，覆盖时 `--tof-period-ms N` |

- `validate()` 非法时抛出 `std::invalid_argument`。切换档位建议重新构造配置，避免沿用上一档的周期。没有运行中热切换接口。
- `mode()` 返回预设号，自动尺寸时 15 Hz 普通/高精度为 11/12，30 Hz 为 5/6。`rows()`、`columns()` 返回深度矩阵尺寸。`period()` 返回生效周期。`profile()` 用于核对数据流，`decode(p)` 还原可传输的配置。
- ToF 固定 SPI0 Mode 0、8 bit、10 MHz。无 ToF IIC 选项。GPIO57 的 INT 是结果就绪通知。IMU 使用 I²C3_M1，摄像头使用自身 I²C4 控制口。换板先核对板号、UART2 释放、传感器和接线。

### 2.2 管理一次采集会话

1. 用 `adb devices -l` 让用户选择状态为 device 的序列号。所有命令指定 `-s SERIAL`，用 `/proc/cpuinfo` 的 Serial 复核。不要写死上一次的 IP、序列号或临时目录。
2. 编译后部署完整 `board/.` 到新目录，给 `bin/*` 执行权限，核对 `VERSION`。使用 `/tmp` 时重启后需重新部署。不要覆盖正在使用的目录。
3. 执行 `adb -s SERIAL forward tcp:0 tcp:18862`，解析返回的本地端口。先在工作线程构造 `Reader(port)`，同时在另一个异步任务启动板端命令。**不要等 Reader 构造成功才启动相机，也不要等板端进程退出才读流。** 每块板只允许一个客户端，正式上位机和测试窗口不能同时读同一块板。
4. 板端命令是 `"cd " + checkedDir + " && sh run.sh " + cfg.arguments()`。只允许本程序创建并验证过的目录。Qt 中可用 `QProcess::start("adb", {"-s", serial, "shell", command})`，持续异步读标准输出和错误输出。保留进程对象直到清理结束。不要在 GUI 线程调用阻塞等待。
5. 收到首包后比较 `reader.config.profile() == cfg.profile()`。IQ 策略、总帧数和相机接管选项不随包传输，单独记录请求值和板端日志。启动时可以先看到 IMU 和 DIAG。直到收到 FRAME 才显示已同步。
6. 正常结束要同时核对 `next()==false`、板端退出状态、`SUMMARY`、`RUN_RESTORED`、启用 IMU 时的 `IMU RESTORED` 以及 `TRI_STOPPED`。检查是否有恢复报错，最后仅移除本次转发。切换配置时新建 Reader，清空上一轮序号、拟合器和缓存。

**停止按钮**　V1.3.3 没有 TCP STOP 命令，关闭 Reader 不会自动停止采集。可先以有限组数运行。需要主动停止时，在启动命令中通过下列 POSIX shell 前缀记录本轮 PID，在同一 shell 中用 exec 启动脚本，后面拼接 `cfg.arguments()`。这是上位机进程管理建议，未随中间件提供现成的 stop API。

```sh
cd /tmp/tri_app.XXXXXX && echo "APP_PID=$$" && exec sh run.sh --take-camera --frames 5120
```

停止时经另一条同序列号 ADB 命令复核 PID、`/proc/PID/cwd`、`/proc/PID/cmdline` 与本轮命令，再向本轮启动脚本发送 TERM。等待相机和端口恢复，不要全局 kill、强删锁或只杀本机 adb。标定或安装期间禁用切档与重复启动。手动停止按取消处理，不能计为完整验收。

### 2.3 双绿 IQ 按钮

| 界面操作 | 配置 | 结果处理 |
|---|---|---|
| 正常启动 | `Saved` | 使用板上已保存 IQ |
| 标定试拍 | `Verify` | 采 21 帧并做质量检查。候选通过后试拍，`IQ_VERIFIED` 表示流程完成，原文件保持不变 |
| 重新标定并保存 | `Recalibrate` | 要求明亮、均匀、固定的白墙或白纸。通过检查后写入持久 IQ，只有 `IQ_INSTALLED` 才显示安装成功 |

遇到 `IQ_FALLBACK reason=...` 时显示“标定未生效，沿用原 IQ”，记录原因和 active 哈希。继续采集不表示标定成功。无法确认相机恢复或文件完整时应报告失败。实板已验证试拍和失败回退，未验收持久写入及去横纹效果。禁止在断线重试时自动重复执行 Recalibrate。

## 3. 可编译的 Windows 最小接收示例

在包根目录新建 `receive.cpp`，粘贴以下代码。它验证包类型、配置、六轴连续性和同步放行，示范读取画面中心深度。示例只做收数和计数，下一节用 PowerShell 编排启动。生产界面应把示例中的计数与输出替换为自己的缓存、回调和状态显示。 命令格式为 `receive PORT ID HZ on|off`，如 `receive 18862 9 15 off`，也保留原来的三个快捷档。随包的 `example/accept.ps1` 可直接指定 `-Hz 15 -Resolution 32x32 -Accuracy high -Signal off -Sync phase -H265`。

```cpp
#define NOMINMAX
#include "example/reader.hpp"
#include <iostream>
#include <memory>

static_assert(sizeof(Header)==16 && sizeof(Batch)==432 &&
              sizeof(Meta)==120 && sizeof(Image)==132408, "TRI1 layout");

int main(int argc, char** argv) {
    try {
        if (argc != 3 && argc != 5) throw std::invalid_argument("receive PORT ID HZ on|off");
        int port = std::stoi(argv[1]);
        if (port < 1 || port > 65535) throw std::invalid_argument("port");
        tri::Config want;
        std::string mode = argv[2];
        if (argc == 5) {
            std::string hz = argv[3], signal = argv[4];
            if (mode.empty() || mode.size() > 2 || mode.find_first_not_of("0123456789") != std::string::npos ||
                (hz != "15" && hz != "30") || (signal != "on" && signal != "off"))
                throw std::invalid_argument("invalid preset arguments");
            want.set_mode(std::stoul(mode));
            want.hz = std::stoul(hz);
            want.signal = signal == "on";
            if (want.hz == 30 || (want.accuracy != tri::Accuracy::Standard &&
                                  want.accuracy != tri::Accuracy::High)) want.sync = tri::Sync::Int;
        } else if (mode == "high") want.accuracy = tri::Accuracy::High;
        else if (mode == "preview30") want = tri::Config::preview30();
        else if (mode != "standard") throw std::invalid_argument("mode");
        want.take_camera = true;
        want.frames = 600;
        std::cout << "sh run.sh " << want.arguments() << std::endl;

        auto r = std::make_unique<Reader>(static_cast<unsigned short>(port));
        uint64_t samples=0, expected=0, frames=0, diag=0, previews=0, breaks=0;
        uint32_t epoch=0;
        while (r->next()) {
            if (r->config.profile() != want.profile())
                throw std::runtime_error("unexpected board profile");
            if (r->h.kind == IMU) {
                const Batch& b = r->batch;
                if (b.flags || (samples && (b.epoch != epoch || b.first != expected))) {
                    ++breaks;  // 生产代码在这里清空积分状态，记录缺口
                }
                epoch = b.epoch;
                expected = b.first + N_IMU;
                for (unsigned k=0; k<N_IMU; ++k) {
                    const Raw& v = b.samples[k];
                    if (samples++ == 0)
                        std::cout << "gx_dps=" << v.gx*0.00875
                                  << " ax_g=" << v.ax*0.000061 << '\n';
                    // 生产代码将本批全部样本和时间标签交给 IMU 队列
                }
                continue;
            }
            const Meta& m = r->image.m;
            if (m.warning) std::cerr << "warning=" << m.warning << " seq=" << m.seq << '\n';
            if (r->h.kind == DIAG) { ++diag; continue; }
            if (r->h.kind == PREVIEW) { ++previews; continue; }
            if (r->h.kind != FRAME || m.reason || m.bound >= 5000000ULL ||
                !m.imu_seq || m.streak < 15)
                throw std::runtime_error("invalid synchronized frame");
            const Image& im = r->image;
            unsigned cols = r->config.columns(), rows = r->config.rows();
            unsigned i = (rows/2)*cols + cols/2;
            if (frames++ == 0) {
                std::cout << "span_ms=" << m.span/1e6 << " bound_ms=" << m.bound/1e6;
                if (im.mask[i/8] & (1u << (i%8)))
                    std::cout << " mm=" << im.range_q2[i]/4.0
                              << " snr=" << unsigned(im.snr[i])
                              << " signal=" << (r->config.signal ? std::to_string(im.signal[i]) : "off");
                std::cout << '\n';
            }
            // 若跨线程传递，请在下一次 next() 前深拷贝 im
        }
        std::cout << "frames=" << frames << " diag=" << diag << " preview=" << previews
                  << " samples=" << samples << " breaks=" << breaks << '\n';
        bool gotImage = want.sync == tri::Sync::Phase ? frames > 0 : previews > 0;
        return gotImage && samples && !breaks &&
               frames + diag + previews == want.frames ? 0 : 1;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 2;
    }
}
```

在 VS2022 x64 Native Tools 终端运行以下命令。

```bat
cl /nologo /std:c++17 /EHsc /utf-8 /W4 receive.cpp ws2_32.lib
```

示例支持 `standard`、`high`、`preview30`，均开启 IMU，固定 600 组。返回 0 代表收数冒烟检查通过，1 代表图像、样本、连续性或组数未满足，2 代表参数、协议或连接异常。它不会做三轮 5 ms 验收。示例已以 VS2022 和本机模拟 TCP 流检查三种模式及配置不一致拒收，未对本段示例另做接板测试。

## 4. 用 PowerShell 跑通第一次调用

电脑需安装可用的 ADB。先用 `adb devices -l` 查看设备。将下方序列号替换为当前设备，工作目录选包根目录。示例默认 15 Hz 48×32 普通档。修改 `$preset`、`$hz`、`$signal` 后，接收器和板端会同时切换。

```powershell
$ErrorActionPreference = 'Stop'
$serial = '填写当前设备序列号'
$preset = 11    # 0～13，12 是 48×32 高精度，5 是 16×16 普通
$hz = 15
$signal = 'on'
if ($preset -notin (0..13) -or $hz -notin 15,30 -or $signal -cnotin 'on','off') { throw '检查配置' }
$cpu = ((adb -s $serial shell 'grep Serial /proc/cpuinfo') -join '').Trim()
if ($LASTEXITCODE -ne 0 -or !$cpu.EndsWith($serial)) { throw '板号不匹配' }

$dir = ((adb -s $serial shell 'mktemp -d /tmp/tri_app.XXXXXX') -join '').Trim()
if ($dir -notmatch '^/tmp/tri_app\.[A-Za-z0-9]{6}$') { throw '创建目录失败' }
adb -s $serial push board/. "$dir/"
if ($LASTEXITCODE) { throw '部署失败' }
$version = ((adb -s $serial shell "cd $dir && chmod 700 bin/* && cat VERSION") -join '').Trim()
if ($version -ne 'V1.3.3') { throw '检查板端版本' }

$sync = if ($hz -eq 15 -and $preset -in 0,2,5,6,8,9,11,12) { 'phase' } else { 'int' }
$opts = "--tof-hz $hz --tof-mode $preset --tof-signal $signal --sync-mode $sync"
$exe = (Resolve-Path .\receive.exe).Path
$out = (New-Item -ItemType Directory -Path ('demo_' + (Get-Date -Format yyyyMMdd_HHmmss))).FullName
$port = ((adb -s $serial forward tcp:0 tcp:18862) -join '').Trim()
if ($port -notmatch '^[1-9][0-9]{0,4}$' -or [int]$port -gt 65535) { throw '端口转发失败' }
try {
    $rx = Start-Process -FilePath $exe -ArgumentList "$port $preset $hz $signal" -PassThru -WindowStyle Hidden `
          -RedirectStandardOutput "$out/receiver.log" -RedirectStandardError "$out/receiver.err"
    $cmd = "cd $dir && sh run.sh --take-camera --frames 600 --imu i2c --rgb-startup saved $opts"
    adb -s $serial shell $cmd | Tee-Object -FilePath "$out/board.log"
    $rc = $LASTEXITCODE
    if (!$rx.WaitForExit(95000)) { throw '接收端尚未退出，检查本轮进程' }
    Get-Content "$out/receiver.log","$out/receiver.err"
    if ($rc -ne 0 -or $rx.ExitCode -ne 0) { throw '检查本轮日志' }
    foreach ($marker in 'SUMMARY frames=600 ', 'RUN_RESTORED', 'IMU RESTORED', 'TRI_STOPPED') {
        if (!(Select-String -Quiet -Path "$out/board.log" -SimpleMatch $marker)) { throw "缺少 $marker" }
    }
    if (Select-String -Quiet -Path "$out/board.log" -Pattern 'restore error|IMU WARNING|exit error') {
        throw '板端资源恢复异常'
    }
} finally {
    adb -s $serial forward --remove "tcp:$port"
}
```

已部署且目录仍有效时可以复用 `$dir`。正式应用应直接使用 `cfg.arguments()` 生成参数，避免两份配置漂移。若只想验证板端和电脑链路，可跳过编写 receive.cpp，直接用第 7 节的包内脚本。

## 5. 数据如何交给界面和算法

### 5.1 Reader 与消息分流

`Reader(unsigned short port)` 连接 Windows 本地回环地址，启动重试窗口约 90 秒，单次接收超时设置为 6.5 秒。`next()` 阻塞读取一条完整消息，正常 END 返回 false，连接中断、短包、魔数错误、包号跳变或流配置变化会抛异常。公开成员是 `h`、`config`、`batch`、`image`。**数据由 Reader 复用，跨线程入队前必须复制。**

| `r.h.kind` | 载荷字节 | 有效内容 | 处理 |
|---|---:|---|---|
| 1 IMU | 432 | `r.batch` | 24 条全速六轴。更新历史缓冲和最新值 |
| 2 FRAME | 132408 | `r.image` | 已锁定图像。IMU 开时为三路，关闭时只含 RGB＋ToF 配对 |
| 3 DIAG | 120 | 仅 `r.image.m` | 显示等待锁定或异常。像素数组可能仍是上次数据，禁止当作新帧 |
| 4 END | 0 | 无 | Reader 返回 false，再检查板端退出和恢复 |
| 5 PREVIEW | 132408 | `r.image` | int/off 未同步预览，可显示和调试，不能送作已同步帧 |

如使用 Qt 的 `QTcpSocket` 自行解析，先累积满 16 字节 Header，再按长度收齐载荷。所有结构按 1 字节对齐、小端。头依次为四个 uint32，分别为 `magic=0x31495254`、`kind`、`bytes`、`index`。校验类型及精确长度后再取包。检查相邻 index 递增，首包不要求从 1 开始。原始类型为 `kind & 0xff`，配置为 `tri::Config::decode(kind >> 8)`。配置 bit0 为 30 Hz，bit1 为高精度，bit2 为 IMU 关闭，bit3～4 为 phase/int/off 对应 0/1/2，bit5 为 34 ms。bit6～9 为 0 时用原默认组合，否则取该字段减 1 得到模式号。bit10 为 1 时光子强度关闭。详见 [TRI1](PROTOCOL.md)。**Reader 已完成拆分，使用 Reader 时无需再移位。**

### 5.2 RGB、深度和信号

| 字段 | 读取方式 |
|---|---|
| `Image.nv12` | 384×216，124416 字节。前 82944 字节为 Y，其余为交错 UV，行宽 384。TRI1 仅传预览，原图可通过独立 H.265 端口接收 |
| `range_q2[i]` | uint16，距离 mm = 原码 / 4.0。行优先，`i = y * columns + x` |
| `mask` | 先判断 `(mask[i/8] >> (i%8)) & 1`。无效点留空或透明，不当成 0 mm |
| `snr[i]`、`signal[i]` | 分别为 uint8 的 SNR 原码和 uint16 的光子信号原码，关闭时 signal 数组全零，用 config.signal 判断开关 |
| 有效尺寸 | 按 config.rows() × config.columns() 取前 N 点和前 N/8 字节 mask。N 可为 64、256、1024、1536。禁止从 Hz 推断尺寸 |

需显示彩色图时，OpenCV 可把 NV12 包为 `cv::Mat(324, 384, CV_8UC1, im.nv12)`（可写缓冲区），用 `cv::COLOR_YUV2BGR_NV12` 转色，Qt 端注意 BGR/RGB 通道和对象寿命。RGB 和 ToF 未做空间配准。不要直接把同一行列当成同一个光学方向。

**全分辨率模式**　先建立 `adb -s SERIAL forward tcp:0 tcp:8840`，与 18862 各用一个线程接收。连续解码 H.265 并传递每帧的 `header.rgb_ns`，包括尚未锁相的启动期。仅在 `FRAME` 交给算法时要求 `header.rgb_ns == image.m.rgb`。两路先后顺序不固定，缺失即报告，不能用电脑收包时间或相近 PTS 替代。复测时在 `accept.ps1` 追加 `-H265`，查看 `h265_audit.log` 的 `exact`、`released` 和 `steady`。

### 5.3 IMU 全速流与同步样本

- `Batch.samples[0..23]` 每条是 `gx,gy,gz,ax,ay,az` 六个 int16 和一个 uint32 tick。角速度乘 0.00875 得 °/s，加速度乘 0.000061 得 g。未校准安装方向或零偏。
- 原始 FIFO 时间标签有少量局部跳变。需要按时间积分时，保留原始六轴和样本号，先跨批核对相邻时间标签，不能按 tick 直接排序。可参考 `src/tri.cpp` 的 `match()`，用 `delta24` 分别检查前后 1、2 条样本，至少三项满足 `abs(delta24(tick[i+j],tick[i])-24*j) <= 3` 才把该样本用于配时。不要在没有标记的情况下自行补点。
- `Batch.done` 表示板端读完整批的时刻。按它统计的一秒交付量会以 24 为步长变化。请分开记录设备时间标签、板端批量交付和主机收包，不能把某一秒收到的整批条数直接当作 IMU 采样频率。
- 第 k 条样本号为 `first+k`，下一批 first 应增加 24。`epoch` 变化、`flags != 0` 或序号中断时记录缺口，重置拟合和积分，禁止跨断档补值。flags 的 bit0 为硬件 FIFO 异常后重启，bit1 为内部管道满。
- `m.axes` 是全速流里已选中的真实样本，按 `m.epoch` 与 `m.imu_seq` 回查。显示配对六轴值用它，连续积分只使用 Batch，避免重复积分。关闭 IMU 时显示“未启用”，不要显示六个虚假的零。
- `done` 为本批 FIFO 读完的板端时刻，`lo/hi` 包围计时寄存器读取，`timer` 为读出的硬件计数。tick 和 timer 按低 24 位回绕。需要逐样本时刻时参考 `src/tri.cpp` 的 `match()`，同一 epoch 最近 47 批填入 `ClockFit.a`，设 `n=47`，调用 `fit(&c)` 和 `project(&c, tick, &ns, &lo, &hi)`，返回 1 才有效。不能按固定 1704 Hz 倒推时刻。

### 5.4 同步判断与故障定位

以下时间字段为板端单调时钟纳秒。转毫秒除以 1e6。电脑收包时间只用于分析传输，不能直接和板端时钟相减。

| Meta 字段 | 含义 |
|---|---|
| `rgb / center / imu` | RGB 帧 PTS、ToF 积分模型中心、对应 IMU 样本估算时刻 |
| `span / bound` | 三时刻最大值减最小值、计入 IMU 时钟换算区间的保守上界。IMU 关闭后只算双路 |
| `sof0 / sof / publish` | 首个相机 SOF、目标 RGB SOF、ToF 结果发布时间。publish 包含等待和读数延迟 |
| `rgb_id / seq / frame` | RGB 帧号、ToF 交付序号、ToF 硬件帧号。同步组应分别递增 1、1、config.frame_step()。8×8 和 16×16 步长 1，32×32 和 48×32 步长 2。检查时包含 DIAG |
| `streak / reason` | 连续合格计数和诊断位。连续 15 组通过才放行。正常 FRAME 的 reason 为 0，bound 严格小于 5,000,000 ns |
| `warning / drops` | ToF 告警原码、板端发送队列溢出次数。告警记录并继续，溢出须标注链路异常 |

`reason` 按位组合，1 无闭环依据、2 帧号或 SOF 不匹配、4 缺 IMU、8 保守跨度达到 5 ms、16 序号或 epoch 变化、32 正在等待连续合格、64 像素或信号字段异常。比如 40 表示 8＋32。缺失时间可能为零，不能把它当作零误差。

## 6. 建议的界面与线程边界

| 模块 | 实现要点 |
|---|---|
| 设备会话 | 每块板独立保存 serial、部署目录、转发端口、进程、请求配置、实收 profile 和会话编号。多板独立接收不代表跨板同步 |
| 阻塞接收线程 | 唯一持有 Reader，先完成解包和复制。分发到全速 IMU 队列、算法队列和最新显示帧缓存。不要同步执行推理、绘制或慢磁盘操作 |
| UI 线程 | 建议定时读取最新画面和六轴曲线缓存。分别显示 IMU 实际样本率、RGB/ToF 帧率、放行率、跨度、上界、告警、断档和掉线。UI 跳画面不可计为传感器丢帧 |
| 状态管理 | 启动中 → 可选标定 → 等待锁定 → 已同步或仅预览 → 停止中 → 空闲。DIAG 后清除“已同步”状态。若保留旧图须明确标记已过期 |
| 异常处理 | 板端积压超过 3,500,000 字节或 128 个包会断开慢客户端。重连前核对设备、进程、转发与锁，清空旧配对状态。重连没有历史补发 |

Reader 没有公开的异步取消接口，不能在 UI 线程直接析构另一个线程正在使用的对象。先让板端停止，再由接收线程处理 END、异常或超时并自行销毁 Reader。若正式 UI 需要立即取消仍在等待连接的任务，可在上位机适配层实现可取消接收器，沿用相同的 TRI1 格式。

## 7. 联调和验收清单

先退出正式上位机的采集连接，确认板端无人占用。下面的脚本自建转发并启停采集。沿用第 4 节的 `$serial` 与 `$dir`，每次生成新的输出目录。

```powershell
$stamp = Get-Date -Format yyyyMMdd_HHmmss
.\example\accept.ps1 -Serial $serial -BoardDir $dir -Hz 15 -Accuracy standard -Output "std_$stamp"
.\example\accept.ps1 -Serial $serial -BoardDir $dir -Hz 15 -Accuracy high -Output "high_$stamp"
```

**下一会话应在自己的上位机中验证以下行为。**

- [ ] 15 Hz 四种尺寸普通和高精度都能启动，核对 profile、TOF_PRESET 及读回格式。光子开为 9，关为 1。切档后没有上一轮遗留图像或六轴状态。
- [ ] 能看到 RGB 彩图、48×32 距离、SNR、光子强度和实时六轴。IMU 的全速样本与每帧配对值分别处理。关闭 IMU 后没有 Batch，双路画面仍可用。
- [ ] 只让 FRAME 进入同步算法。收到 DIAG、PREVIEW、告警、断档、断连和 END 时状态正确。预览、接收、算法统计彼此独立。
- [ ] 能正常停止再启动，释放本会话转发。标定回退时显示真实结果。未获现场写入要求时只用 Saved 或 Verify。
- [ ] 需要复验 15 Hz 时，普通和高精度各独立重启三轮，每轮 5120 组，至少一轮带同源显示。以 `rgb >= sof0 + 30000000000ULL` 划分稳态，每轮至少 300 秒、4500 组。逐组检查跨度与保守上界均小于 5 ms，稳态漏配、失锁、FIFO 断档及队列溢出均为 0。启动前 30 秒单列，禁止只统计放行帧。
- [ ] 保存 `board.log`、`monitor.log`、`client.err`、`triplets.csv`、`imu.bin` 和 `audit.log`。若复用 `audit.exe`，CSV 字段顺序按 tri_test.cpp 原样输出，imu.bin 连续写 Batch，不含 Header。

### 已有基线与边界

下表是扩展前的 48×32 历史基线。本次 14 预设版请优先查看[分档实测](validation/VALIDATION_MODES.md)。

下表来自包内 [VALIDATION.md](validation/VALIDATION.md)。它是中间件和独立测试窗口的结果，新上位机仍需验证自己的线程、图像转换、停机及异常处理。

| 15 Hz 档位 | 稳态通过 | P99 | 最大跨度 | 最大保守上界 |
|---|---:|---:|---:|---:|
| 普通精度 | 14,146 / 14,146 | 0.372 ms | 0.709 ms | 0.817 ms |
| 高精度 | 14,143 / 14,143 | 0.369 ms | 4.210 ms | 4.337 ms |

六轮完整采集最低一秒交付 1,704 条 IMU 样本，首次放行约 9.28～9.95 秒。启动阶段 495 组达到或超过 5 ms，另有一次高精度试验因 ADB 离线未完成。以上精度仅针对时间戳与积分模型。光学曝光差、测距绝对精度、双绿去纹效果和 30 Hz 同步均不在此次交付验收范围内。
