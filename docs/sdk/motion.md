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

## 三路同步

需要逐帧读取配对结果时，先关闭其他采集程序。在 IMU 适配版示例的选机参数后加 `--sync`。不加该选项时，原有双流和独立 IMU 采集方式保持不变。

| 用途 | 示例命令 | 锁定后的输出 |
|---|---|---|
| 只使用配对数据 | `CxwlDepthImu --id ID --sync` | 彩色和深度各约 15 Hz，每张彩色图都有配对深度 |
| 同时显示较流畅的彩色画面 | `CxwlDepthCppImu --id ID --sync --rgb-hz 30 --imu-max-hz 500` | 彩色约 30 Hz，深度约 15 Hz，每两组之间多一张彩色图 |

`--rgb-hz` 可选 15 或 30，省略时为 15。两档均按 ToF 帧率交付同步组。中间彩色帧只有自身的图像、序号和时间，不会沿用上一组的深度或 IMU。仅使用同步组时选 15 Hz 可减少彩色图采集、编码、传输和解码的开销。切换帧率须先停采，等会话空闲后重新配置和启动。

三路同步要求相机配有 IMU、当前档位支持三流且采集服务支持 SYN1。六个公开档位均可请求。仅有 `imu_modes` 不能确认支持同步。旧服务返回 `CXWL_DEPTH_UNAVAILABLE`。如需继续使用独立流，在空闲时显式改选 `CXWL_MOTION_IMU`。请使用配套的头文件和运行库。

同步采集要求相机保存的测距周期为 66 毫秒，沿用已保存的主积分计数和信噪比阈值。彩色 30 Hz 时，8×8、16×16 的普通和高精度档仅在本次采集中使用 67 毫秒周期，给彩色调相留出余量。其余组合均为 66 毫秒。不会改写已保存的采集参数。深度帧元数据的 `period_ms`、`iterations` 和 `threshold` 分别给出读回的周期、积分计数和阈值。读回不符时不启动。若相机仅支持 15 Hz 同步，请显式选 15 Hz，SDK 不会自动降档。

帧率为目标值。过长的积分时间可能影响锁定。测量实际帧率时，取同一采集代次内序号连续的同类帧，用帧间隔数除以首尾时间差。按时间戳统计时注意换算纳秒和秒。

```c
/* 在停采且空闲时配置。以下调用返回成功后再订阅和启动。 */
CxwlDepthResult rc = CxwlDepth_ConfigureSynchronizedRgb(session, CXWL_DEPTH_BOARD, 30, 1000, 256);
```

以上后三项依次是彩色目标帧率、独立 IMU 输出频率和队列批数。`CxwlDepth_ConfigureSynchronized(session, CXWL_DEPTH_BOARD, 1000, 256)` 使用彩色 15 Hz。也可给 `CxwlDepth_ConfigureStreams` 传入原大小的 `CxwlDepthStreamOptions`，将 `motion_profile` 设为 `CXWL_MOTION_SYNC` 或 `CXWL_MOTION_SYNC_RGB30`，独立六轴回调默认按 1000 Hz 输出。

C++ 调用 `camera.configure_synchronized(CXWL_DEPTH_BOARD)` 或 `camera.configure_synchronized(CXWL_DEPTH_BOARD, 1000, 256, 30)`。配置后用 `CxwlDepth_SubscribeEx` 订阅图像，需要连续六轴数据时另订阅 `CxwlDepth_SubscribeImu`。

```c
static void CXWL_DEPTH_CALL receive_frame(void *user, const CxwlDepthFrameEx *frame)
{
    if (frame->frame.stream == CXWL_DEPTH_STREAM_VIDEO) {
        const CxwlDepthSyncColor *match = CxwlDepth_SynchronizedColor(frame);
        if (match) {
            /* match->tof_sequence 和 match->tof_ns 是配对深度的序号和时间。 */
        }
        return;
    }
    const CxwlDepthSyncFrame *pair = CxwlDepth_SynchronizedFrame(frame);
    if (!pair) return;
    /* 在这里使用 pair->rgb、pair->depth 和 pair->imu。
       需要留到回调外的图像、质量图及元数据均须复制。 */
    (void)user;
}
```

