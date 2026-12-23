# 中间件 V1.3.3 与 V1.3.2 的区别

2026-12-23 · 自研 RV1103 · SC3336 ＋ TMF8829 ＋ LSM6DS3TR-C

**V1.3.3 用于三路实时采集。** 相机与 ToF 继续使用 phase 闭环，板端新增全速 IMU 采集和逐帧配对。上位机可直接获取同步组，同时读取完整的六轴样本流。版本号属于中间件，Windows SDK 没有单独升级或编号。

## 源码目录整理

板端 7 个常规程序和双绿试拍工具均从源码构建，Windows 可执行文件和 RK 媒体依赖不随源码提交。详见[构建说明](docs/BUILD.md)及[上位机适配清单](docs/HOST_MIGRATION.md)。

## 本次 ToF 扩展

- 开放 [14 个预设](docs/CONFIGURATION.md#tof-预设)，频率与尺寸解耦。15 Hz 默认 48×32，30 Hz 默认 16×16。恢复光子强度开关，核对结果格式和双模式读回。
- C++、板端参数和 Windows 验收工具同步更新。TRI1 载荷大小保持不变，扩展配置字。上位机须配套更新头文件。
- 15 Hz 闭环使用实际采集帧号建立固定映射，按分辨率解析帧尾、积分中心和帧号步长。见[本次分档验证](docs/validation/VALIDATION_MODES.md)。

## 功能对照

**V1.3.3 补充更新**　增加[可选的全分辨率 H.265](docs/H265.md)。板端在 15 Hz 下向硬件编码器提交同一张 VI 图像，保留原始 PTS。补充 Windows C++ 接收器、逐帧关联校验、旧 ADB 退出码检查。既有 TRI1 消息和默认启动参数兼容。

| 项目 | V1.3.2 双路版 | V1.3.3 三路版 |
|---|---|---|
| 板端输入 | SC3336、TMF8829 | 增加 LSM6DS3TR-C。IMU 使用 I²C3_M1，SDA/SCL 为 GPIO58/59，INT1 为 GPIO42，需要释放 UART2 复用 |
| 同步方式 | 可选 off、int、phase。只有 phase 启用 RGB 相位闭环 | 默认 phase，可切换 int、off。phase 按 RGB 帧 PTS 和 ToF 估算中心关联，为每组选择未使用过的真实 IMU 样本 |
| ToF 配置 | 支持 SPI 或 I²C。普通与高精度可选，高精度仅用于 off/int | 仅 SPI0 10 MHz。14 种测距预设、单峰距离、SNR、可选光子强度。I²C3 专供 IMU |
| IMU 输出 | 双路包没有 IMU 数据流 | 可关闭。开启时使用高速六轴 FIFO，每批 24 条，不降频。配对帧内含一条对应样本，全部样本单独发送 |
| 启动行为 | 原始配对可在相位收敛前输出 | phase 连续 15 组通过后才发 FRAME。未达标组发 DIAG，断档后重新计数。前 30 秒是验收统计窗口 |
| 异常处理 | 双路包没有 IMU FIFO 恢复路径 | 硬件 FIFO 异常后有限次重启，epoch 标出断档，重新拟合时钟。ToF 告警保留记录。发送积压超过上限会断开慢客户端 |
| RGB 传输 | 预览为 576×324 NV12 | 板端仍采 2304×1296。实测交付预览为 384×216 NV12，避免原尺寸长测出现的发送积压 |
| 上位机 | 附 ADB、Python Windows SDK、启动和重新标定工具 | 附 C++ 接收示例和独立 Win32 测试窗口。电脑自行安装 ADB，不依赖 Python，未改动正式上位机 |
| 双绿 IQ | 支持使用已保存 IQ 或启动前重新标定 | 默认沿用当前 IQ，新增板端 C++ 试算、质量检查、候选试拍和可选重新标定，保留原厂备份 |
| 本地传输 | 18861，RSP1 双路预览 | 18862，TRI1，IMU、FRAME、PREVIEW、DIAG、END 共用一条 TCP 连接。旧解析器不兼容 |

## 原有代码和新增代码

V1.3.3 原始交付与 `RV1103_RGB_TOF_SYNC_V1.3.2_20261119.zip` 对照时，以下三个文件逐项 SHA-256 相同。

- `algorithm/include/sensor_middleware.h`
- `algorithm/include/rkmpi_h265_stream.h`
- `algorithm/lib/libsensor_middleware.a`（原交付路径）

本分支整理后改由 [build.sh](build.sh) 从 [algorithm/src](algorithm/src) 生成临时静态库。原工具链重新编译的两个目标文件与原库内对应文件逐字节相同。预编译板端程序、默认参数和 TRI1 协议保持不变。

ToF 驱动在本版重新编译，移除旧 I²C 数据通路和总线选择。配置接口为 [tri_config.hpp](include/tri_config.hpp)，详见[配置说明](docs/CONFIGURATION.md)。

原库的 `acquire_pair()` 仍返回 RGB＋ToF。三路接口位于新增的 `tri_consumer` 和 [TRI1 协议](docs/PROTOCOL.md)。底层 IMU 读取、时钟拟合和相位控制使用 C，配对、传输和测试窗口使用 C++。仅替换静态库无法接收 IMU。

## 接入步骤

1. 将 V1.3.3 的整个 `board/` 复制到独立目录。已部署目录可用 `cat VERSION` 查看版本。保留 V1.3.2 以便回退，两版不要同时占用传感器。
2. 旧版命令如 `sh run.sh --sync-mode phase --preview --frames 5120`。新版改为 `sh run.sh --take-camera --frames 5120`。板上没有原厂相机服务占用时，可省略 `--take-camera`。
3. 上位机改用 `adb -s SERIAL forward tcp:18862 tcp:18862`。按 [reader.hpp](example/reader.hpp) 读取完整包。全速处理 IMU，只有 FRAME 才向算法交付图像。DIAG 用于显示对齐状态和统计缺测。不要把同步组内的 IMU 样本重复积分。
4. 需要恢复旧功能时先退出三路脚本，核对传感器资源释放，再用原 V1.3.2 目录、18861 端口和原配上位机。

## 14 预设扩展前的 15 Hz 实板验收

普通、高精度各完成 3 轮，每轮 5,120 组。稳态分别为 14,146 和 14,143 组，最大跨度分别为 0.709 和 4.210 ms，全部小于 5 ms。首次高精度试验 ADB 离线，未计入完整轮次。30 Hz 只作可选采集。双绿 IQ 已验证临时试拍和失败回退，未写入 Flash。完整记录见 [VALIDATION.md](docs/validation/VALIDATION.md)。

## 历史基线

本次配置扩展前的 V1.3.3 三轮稳态共 14,146 组，三路时间跨度最大 4.189 ms，P99 为 0.364 ms，达到或超过 5 ms 的组数为 0。IMU 实测平均约 1,712 Hz，稳态最低一秒交付量为 1,704 条。启动原始数据仍有超限，首次放行约需 9.35～12.41 秒。三路验收使用板端时间戳及 ToF 积分模型，未直接测量光学曝光。

此前双路与本次三路的统计对象不同，不能据此比较两个版本的绝对同步精度。本次四档验证和双绿回退详见[实板验收报告](docs/validation/VALIDATION.md)，包括发送中断记录、FIFO 故障测试和恢复时间。
