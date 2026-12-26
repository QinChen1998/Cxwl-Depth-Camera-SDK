@page sdk_motion 六轴 IMU 采集

两份示例都订阅 RGB、深度和六轴回调，在同一会话代次内收到三路数据后输出计数。示例显式选择 256 批队列，库默认值仍为 64 批。出现缺口时，连续 IMU 样本数重新累计。输出的三路计数表示该代次的接收情况，不代表曝光或积分时刻同步。

## 使用条件

SDK 3.2.0 在 ABI v3 上增加四个 IMU 入口。原有 RGB、深度、SNR、有效图、板端 XYZ 和停采接口保持原布局和语义。未设置时为 `CXWL_MOTION_OFF`。仅能从配有 IMU 且采集服务支持该扩展的相机获取六轴数据。应用部署时请使用配套的共享库，旧版 3.1.2 库没有新符号。

推荐用 `CxwlDepth_OpenSelectedDevice` 选机，`CxwlDepth_GetDeviceCapabilities` 查询当前相机，`CxwlDepth_ConfigureStreams` 同时指定档位和 IMU。示例 `CxwlDepthImu`、`CxwlDepthCppImu` 支持 `--id ID`、`--sn SN` 和 `RUNTIME REGISTRY SAVED_DEVICE_ID` 三种参数。前两种使用当前用户的默认档案。切换相机或重新创建会话后，按新设备能力重新选择。IMU 有无和 ToF 安装方向相互独立。

| 接口 | 如何使用 |
|---|---|
| `CxwlDepth_GetMotionCapabilities` | 选机后查询。`imu_modes & (1u << (mode - 1))` 判断当前公开档位。旧服务正常返回零掩码。 |
| `CxwlDepth_SetMotionOptions` | 停采且空闲时切换 `CXWL_MOTION_OFF` 和 `CXWL_MOTION_IMU`。显式要求 IMU 时，旧服务返回 `CXWL_DEPTH_UNAVAILABLE`。 |
| `CxwlDepth_SubscribeImu` | 设置独立的批次回调及用户指针。传 `NULL` 取消订阅。 |
| `CxwlDepth_GetMotionStatus` | 读取采样率、队列、时间质量和缺口统计。停采后仍可查询上一次结果。 |

传给接口的结构先清零，再填 `size`。所有操作和回调在会话所有者线程执行。通过 `CxwlDepth_Open` 创建初始停止的会话，使用 `CxwlDepth_SelectDevice` 选择已登记 ID，然后设置档位、查询能力、设置选项、订阅并 `CxwlDepth_Start`。正在采集的会话须先调用 `CxwlDepth_Stop`，继续派发直到 `GetSessionStatus` 报告 `STOPPED` 且 `busy == 0`。使用 `CxwlDepth_Connect` 等自动开流接口时也遵循此规则。原有程序无需修改即可继续采集双流。

## 数据与时钟

- IMU 和图像共用采集会话，独立传输。IMU 开启后仍可同时读取板端点云。使用标准相机时序，不提供逐帧匹配、绝对姿态或曝光同步保证。
- 按 `count` 消费一批内的全部样本。当前服务每批 24 个，约每秒 1,720 个样本。将 `samples` 和 `capture_generation_utf8` 在回调返回前复制出来。将采集代次、`session_epoch`、`imu_epoch` 和 `sequence` 一起用于去重。切档、重连或重启后重建积分状态。
- 坐标按芯片自身 XYZ 轴排列。角速度输出 rad/s，比力输出 m/s²。原始整数乘能力结构中的系数即可复原换算。未应用零偏、温漂、重力补偿或相机外参。静止时比力通常包含重力响应。
- `tick24` 是会回绕的芯片计数。`timestamp_ns` 是按板端单调时钟拟合的估计。`TIME_VALID` 置位时才使用它。`INTERVAL_VALID` 置位时才读取 `earliest_ns` 和 `latest_ns`。时间无效时仍可使用六轴原始值。前 46 批用于预热，还需后一批检查相邻样本。`fifo_done_ns` 是读完 FIFO 的时刻。不同流的时间字段不能直接相减来认定物理同步。

## 队列和故障

`CxwlDepth_WaitForEvent` 或宿主事件循环推动回调。接收线程持续读入，默认队列为 64 批，可选 1 至 256 批。队列满时淘汰最早的整批，并将 `CXWL_IMU_HOST_GAP` 和已知缺失量传给后续批次。统计中的 `samples_dispatched` 表示所有者线程已取出的样本数，取消回调后仍会排空。回调内可读状态，禁止停采或嵌套派发。

`CXWL_IMU_FIFO_RESTART` 表示传感器 FIFO 重新启动，`CXWL_IMU_PIPE_GAP` 表示板端输出中断，`CXWL_IMU_SOURCE_GAP` 表示序号证明存在缺口。出现 `CXWL_IMU_UNKNOWN_LOSS` 时，`known_missing_before` 仅为已知部分。发生中断后应重置滤波器和积分，等待新的连续数据。

开流和停采均为异步操作。`CXWL_MOTION_RAW_READY` 表示收到原始批次，时间是否有效仍逐样本判断。明确开启 IMU 后若通道中断，状态进入 `CXWL_MOTION_FAULT` 并停止本代次。读取 `CxwlDepth_GetStateAlloc` 获取诊断。正常停采后 `discarded_on_stop` 包含待拟合的最后一批及尚未派发的队列，不计为传输丢样。再次启动前请确认停采回执。

## C 与 C++ 示例

两份示例都使用 48×32 普通模式。C 版本展示 `CxwlDepth_ConfigureStreams` 和回调，C++ 版本使用 `cxwl::Session` 的 `device_capabilities()`、`configure_streams()`、`subscribe_imu()` 和 `motion_status()`。传入三个位置参数时，前两项依次为运行库目录和设备档案文件的绝对路径，第三项为已登记的设备 ID。