锁定前可能先收到 IMU 批次。锁定后每组先回调彩色帧，再回调深度帧，约每秒 15 组。只处理整组时，在深度回调内读取一次即可。彩色帧和普通深度帧调用 `CxwlDepth_SynchronizedFrame` 返回 `NULL`。读取同帧 XYZ 时仍将 `&pair->depth.frame` 传给 `CxwlDepth_GetFramePointCloud`。

在彩色扩展回调内，`CxwlDepth_SynchronizedColor` 返回非空指针表示本帧已配对。普通彩色帧和中间彩色帧均返回 `NULL`。使用基础回调时，先检查 `metadata_json_utf8` 是否非空。同步采集的 `rgb_hz` 表示目标彩色帧率。`sync_role` 为 `paired` 时，`sync.rgb_sequence` 等于当前彩色帧的 `sequence`，`sync.tof_sequence` 给出对应的深度帧序号。`sync_role` 为 `intermediate` 时没有 `sync` 对象。请勿根据帧号奇偶或到达顺序推断。

应用分别缓存两路数据时，还要核对 `session_epoch`、`capture_generation_utf8` 以及同组的彩色和深度帧序号。只有收到匹配的深度帧后，才能在应用中同时使用两张图。回调结束前须复制需要保留的字段和像素。

主机待回调队列在 15 Hz 时最多保留 8 张彩色图，30 Hz 时最多保留 16 张。队列满时优先舍弃中间帧。帧元数据的 `intermediate_dropped` 是本次采集因队列满而舍弃的中间帧数，`sync.host_dropped` 只统计整组淘汰。应用自身的队列和 ROS 2 订阅缺失需分别检查。

| 字段 | 说明 |
|---|---|
| `rgb_ns`、`depth.frame.timestamp_ns`、`imu.timestamp_ns` | 板端单调时钟，单位为纳秒。分别为彩色帧时刻、ToF 积分模型中心和匹配样本的时间估计 |
| `rgb_sequence`、`depth.frame.sequence`、`imu.sequence` | 同组的原始序号。按采集代次、`imu_epoch` 和样本号关联六轴数据 |
| `span_ns`、`bound_ns` | 三个时间中的最大值减最小值，以及计入 IMU 时间估计区间后的上界 |
| `rejected`、`host_dropped` | 本次采集中未锁定或未通过检查的组数、主机队列淘汰的组数。启动时前一项会增加 |

相机先对齐 RGB 和 ToF 的采集相位，再从完整六轴数据中选择真实样本。连续 15 组通过检查后才输出，RGB 与所选 IMU 的时间差小于 1 毫秒，三路时间上界小于 5 毫秒。失锁后重新检查，不用上一组图像补齐。时间上界依据帧时刻和拟合模型计算，不能用于推断每个像素的实际曝光误差。普通采集的帧率和回调次序不变。

独立 IMU 输出频率取 1 至 1000 的整数，单位为 Hz。设为 0 时交付完整批次，包含时间拟合预热期间的样本。限频只影响独立回调，保留原始序号，每批条数可能不同，空批不回调。序号跳过不等同于丢样，缺口以中断标志和计数为准。`pair->imu` 可能未出现在限频后的独立回调中。匹配时和批次解码时采用的拟合窗口可能不同，同一条记录的估计时间可有微小差异。

## 数据与时钟

- 使用 `CXWL_MOTION_IMU` 时，IMU 和图像共用采集会话，独立传输。IMU 开启后仍可同时读取板端点云。此模式不提供逐帧匹配、绝对姿态或曝光同步保证。
- 按 `count` 消费一批内的全部样本。当前服务的原始批次每批 24 个，约每秒 1,710 个样本。将 `samples` 和 `capture_generation_utf8` 在回调返回前复制出来。将采集代次、`session_epoch`、`imu_epoch` 和 `sequence` 一起用于去重。切档、重连或重启后重建积分状态。
- 坐标按芯片自身 XYZ 轴排列。角速度输出 rad/s，比力输出 m/s²。原始整数乘能力结构中的系数即可复原换算。未应用零偏、温漂、重力补偿或相机外参。静止时比力通常包含重力响应。
- `tick24` 是会回绕的芯片计数。`timestamp_ns` 是按板端单调时钟拟合的估计。`TIME_VALID` 置位时才使用它。`INTERVAL_VALID` 置位时才读取 `earliest_ns` 和 `latest_ns`。时间无效时仍可使用六轴原始值。前 46 批用于预热，还需后一批检查相邻样本。`fifo_done_ns` 是读完 FIFO 的时刻。不同流的时间字段不能直接相减来认定物理同步。

## 按时间选取样本

`CxwlDepth_GetMotionStatus` 的 `measured_hz` 是估计采样率。`CxwlDepth_SetMotionOptions` 可开关 IMU 和设置队列长度，不能修改传感器采样率。若应用只需部分样本，可在回调内用 `DepthSdk.h` 中的 `CxwlDepth_SelectImuSample` 选取。每路、每个使用方各保留一份状态，首次使用或更换相机时清零。

```c
/* rate 是保存在用户数据中的 CxwlDepthImuRateLimiter，初值为 {0}。 */
for (uint32_t i = 0; i < batch->count; ++i) {
    if (CxwlDepth_SelectImuSample(&rate, batch, i, 1000) == 1) {
        last = batch->samples[i];  /* 回调返回前复制 */
    }
}
```

从 0 开始依次传入批内所有下标。返回 1 表示选中，0 表示跳过，-1 表示参数错误。C++ 可在回调外创建 `cxwl::ImuRateLimiter rate{1000}`，在回调内用 `rate.accept(*batch, i)` 判断。两份示例均保留原始样本计数。

目标平均频率取 1 至 1000 的整数，单位为 Hz。选样函数传 0 时保留所有时间有效的样本。从首个有效样本开始，按板端时间等分每秒，每段选首个有效样本。设为 1000 时每段 1 毫秒，设为 500 时每段 2 毫秒。相邻两次输出可能跨过分段边界，间隔可以短于一段。没有有效样本时该段留空。使用首尾样本的时间差和样本数计算平均频率。请勿对已限频的批次再次限频。

换代、出现缺口或时钟重置后重新计时。选样不做插值或低通滤波。需要连续积分或与图像匹配时，先处理完整的时间有效样本，再限制对外输出频率。

## 队列和故障

`CxwlDepth_WaitForEvent` 或宿主事件循环推动回调。接收线程持续读入，默认队列为 64 批，可选 1 至 256 批。队列满时淘汰最早的整批，并将 `CXWL_IMU_HOST_GAP` 和已知缺失量传给后续批次。统计中的 `samples_dispatched` 表示所有者线程已取出的样本数，取消回调后仍会排空。回调内可读状态，禁止停采或嵌套派发。

`CXWL_IMU_FIFO_RESTART` 表示传感器 FIFO 重新启动，`CXWL_IMU_PIPE_GAP` 表示板端输出中断，`CXWL_IMU_SOURCE_GAP` 表示序号证明存在缺口。出现 `CXWL_IMU_UNKNOWN_LOSS` 时，`known_missing_before` 仅为已知部分。发生中断后应重置滤波器和积分，等待新的连续数据。

开流和停采均为异步操作。`CXWL_MOTION_RAW_READY` 表示收到原始批次，时间是否有效仍逐样本判断。明确开启 IMU 后若通道中断，状态进入 `CXWL_MOTION_FAULT` 并停止本代次。读取 `CxwlDepth_GetStateAlloc` 获取诊断。正常停采后 `discarded_on_stop` 包含待拟合的最后一批及尚未派发的队列，不计为传输丢样。再次启动前请确认停采回执。

## C 与 C++ 示例

两份示例都使用 48×32 普通模式。C 版本展示 `CxwlDepth_ConfigureStreams` 和回调，C++ 版本使用 `cxwl::Session` 的 `device_capabilities()`、`configure_streams()`、`subscribe_imu()` 和 `motion_status()`。传入三个位置参数时，前两项依次为运行库目录和设备档案文件的绝对路径，第三项为已登记的设备 ID。
