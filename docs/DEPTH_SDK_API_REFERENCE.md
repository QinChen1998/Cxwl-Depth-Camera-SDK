# CXWL Depth Camera SDK API 参考

SDK v3.4.0 (3.4.0) / ABI v3 · Windows x64 · USB 直连。59 个公开函数。

相关的数值、配置和函数指针见 [枚举值](#枚举值)、[宏定义](#宏定义)和[回调类型](#回调类型)。

## 选择连接方式

每个进程最多使用一个采集会话。每次接入选择一个入口即可。

| 入口 | 适合的场景 | 调用顺序 |
|---|---|---|
| `CxwlDepth_OpenSelectedDevice` | 先确认设备能力、安装角度和 IMU，按需开流 | 管理器选机 → `CxwlDepth_GetDeviceCapabilities` → 按需 `CxwlDepth_SetTofMount` → `CxwlDepth_ConfigureStreams` → 订阅 → `CxwlDepth_Start` → 停采并关闭会话 → 关闭管理器 |
| `CxwlDepth_ConnectByProductSn` | 已签发且可离线核验的 CX101 客户相机。主机无需登记。 | 创建管理器 → `CxwlDepth_ListAttachedDevicesAlloc` → 核对整机号与扫描结果 → `CxwlDepth_ConnectByProductSn` → 读取 `CxwlDepth_GetProductInfoAlloc` 并接收帧 → `CxwlDepth_Disconnect` → 关闭管理器 |
| `CxwlDepth_Connect` | CX2 首次接入、运行 QuickStart 或快速确认深度和视频可用。SDK 按默认策略选择设备，按需完成 USB 登记并启动采集。 | `CxwlDepth_Connect` → 接收帧 → `CxwlDepth_Disconnect` |
| `CxwlDepth_ConnectWithOptions` | 应用已选中一台相机、要连接刚检查过的 USB 设备，或现场只允许连接已登记设备。应用明确指定目标和准备策略，SDK 负责连接并启动。 | 填写 `CxwlDepthConnectOptions` → `CxwlDepth_ConnectWithOptions` → 接收帧 → `CxwlDepth_Disconnect` |
| `CxwlDepth_Open` | 应用需要在采集前配置会话，并自行控制启动时机。例如产线检测软件先选相机和档位，等操作员点击「开始检测」再启动。 | `CxwlDepth_Open` → `CxwlDepth_Subscribe` 或 `CxwlDepth_SubscribeEx` → 按需选择设备及档位 → `CxwlDepth_Start` → 接收帧 → `CxwlDepth_Close` |

`CxwlDepth_Open` 通过 `CxwlDepthOptions` 接受运行目录和设备档案的绝对路径。创建后会话处于停止状态，可通过 `CxwlDepth_ListDevicesAlloc` 取得已登记设备的 ID，再用 `CxwlDepth_SelectDevice` 选设备，用 `CxwlDepth_SetMode` 选模式。首次 USB 登记可在会话空闲时调用 `CxwlDepth_CheckUsb`，派发事件并通过 `CxwlDepth_GetUsbStatusAlloc` 取得有效的 `check_id`，随后调用 `CxwlDepth_EnrollUsb`，将 `start_after` 设为 0。登记完成后即可配置并调用 `CxwlDepth_Start`。

`CxwlDepth_Connect`、`CxwlDepth_ConnectWithOptions` 和 `CxwlDepth_Start` 返回 `CXWL_DEPTH_OK` 表示启动请求已受理。调用 `CxwlDepth_GetSessionStatus` 查询进度，状态达到 `CXWL_DEPTH_STATE_STREAMING` 时，视频和深度均已就绪。连接时未传帧回调的应用应随即调用 `CxwlDepth_Subscribe` 或 `CxwlDepth_SubscribeEx`。SDK 只派发订阅后的帧。需要先完成订阅再启动时，可使用 `CxwlDepth_Open`。

所有句柄操作在创建线程调用。独立 C/C++ 程序使用 `CxwlDepth_WaitForEvent` 或 `CxwlDepth_Poll` 派发会话事件，Qt 程序使用主线程事件循环。需要在回调结束后使用帧数据时，在回调内逐行复制要保留的图像和质量图，复制需要的设备标识、采集代次和元数据字符串。

### 停止与释放

需要暂停采集时，调用 `CxwlDepth_Stop`。该调用会取消尚未执行的启动请求，保留会话、回调和已选档位。等到 `state == CXWL_DEPTH_STATE_STOPPED` 且 `busy == 0`，再调用 `CxwlDepth_Start`。设备尚未准备时会返回 `CXWL_DEPTH_DEVICE_NOT_FOUND`。

稳定出流时重复调用 `CxwlDepth_Start` 返回 `CXWL_DEPTH_OK`，保留当前帧和 `session_epoch`。启动、切档、恢复或停采尚未完成时，请继续派发事件，等状态稳定后再操作。需要主动重启采集时，在会话空闲后调用 `CxwlDepth_Reconnect`。

结束使用时，`CxwlDepth_Close` 和 `CxwlDepth_Disconnect` 都能停止采集并释放会话。对同一句柄选择一个释放入口。返回 `CXWL_DEPTH_BUSY` 时，保留句柄和回调上下文，继续派发事件并在创建会话的线程重试。返回 `CXWL_DEPTH_OK` 后立即清空所存句柄，同一旧句柄不得再次传入 SDK。

### 等待会话回调

`CxwlDepth_WaitForEvent(session, timeout_ms, &dispatched)` 使用当前所有者线程派发帧与事件。返回 OK 且 `dispatched == 1` 表示执行了至少一次会话回调。返回 OK 且 `dispatched == 0` 表示时限内无回调，应用仍可检查状态或决定退出。超时 0 仅处理就绪事件。正数限制空闲等待，已经开始的回调会在返回前执行完毕。调用前先注册所需回调，回调期间继续遵守只读查询规则。管理器使用 `CxwlDepth_PollDeviceManager`，Qt 应用使用自己的事件循环。

## 目标和策略

`CxwlDepth_Open` 创建的新会话从 `CXWL_DEPTH_BOARD`（48×32 普通档）开始。`CxwlDepth_Connect` 和 `CxwlDepth_ConnectWithOptions` 按传入的 SDK 档位启动。连接和 `CxwlDepth_SetMode` 选择的档位只在当前会话内生效。应用需要在下次启动时沿用档位，可自行保存并在连接时传入。

指定一台已登记设备时，将 `target` 设为 `CXWL_DEPTH_TARGET_SAVED`，将 `device_id_utf8` 设为登记列表的 `id`。只使用已登记设备时选用 `CXWL_DEPTH_CONNECT_SAVED_ONLY`。需要在接入时核验预装服务并登记时选用 `CXWL_DEPTH_CONNECT_PREPARE`。连接刚检查过的 USB 相机时，将 `target` 设为 `CXWL_DEPTH_TARGET_USB` 并传入同一管理器签发的有效 `usb_check_id`。SDK 在登记前再次核对实物。停止会话、切换设备、修改登记库或重新插拔相机后，请重新扫描并使用新 ID。

应用已打开设备管理器时，通过 `CxwlDepth_Connect` 或 `CxwlDepth_ConnectWithOptions` 创建采集会话。`CxwlDepth_ConnectWithOptions` 此时沿用管理器的路径，两个路径选项须为 `NULL`。`CxwlDepth_SetConnectionTarget` 为下一次 `CxwlDepth_Connect` 指定一次性目标。`Connect` 返回 OK 即消耗该目标，即使后续异步启动失败。同步拒绝时仍保留目标。显式 `ConnectWithOptions` 只使用传入的选项，保留管理器待用目标。`CxwlDepth_SelectDevice` 接受登记列表返回的 ID，并在会话停止且空闲时切换设备。

## 所有者线程与回调

每个进程最多一个管理器和一个采集会话。管理器内部会话可由 Connect 系列借用；这不会产生第二个采集会话。独立 C/C++ 程序无需创建 Qt 对象，可选择主线程或固定的工作线程拥有整个会话；已有 Qt 应用必须在其事件循环线程创建句柄。独立 C 程序可调用 `CxwlDepth_PollDeviceManager` 派发管理器事件。

帧／事件回调允许只读查询，例如 `CxwlDepth_GetSessionStatus`、`CxwlDepth_GetDeviceInfo`、`CxwlDepth_GetStateAlloc`，管理器回调可用 `CxwlDepth_GetManagerStatus`，禁止控制、重新订阅和关闭。这些操作返回 BUSY。把后续控制安排到回调返回以后。日志回调不同：在日志回调中只复制日志。重入受保护入口返回 `CXWL_DEPTH_BUSY`。`CxwlDepth_AbiVersion` 直接返回版本，`CxwlDepth_GetLastError` 直接复制线程错误记录。日志注册与注销必须和其他线程调用串行。有现存句柄时，可在所有者线程、帧／事件回调外更改日志回调。

## 状态与错误

GetSessionStatus 对各入口创建的会话返回同一结构，状态枚举为 STOPPED、CONNECTING、STREAMING、RECOVERING、STOPPING、ERROR。GetManagerStatus 提供 busy、can_manage、maintenance_running 和 usb_check_id。

GetLastError 查询本线程最近同步失败的函数、错误码和说明，成功调用不会擦除。GetStateAlloc／GetDeviceManagerStateAlloc 提供 USB、维护和底层详细诊断。异步失败通过事件与结构化状态报告，连接结果可用 GetSessionStatus 确认。

## 结构体初始化与输出缓冲区

对包含 `size` 字段的输入选项和输出结构体，先清零，再将 `size` 设置为 `sizeof(结构体类型)`。连接选项中的 `abi_version` 设置为 `CXWL_DEPTH_ABI_VERSION`；该值用于检查头文件与运行库的接口约定。

例如，查询会话状态时：

```c
CxwlDepthSessionStatus status = {0};
status.size = sizeof(status);
CxwlDepthResult result = CxwlDepth_GetSessionStatus(session, &status);
```

SDK 填写的帧按 `frame->size >= offsetof(CxwlDepthFrame, image) + sizeof(frame->image)` 这类条件检查成员是否存在。

使用 Alloc 版本一次取得 JSON 快照，再调用 FreeJson 释放。2.0.0 引入五个分配型查询，自 2.2.0 弃用对应的缓冲区接口。现有应用仍可调用这五个缓冲区接口。空缓冲区取得含 NUL 的容量后再分配读取；遇到 BUFFER_TOO_SMALL 时按返回容量重试。业务状态判断使用 GetSessionStatus／GetManagerStatus。

## 订阅与设备管理

Subscribe 提供图像帧，SubscribeEx 还提供深度帧对应的 SNR 和有效位。两者互相替换订阅，每次仅使用一种帧回调。设备管理操作要求先释放采集句柄；单独 Stop 后句柄仍存在，不能进行板端维护。

## C++17 拥有型辅助类

`cxwl::Session` / `cxwl::Manager` 在创建线程拥有句柄，`get()` 返回供 C API 借用的句柄。构造前准备好回调上下文，并使回调上下文活到句柄关闭成功。拥有者固定在创建线程，禁止复制和移动。独立程序在该线程析构时派发事件直到关闭完成。先关闭采集会话，再关闭借出该会话的管理器。Qt 应用关闭返回 BUSY 时保留拥有者对象，由事件循环继续派发并重试 `try_close()`。Qt 窗口收到关闭请求时调用 `try_close()`，返回 false 则暂缓销毁窗口，在下一轮定时器或事件循环重试，返回 true 后再销毁拥有者和回调上下文。析构必须在所有者线程、回调之外执行，遇到无法安全完成的关闭会终止进程。

`cxwl::Error::code` 是本次调用结果，`info` 保留线程最近的 `CxwlDepthErrorInfo`。两个错误码不同时，异常文本会标明前一次错误的来源。`cxwl::check(result, session)` 在可查询会话时额外保存 `session_status`，其中包含状态、错误类别和连接阶段。`DepthFrame` 和 `VideoFrame` 拥有回调帧的图像及字符串副本。`Image` 接受 data 为空且宽高均为 0 的空图像。

在深度回调内对原始帧调用 `auto cloud = cxwl::frame_point_cloud(*frame)`，获取板端同帧 XYZ 视图。异步处理时，在回调返回前使用 `cxwl::Image xyz(cloud.image)` 复制像素，并单独保存档位、坐标系和帧标识。只保留径向深度副本无法还原板端点云。

## ABI v3 迁移

从 ABI v2 迁移到 ABI v3 时，需要用本版头文件重新编译客户程序。CxwlDepthCapabilities 的模式数组扩为六项，结构为 72 字节。先比较 CxwlDepth_AbiVersion() 与头文件宏，再创建句柄。RGB 校正改用独立工具。需要点云时，在深度回调中使用 CxwlDepth_GetFramePointCloud，跨回调使用前复制 XYZ。查询板端标定版本使用 CxwlDepth_GetDeviceInfo。

## 结构体索引

| 结构体 | 用途 |
|---|---|
| [`CxwlDepthCapabilities`](#cxwldepthcapabilities) | ABI v3 的六档采集能力、图像格式、测量质量数据和会话能力。 |
| [`CxwlDepthConnectOptions`](#cxwldepthconnectoptions) | 指定一次自动连接的采集档位、设备目标和准备策略。 |
| [`CxwlDepthDeviceCapabilities`](#cxwldepthdevicecapabilities) | 已选设备支持的流组合。掩码第 mode-1 位对应公开档位 mode。 |
| [`CxwlDepthDeviceInfo`](#cxwldepthdeviceinfo) | 当前选中设备的档案信息和本会话观察到的标定版本。 |
| [`CxwlDepthErrorInfo`](#cxwldeptherrorinfo) | 当前线程最近一次同步 API 失败的结果和诊断信息。 |
| [`CxwlDepthFrame`](#cxwldepthframe) | 视频或深度回调提供的一帧图像及其采集信息。 |
| [`CxwlDepthFrameEx`](#cxwldepthframeex) | 扩展帧回调提供的基础帧和同帧测量质量图。 |
| [`CxwlDepthImage`](#cxwldepthimage) | 描述一幅图像的像素缓冲区、尺寸、行跨度和格式。 |
| [`CxwlDepthImuBatch`](#cxwldepthimubatch) | IMU 批次。指针和样本均仅在本次回调中有效。 |
| [`CxwlDepthImuRateLimiter`](#cxwldepthimuratelimiter) | 单路 IMU 消费者的选样状态。首次使用或更换相机时清零，跨批次保留。 |
| [`CxwlDepthImuSample`](#cxwldepthimusample) | 单个六轴样本，沿传感器自身 XYZ 轴排列。数组步长固定为 80 字节。 |
| [`CxwlDepthManagerStatus`](#cxwldepthmanagerstatus) | 设备管理器的可操作状态、维护状态及 USB 检查结果标识。 |
| [`CxwlDepthMotionCapabilities`](#cxwldepthmotioncapabilities) | 所选相机服务的 IMU 能力。imu_modes 的位序为公开档位值减一。 |
| [`CxwlDepthMotionOptions`](#cxwldepthmotionoptions) | 采集选项。新会话初始为 OFF。 |
| [`CxwlDepthMotionStatus`](#cxwldepthmotionstatus) | 当前代次的输入、派发和丢样统计。计数单位以字段说明为准。 |
| [`CxwlDepthOptions`](#cxwldepthoptions) | 分步创建采集会话或指定设备管理器路径时使用的选项。 |
| [`CxwlDepthPoint`](#cxwldepthpoint) | 点云中一个三维点的坐标，也用来表示标称单位射线的三个分量。 |
| [`CxwlDepthSessionStatus`](#cxwldepthsessionstatus) | 采集会话的状态快照，包含连接进度、两条数据流状态及切档信息。 |
| [`CxwlDepthStreamOptions`](#cxwldepthstreamoptions) | 一次选择深度来源、档位及可选六轴流。 |
| [`CxwlDepthSyncColor`](#cxwldepthsynccolor) | 有同组深度的彩色扩展帧。字段仅在本次彩色回调内有效。 |
| [`CxwlDepthSyncFrame`](#cxwldepthsyncframe) | 同步三路的深度扩展帧。在 SubscribeEx 深度回调内用 CxwlDepth_SynchronizedFrame 读取。 |
| [`CxwlDepthSyncOptions`](#cxwldepthsyncoptions) | 三路同步使用的选项。首成员的 size 填写整个结构大小。 |
| [`CxwlDepthVersionInfo`](#cxwldepthversioninfo) | SDK 的语义版本、ABI 版本和编译时间。 |

## 接口索引

| 函数 | 作用 |
|---|---|
| [`CxwlDepth_ConnectWithOptions`](#cxwldepth_connectwithoptions) | 以本次请求的显式目标、策略和路径创建并启动会话。 |
| [`CxwlDepth_GetVersionInfo`](#cxwldepth_getversioninfo) | 查询 SDK 语义版本、ABI 版本和编译时间。 |
| [`CxwlDepth_GetLastError`](#cxwldepth_getlasterror) | 复制本线程最近一次同步 API 失败。 |
| [`CxwlDepth_SetLogCallback`](#cxwldepth_setlogcallback) | 设置进程级日志回调，空回调关闭日志。 |
| [`CxwlDepth_GetSessionStatus`](#cxwldepth_getsessionstatus) | 查询指定会话的结构化状态，各连接入口使用同一格式。 |
| [`CxwlDepth_GetManagerStatus`](#cxwldepth_getmanagerstatus) | 查询结构化管理器状态。 |
| [`CxwlDepth_GetDeviceInfo`](#cxwldepth_getdeviceinfo) | 查询已选设备档案和最近有效深度帧的标定版本。 |
| [`CxwlDepth_GetCapabilities`](#cxwldepth_getcapabilities) | 查询本 SDK 的 ABI v3 基线能力与格式，无须连接硬件。 |
| [`CxwlDepth_SubscribeEx`](#cxwldepth_subscribeex) | 设置扩展帧回调，提供同一测量帧的 SNR 和有效位。 |
| [`CxwlDepth_AbiVersion`](#cxwldepth_abiversion) | 查询运行库的 C ABI 版本。 |
| [`CxwlDepth_Connect`](#cxwldepth_connect) | 使用默认路径自动创建并启动采集会话。 |
| [`CxwlDepth_Disconnect`](#cxwldepth_disconnect) | 停止采集并在后台作业退出后释放会话。 |
| [`CxwlDepth_Open`](#cxwldepth_open) | 使用显式路径创建停止状态的会话。 |
| [`CxwlDepth_Close`](#cxwldepth_close) | 停止并释放会话，退出语义与 Disconnect 一致。 |
| [`CxwlDepth_Subscribe`](#cxwldepth_subscribe) | 设置图像帧及事件回调，替换 SubscribeEx。 |
| [`CxwlDepth_Poll`](#cxwldepth_poll) | 在独立 C 程序的所有者线程推进事件。 |
| [`CxwlDepth_WaitForEvent`](#cxwldepth_waitforevent) | 在独立 C/C++ 程序的所有者线程派发事件，等待会话回调或超时。 |
| [`CxwlDepth_ListDevices`](#cxwldepth_listdevices-buffer) | 列出登记设备，停止和采集会话均可查询。 |
| [`CxwlDepth_GetState`](#cxwldepth_getstate-buffer) | 获取 UTF-8 JSON 状态与详细诊断。 |
| [`CxwlDepth_SelectDevice`](#cxwldepth_selectdevice) | 在停止且空闲时选择登记设备。 |
| [`CxwlDepth_SetMode`](#cxwldepth_setmode) | 选择当前会话的分辨率和精度档位。采集中切档会异步重启，Stop 后再 Start 保留档位。 |
| [`CxwlDepth_Start`](#cxwldepth_start) | 启动已选择且准备就绪的设备，适用于 Open 和 Connect。 |
| [`CxwlDepth_Stop`](#cxwldepth_stop) | 停止采集但保留句柄、回调和配置，适用于所有会话。 |
| [`CxwlDepth_Reconnect`](#cxwldepth_reconnect) | 重新启动当前设备采集并保留会话。 |
| [`CxwlDepth_RecoverDevice`](#cxwldepth_recoverdevice) | 清理所选设备的故障状态，并恢复配套采集运行环境。 |
| [`CxwlDepth_CheckUsb`](#cxwldepth_checkusb) | 停止且空闲时只读检查 USB 接入，核对物理 USB 网卡、相机序号及设备实例标识。 |
| [`CxwlDepth_GetUsbStatus`](#cxwldepth_getusbstatus-buffer) | 读取 USB 检查／登记诊断 JSON。 |
| [`CxwlDepth_EnrollUsb`](#cxwldepth_enrollusb) | 基于有效检查 ID 登记设备，可选择随后启动采集。 |
| [`CxwlDepth_OpenDeviceManager`](#cxwldepth_opendevicemanager) | 打开可选设备管理器。 |
| [`CxwlDepth_CloseDeviceManager`](#cxwldepth_closedevicemanager) | 关闭空闲管理器，必须先释放采集会话。 |
| [`CxwlDepth_PollDeviceManager`](#cxwldepth_polldevicemanager) | 推进独立程序的管理器事件。 |
| [`CxwlDepth_ListSavedDevices`](#cxwldepth_listsaveddevices-buffer) | 列出保存的设备及不透明 ID，不代表当前在线。 |
| [`CxwlDepth_SetActiveDevice`](#cxwldepth_setactivedevice) | 在无采集会话时保存默认设备。 |
| [`CxwlDepth_RemoveSavedDevice`](#cxwldepth_removesaveddevice) | 删除本机登记记录，不卸载驱动或板端程序。 |
| [`CxwlDepth_ScanUsb`](#cxwldepth_scanusb) | 在管理器空闲时启动只读 USB 检查。 |
| [`CxwlDepth_GetDeviceManagerState`](#cxwldepth_getdevicemanagerstate-buffer) | 读取管理器 USB／维护详细状态 JSON。 |
| [`CxwlDepth_SetConnectionTarget`](#cxwldepth_setconnectiontarget) | 设置下一次 CxwlDepth_Connect 的目标。同步返回 OK 时消耗，同步失败时保留。显式 CxwlDepth_ConnectWithOptions 独立使用自身选项。 |
| [`CxwlDepth_MaintainBoardFiles`](#cxwldepth_maintainboardfiles) | 在采集句柄已释放后检查／修复或维护受管板端文件。 |
| [`CxwlDepth_GetFramePointCloud`](#cxwldepth_getframepointcloud) | 从当前深度回调取得 RV1103 计算的同帧 XYZ 点云。 |
| [`CxwlDepth_SavePointCloudPly`](#cxwldepth_savepointcloudply) | 将一帧板端 XYZ 点云保存为二进制 PLY。 |
| [`CxwlDepth_ListDevicesAlloc`](#cxwldepth_listdevicesalloc-alloc) | 一次分配并返回会话设备列表的 UTF-8 JSON 快照。 |
| [`CxwlDepth_GetStateAlloc`](#cxwldepth_getstatealloc-alloc) | 一次分配并返回会话诊断状态的 UTF-8 JSON 快照。 |
| [`CxwlDepth_GetUsbStatusAlloc`](#cxwldepth_getusbstatusalloc-alloc) | 一次分配并返回会话 USB 状态的 UTF-8 JSON 快照。 |
| [`CxwlDepth_ListSavedDevicesAlloc`](#cxwldepth_listsaveddevicesalloc-alloc) | 一次分配并返回已登记设备列表的 UTF-8 JSON 快照。 |
| [`CxwlDepth_ListAttachedDevicesAlloc`](#cxwldepth_listattacheddevicesalloc) | 在空闲管理器的所有者线程同步枚举已配置 USB 网卡，返回本轮 scan_id 和 devices。 |
| [`CxwlDepth_QueryFirmwareAlloc`](#cxwldepth_queryfirmwarealloc) | 在管理器所有者线程重新读取当前相机的服务版本，可选核实镜像构建号。 |
| [`CxwlDepth_ConnectByProductSn`](#cxwldepth_connectbyproductsn) | 使用同一空闲管理器最近一次扫描的 scan_id 和 12 位大写整机 S/N 连接，支持 4-4-4 分组。 |
| [`CxwlDepth_ApplyDualGreen`](#cxwldepth_applydualgreen) | 启动板端双绿校正或恢复出厂值。仅适用于支持此能力的已签发客户机。 |
| [`CxwlDepth_GetProductInfoAlloc`](#cxwldepth_getproductinfoalloc) | 取得按号连接时核验的整机、参数及能力快照，使用 CxwlDepth_FreeJson 释放。 |
| [`CxwlDepth_GetDeviceManagerStateAlloc`](#cxwldepth_getdevicemanagerstatealloc-alloc) | 一次分配并返回设备管理器诊断状态的 UTF-8 JSON 快照。 |
| [`CxwlDepth_FreeJson`](#cxwldepth_freejson) | 释放任意分配型 JSON 接口返回的字符串。 |
| [`CxwlDepth_GetMotionCapabilities`](#cxwldepth_getmotioncapabilities) | 核对已选设备并查询 IMU 能力。 |
| [`CxwlDepth_SetMotionOptions`](#cxwldepth_setmotionoptions) | 停采且空闲时配置 IMU。此操作不会自动开流。 |
| [`CxwlDepth_SubscribeImu`](#cxwldepth_subscribeimu) | 订阅或取消 IMU 批次，独立于图像和事件回调。 |
| [`CxwlDepth_GetMotionStatus`](#cxwldepth_getmotionstatus) | 读取当前代次的 IMU 运行状态与统计。 |
| [`CxwlDepth_OpenSelectedDevice`](#cxwldepth_openselecteddevice) | 在管理器上选定相机，创建停采状态的会话，便于先查能力再开流。 |
| [`CxwlDepth_GetDeviceCapabilities`](#cxwldepth_getdevicecapabilities) | 查询已选设备的可用传感器、档位和安装角度。 |
| [`CxwlDepth_SetTofMount`](#cxwldepth_settofmount) | 为已核对的单台设备保存或清除本机 ToF 装配方向。 |
| [`CxwlDepth_ConfigureStreams`](#cxwldepth_configurestreams) | 核对已选设备支持的组合，一次设置深度来源、档位及可选 IMU。 |

## CxwlDepth_ConnectWithOptions

以本次请求的显式目标、策略和路径创建并启动会话。

```c
CxwlDepthResult CxwlDepth_ConnectWithOptions(const CxwlDepthConnectOptions *options, CxwlDepthFrameCallback frame, CxwlDepthEventCallback event, void *user, CxwlDepthSession **session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `options` | in | 带 size 和 abi_version 的选项，字符串在调用期间有效。 |
| `frame` | in | 帧回调，可为 NULL。数据在回调返回后失效。 |
| `event` | in | 状态事件回调，可为 NULL；事件后读取状态。 |
| `user` | in | 原样传递给回调的上下文；有效期须覆盖回调订阅。 |
| `session` | out | 输出句柄，失败为 NULL；必须在最终关闭成功后停止使用。 |

**返回值** OK 请求已排队；INVALID_ARGUMENT 选项冲突或格式无效；BUSY 已有会话／管理器忙；WRONG_THREAD 线程错误；DEVICE_NOT_FOUND 目标或检查 ID 失效；UNAVAILABLE 离线保护或初始化失败。

**说明** NULL 选项使用 48×32 普通档、AUTO、PREPARE。档位只在当前会话内生效。已有管理器时路径参数必须为 NULL，非零 USB 检查 ID 必须来自该管理器。SAVED_ONLY 不登记 USB。返回 OK 仅表示异步请求已接受。

## CxwlDepth_GetVersionInfo

查询 SDK 语义版本、ABI 版本和编译时间。

```c
CxwlDepthResult CxwlDepth_GetVersionInfo(CxwlDepthVersionInfo *info);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `info` | out | 调用前清零并设置 size=sizeof(*info)。未知字符串为空。 |

**返回值** OK 成功；INVALID_ARGUMENT 输出指针为空；BUFFER_TOO_SMALL 输出结构 size 不足。

## CxwlDepth_GetLastError

复制本线程最近一次同步 API 失败。

```c
CxwlDepthResult CxwlDepth_GetLastError(CxwlDepthErrorInfo *error);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `error` | out | 调用前设置 size；返回值和消息属于最近失败，成功调用不清除。 |

**返回值** OK 已复制快照（快照 code=OK 表示本线程尚无失败）；INVALID_ARGUMENT 指针为空；BUFFER_TOO_SMALL 结构 size 不足。

**说明** 无需会话，线程独立；查询本身不覆盖错误。异步采集失败读取 GetSessionStatus.error_category 和 GetState 诊断。

## CxwlDepth_SetLogCallback

设置进程级日志回调，空回调关闭日志。

```c
CxwlDepthResult CxwlDepth_SetLogCallback(uint32_t severity, CxwlDepthLogCallback callback, void *user);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `severity` | in | 日志阈值 ERROR、WARNING 或 INFO。选择 INFO 可观察关闭等待，调用方仍须派发事件并重试到返回 OK。 |
| `callback` | in | 同步日志回调，NULL 禁用；回调中禁止调用 SDK。 |
| `user` | in | 原样传递给回调的上下文；有效期须覆盖回调订阅。 |

**返回值** OK 成功；INVALID_ARGUMENT 阈值无效；BUSY 正在创建／释放或处于回调；WRONG_THREAD 非现有句柄的所有者线程；UNAVAILABLE 内部异常。

**说明** 有句柄时可在其所有者线程、帧／事件回调外设置。注册／注销必须与其他线程的 SDK 调用串行；回调数据只在回调期间有效。

## CxwlDepth_GetSessionStatus

查询指定会话的结构化状态，各连接入口使用同一格式。

```c
CxwlDepthResult CxwlDepth_GetSessionStatus(CxwlDepthSession *session, CxwlDepthSessionStatus *status);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `status` | out | 调用前清零并设置 size；布尔字段使用 0/1。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 输出结构 size 不足，请设为该结构的 sizeof；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。

## CxwlDepth_GetManagerStatus

查询结构化管理器状态。

```c
CxwlDepthResult CxwlDepth_GetManagerStatus(CxwlDepthDeviceManager *manager, CxwlDepthManagerStatus *status);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |
| `status` | out | 调用前清零并设置 size；布尔字段使用 0/1。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 输出结构 size 不足，请设为该结构的 sizeof；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。

## CxwlDepth_GetDeviceInfo

查询已选设备档案和最近有效深度帧的标定版本。

```c
CxwlDepthResult CxwlDepth_GetDeviceInfo(CxwlDepthSession *session, CxwlDepthDeviceInfo *info);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `info` | out | 调用前清零并设置 size=sizeof(*info)。未知字符串为空。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 输出结构 size 不足，请设为该结构的 sizeof；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。DEVICE_NOT_FOUND 尚未选中设备。

**说明** 返回登记档案信息；实时连接状态通过 GetSessionStatus 查询。停止／换设备后清除已观察的标定信息。ABI v3 已删除无可靠来源的固件字段。

## CxwlDepth_GetCapabilities

查询本 SDK 的 ABI v3 基线能力与格式，无须连接硬件。

```c
CxwlDepthResult CxwlDepth_GetCapabilities(CxwlDepthCapabilities *capabilities);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `capabilities` | out | 调用前设置 size；描述产品能力，不表示设备当前在线。 |

**返回值** OK 成功；INVALID_ARGUMENT 输出指针为空；BUFFER_TOO_SMALL 输出结构 size 不足。

**说明** modes 返回本 SDK 支持的六个档位，depth_width 和 depth_height 描述 48×32 基线。实际尺寸以每帧 image 为准。

## CxwlDepth_SubscribeEx

设置扩展帧回调，提供同一测量帧的 SNR 和有效位。

```c
CxwlDepthResult CxwlDepth_SubscribeEx(CxwlDepthSession *session, CxwlDepthFrameExCallback frame, CxwlDepthEventCallback event, void *user);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `frame` | in | 帧回调，可为 NULL。数据在回调返回后失效。 |
| `event` | in | 状态事件回调，可为 NULL；事件后读取状态。 |
| `user` | in | 原样传递给回调的上下文；有效期须覆盖回调订阅。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。

**说明** 替换 Subscribe。所有图像、字符串与元数据仅在回调中有效。SNR 是 U8 首峰测量值，不是概率。质量图 data 为 NULL 或宽高为 0 时跳过该平面，全零像素是可读数据；不得混用跨代次的质量数据。

## CxwlDepth_AbiVersion

查询运行库的 C ABI 版本。

```c
uint32_t CxwlDepth_AbiVersion(void);
```


**返回值** 运行库编译时的 CXWL_DEPTH_ABI_VERSION；调用方应与配套头文件的同名宏比较。

## CxwlDepth_Connect

使用默认路径自动创建并启动采集会话。

```c
CxwlDepthResult CxwlDepth_Connect(uint32_t mode, CxwlDepthFrameCallback frame, CxwlDepthEventCallback event, void *user, CxwlDepthSession **session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `mode` | in | 公开的 SDK 采集档位常量。 |
| `frame` | in | 帧回调，可为 NULL。数据在回调返回后失效。 |
| `event` | in | 状态事件回调，可为 NULL；事件后读取状态。 |
| `user` | in | 原样传递给回调的上下文；有效期须覆盖回调订阅。 |
| `session` | out | 输出句柄，失败为 NULL；必须在最终关闭成功后停止使用。 |

**返回值** OK 请求已排队；INVALID_ARGUMENT 参数无效；BUSY 已有活动会话／管理器忙；WRONG_THREAD 线程错误；DEVICE_NOT_FOUND 指定目标失效；UNAVAILABLE 离线保护或初始化失败。

**说明** 默认自动选择设备；可先通过 SetConnectionTarget 指定本次连接目标。需要直接传入连接策略和路径时使用 ConnectWithOptions。返回 OK 仅表示请求已接受。

## CxwlDepth_Disconnect

停止采集并在后台作业退出后释放会话。

```c
CxwlDepthResult CxwlDepth_Disconnect(CxwlDepthSession *session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |

**返回值** OK 已释放；BUSY 退出尚未完成或仍在回调；INVALID_ARGUMENT 句柄无效；WRONG_THREAD 线程错误；UNAVAILABLE 内部操作失败。

**说明** BUSY 表示仍在退出，继续派发事件并重试。只有 OK 后句柄失效。

## CxwlDepth_Open

使用显式路径创建停止状态的会话。

```c
CxwlDepthResult CxwlDepth_Open(const CxwlDepthOptions *options, CxwlDepthSession **session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `options` | in | 带 size 和 abi_version 的选项，字符串在调用期间有效。 |
| `session` | out | 输出句柄，失败为 NULL；必须在最终关闭成功后停止使用。 |

**返回值** OK 已创建停止状态会话；INVALID_ARGUMENT 路径或选项无效；BUSY 已有会话／管理器；WRONG_THREAD 与已有应用事件循环的所有者线程不一致；UNAVAILABLE 初始化失败。

**说明** 初始档位为 CXWL_DEPTH_BOARD，本函数不自动采集。依次 Subscribe、SelectDevice／SetMode、Start。options 不可为 NULL。

## CxwlDepth_Close

停止并释放会话，退出语义与 Disconnect 一致。

```c
CxwlDepthResult CxwlDepth_Close(CxwlDepthSession *session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |

**返回值** OK 已释放；BUSY 退出尚未完成或仍在回调；INVALID_ARGUMENT 句柄无效；WRONG_THREAD 线程错误；UNAVAILABLE 内部操作失败。

**说明** BUSY 表示仍在退出，继续派发事件并重试。只有 OK 后句柄失效。

## CxwlDepth_Subscribe

设置图像帧及事件回调，替换 SubscribeEx。

```c
CxwlDepthResult CxwlDepth_Subscribe(CxwlDepthSession *session, CxwlDepthFrameCallback frame, CxwlDepthEventCallback event, void *user);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `frame` | in | 帧回调，可为 NULL。数据在回调返回后失效。 |
| `event` | in | 状态事件回调，可为 NULL；事件后读取状态。 |
| `user` | in | 原样传递给回调的上下文；有效期须覆盖回调订阅。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。

**说明** 替换 SubscribeEx。回调期间允许状态查询；控制操作须在回调返回后执行。

## CxwlDepth_Poll

在独立 C 程序的所有者线程推进事件。

```c
CxwlDepthResult CxwlDepth_Poll(CxwlDepthSession *session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |

**返回值** OK 已推进事件循环；INVALID_ARGUMENT 句柄无效或宿主已有事件循环；WRONG_THREAD 非所有者线程；BUSY 回调中禁止嵌套派发；UNAVAILABLE 派发异常。

**说明** Qt 应用在主线程创建会话并使用自身事件循环，不调用 Poll。

## CxwlDepth_WaitForEvent

在独立 C/C++ 程序的所有者线程派发事件，等待会话回调或超时。

```c
CxwlDepthResult CxwlDepth_WaitForEvent(CxwlDepthSession *session, uint32_t timeout_ms, uint32_t *dispatched);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `timeout_ms` | in | 最长等待时间（毫秒，0 至 INT32_MAX）。0 只处理已就绪事件，超出上限返回 INVALID_ARGUMENT。 |
| `dispatched` | out | 派发至少一次该会话的帧或事件回调时为 1，等待超时或无就绪回调时为 0。 |

**返回值** OK 等待结束，可读取 dispatched；INVALID_ARGUMENT 句柄、超时或输出参数无效，或宿主自带事件循环；WRONG_THREAD 非所有者线程；BUSY 回调中禁止嵌套派发；UNAVAILABLE 派发异常。

**说明** 超时是正常结果。已开始的回调会执行完毕，耗时可超过 timeout_ms。未订阅回调时仍会推进内部事件。Qt 应用使用自身事件循环。

**引入版本** 2.2.0

## CxwlDepth_ListDevices (buffer)

列出登记设备，停止和采集会话均可查询。

```c
CxwlDepthResult CxwlDepth_ListDevices(CxwlDepthSession *session, char *buffer, uint32_t *size);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `buffer` | out | UTF-8 JSON 缓冲区；NULL 仅查询所需容量。 |
| `size` | inout | 输入缓冲区字节容量。传 NULL 缓冲区或返回 BUFFER_TOO_SMALL 时，写回含 NUL 的所需字节数。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 缓冲区不足，按写回的字节数重试；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。

**已弃用** 自 2.2.0 弃用。请使用 CxwlDepth_ListDevicesAlloc 取得一次分配的独立快照，并调用 CxwlDepth_FreeJson 释放。

## CxwlDepth_GetState (buffer)

获取 UTF-8 JSON 状态与详细诊断。

```c
CxwlDepthResult CxwlDepth_GetState(CxwlDepthSession *session, char *buffer, uint32_t *size);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `buffer` | out | UTF-8 JSON 缓冲区；NULL 仅查询所需容量。 |
| `size` | inout | 输入缓冲区字节容量。传 NULL 缓冲区或返回 BUFFER_TOO_SMALL 时，写回含 NUL 的所需字节数。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 缓冲区不足，按写回的字节数重试；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。

**说明** 业务状态判断使用 GetSessionStatus；本接口提供便于记录和排查问题的详细信息。

**已弃用** 自 2.2.0 弃用。请使用 CxwlDepth_GetStateAlloc 取得一次分配的独立快照，并调用 CxwlDepth_FreeJson 释放。

## CxwlDepth_SelectDevice

在停止且空闲时选择登记设备。

```c
CxwlDepthResult CxwlDepth_SelectDevice(CxwlDepthSession *session, const char *device_id_utf8);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `device_id_utf8` | in | 枚举得到的设备 ID，不使用列表索引。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。DEVICE_NOT_FOUND 登记目标不存在、未就绪或检查 ID 已失效。

## CxwlDepth_SetMode

选择当前会话的分辨率和精度档位。采集中切档会异步重启，Stop 后再 Start 保留档位。

```c
CxwlDepthResult CxwlDepth_SetMode(CxwlDepthSession *session, uint32_t mode);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `mode` | in | 公开的 SDK 采集档位常量。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。DEVICE_NOT_FOUND 登记目标不存在、未就绪或检查 ID 已失效。

## CxwlDepth_Start

启动已选择且准备就绪的设备，适用于 Open 和 Connect。

```c
CxwlDepthResult CxwlDepth_Start(CxwlDepthSession *session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |

**返回值** OK 启动请求已受理或已在稳定采集，DEVICE_NOT_FOUND 设备尚未准备，BUSY 正在启动、切档、恢复、停止或仍在回调，INVALID_ARGUMENT 句柄无效，WRONG_THREAD 线程错误，UNAVAILABLE 内部操作失败。

**说明** 在 STOPPED 且空闲时启动。稳定出流时重复调用保留当前帧和 session_epoch。需要重新启动采集时调用 CxwlDepth_Reconnect。

## CxwlDepth_Stop

停止采集但保留句柄、回调和配置，适用于所有会话。

```c
CxwlDepthResult CxwlDepth_Stop(CxwlDepthSession *session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |

**返回值** OK 停止请求已受理；INVALID_ARGUMENT 句柄无效；WRONG_THREAD 线程错误；BUSY 仍在回调；UNAVAILABLE 内部操作失败。

**说明** OK 表示停止请求已受理，句柄保持有效；GetSessionStatus 在清理结束后变为 STOPPED。等待空闲后可 Start。

## CxwlDepth_Reconnect

重新启动当前设备采集并保留会话。

```c
CxwlDepthResult CxwlDepth_Reconnect(CxwlDepthSession *session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。DEVICE_NOT_FOUND 登记目标不存在、未就绪或检查 ID 已失效。

## CxwlDepth_RecoverDevice

清理所选设备的故障状态，并恢复配套采集运行环境。

```c
CxwlDepthResult CxwlDepth_RecoverDevice(CxwlDepthDeviceManager *manager, const char *device_id_utf8);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效设备管理器，必须在创建它的线程使用。 |
| `device_id_utf8` | in | 旧机用已登记 ID。CX101 客户机传入同一管理器本次扫描中可选设备的 device_id。 |

**返回值** OK 恢复请求已受理；BUSY 仍有采集句柄或操作进行中；DEVICE_NOT_FOUND 设备未登记或未就绪；INVALID_ARGUMENT 参数无效；WRONG_THREAD 线程错误；UNAVAILABLE 无法受理。

**说明** 先调用 Disconnect 至 OK。操作受理后继续 PollDeviceManager，收到 RECOVERY_CHANGED 后通过 CxwlDepth_GetDeviceManagerStateAlloc 查询 recovery 对象。仅 state=ready 表示完成。CX101 客户机只执行固件允许的本机恢复动作，恢复后需重新扫描再按整机号连接。旧机保留故障证据、核对采集所有权、清理已退出的故障锁并按需更新配套运行文件，之后使用 ConnectWithOptions 连接。

## CxwlDepth_CheckUsb

停止且空闲时只读检查 USB 接入，核对物理 USB 网卡、相机序号及设备实例标识。

```c
CxwlDepthResult CxwlDepth_CheckUsb(CxwlDepthSession *session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。

## CxwlDepth_GetUsbStatus (buffer)

读取 USB 检查／登记诊断 JSON。

```c
CxwlDepthResult CxwlDepth_GetUsbStatus(CxwlDepthSession *session, char *buffer, uint32_t *size);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `buffer` | out | UTF-8 JSON 缓冲区；NULL 仅查询所需容量。 |
| `size` | inout | 输入缓冲区字节容量。传 NULL 缓冲区或返回 BUFFER_TOO_SMALL 时，写回含 NUL 的所需字节数。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 缓冲区不足，按写回的字节数重试；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。

**已弃用** 自 2.2.0 弃用。请使用 CxwlDepth_GetUsbStatusAlloc 取得一次分配的独立快照，并调用 CxwlDepth_FreeJson 释放。

## CxwlDepth_EnrollUsb

基于有效检查 ID 登记设备，可选择随后启动采集。

```c
CxwlDepthResult CxwlDepth_EnrollUsb(CxwlDepthSession *session, uint64_t check_id, uint32_t start_after);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效采集句柄，必须在创建它的线程使用。 |
| `check_id` | in | 当前有效的 USB 检查 ID；插拔、停止或登记库变化后重新检查。 |
| `start_after` | in | 0 仅登记；1 在登记成功后开始采集。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 检查 ID 失效、USB 登记无法受理或内部操作失败。

## CxwlDepth_OpenDeviceManager

打开可选设备管理器。

```c
CxwlDepthResult CxwlDepth_OpenDeviceManager(const CxwlDepthOptions *options, CxwlDepthEventCallback event, void *user, CxwlDepthDeviceManager **manager);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `options` | in | 带 size 和 abi_version 的选项，字符串在调用期间有效。 |
| `event` | in | 状态事件回调，可为 NULL；事件后读取状态。 |
| `user` | in | 原样传递给回调的上下文；有效期须覆盖回调订阅。 |
| `manager` | out | 输出句柄，失败为 NULL；必须在最终关闭成功后停止使用。 |

**返回值** OK 已创建；INVALID_ARGUMENT 输出指针、路径或选项无效；BUSY 已有会话／管理器或正在切换；WRONG_THREAD 与已有应用事件循环的所有者线程不一致；UNAVAILABLE 初始化失败。

**说明** options 可以为 NULL，使用默认用户登记目录及共享库运行目录。每进程最多一个管理器和一个采集会话；管理器存在时由 Connect 系列借用同一内部会话。

## CxwlDepth_CloseDeviceManager

关闭空闲管理器，必须先释放采集会话。

```c
CxwlDepthResult CxwlDepth_CloseDeviceManager(CxwlDepthDeviceManager *manager);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。

## CxwlDepth_PollDeviceManager

推进独立程序的管理器事件。

```c
CxwlDepthResult CxwlDepth_PollDeviceManager(CxwlDepthDeviceManager *manager);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |

**返回值** OK 已派发事件；INVALID_ARGUMENT 句柄无效或宿主已有事件循环；WRONG_THREAD 非所有者线程；BUSY 回调中禁止嵌套派发；UNAVAILABLE 派发异常。

**说明** Qt 应用使用自身事件循环；独立程序即使没有采集句柄也可推进管理器事件。

## CxwlDepth_ListSavedDevices (buffer)

列出保存的设备及不透明 ID，不代表当前在线。

```c
CxwlDepthResult CxwlDepth_ListSavedDevices(CxwlDepthDeviceManager *manager, char *buffer, uint32_t *size);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |
| `buffer` | out | UTF-8 JSON 缓冲区；NULL 仅查询所需容量。 |
| `size` | inout | 输入缓冲区字节容量。传 NULL 缓冲区或返回 BUFFER_TOO_SMALL 时，写回含 NUL 的所需字节数。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 缓冲区不足，按写回的字节数重试；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。

**已弃用** 自 2.2.0 弃用。请使用 CxwlDepth_ListSavedDevicesAlloc 取得一次分配的独立快照，并调用 CxwlDepth_FreeJson 释放。

## CxwlDepth_SetActiveDevice

在无采集会话时保存默认设备。

```c
CxwlDepthResult CxwlDepth_SetActiveDevice(CxwlDepthDeviceManager *manager, const char *device_id_utf8);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |
| `device_id_utf8` | in | 枚举得到的设备 ID，不使用列表索引。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。DEVICE_NOT_FOUND 登记目标不存在、未就绪或检查 ID 已失效。

## CxwlDepth_RemoveSavedDevice

删除本机登记记录，不卸载驱动或板端程序。

```c
CxwlDepthResult CxwlDepth_RemoveSavedDevice(CxwlDepthDeviceManager *manager, const char *device_id_utf8);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |
| `device_id_utf8` | in | 枚举得到的设备 ID，不使用列表索引。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。DEVICE_NOT_FOUND 登记目标不存在、未就绪或检查 ID 已失效。

## CxwlDepth_ScanUsb

在管理器空闲时启动只读 USB 检查。

```c
CxwlDepthResult CxwlDepth_ScanUsb(CxwlDepthDeviceManager *manager);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。

## CxwlDepth_GetDeviceManagerState (buffer)

读取管理器 USB／维护详细状态 JSON。

```c
CxwlDepthResult CxwlDepth_GetDeviceManagerState(CxwlDepthDeviceManager *manager, char *buffer, uint32_t *size);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |
| `buffer` | out | UTF-8 JSON 缓冲区；NULL 仅查询所需容量。 |
| `size` | inout | 输入缓冲区字节容量。传 NULL 缓冲区或返回 BUFFER_TOO_SMALL 时，写回含 NUL 的所需字节数。 |

**返回值** OK 已写入结果；INVALID_ARGUMENT 句柄或输出指针无效；BUFFER_TOO_SMALL 缓冲区不足，按写回的字节数重试；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部查询失败。

**已弃用** 自 2.2.0 弃用。请使用 CxwlDepth_GetDeviceManagerStateAlloc 取得一次分配的独立快照，并调用 CxwlDepth_FreeJson 释放。

## CxwlDepth_SetConnectionTarget

设置下一次 CxwlDepth_Connect 的目标。同步返回 OK 时消耗，同步失败时保留。显式 CxwlDepth_ConnectWithOptions 独立使用自身选项。

```c
CxwlDepthResult CxwlDepth_SetConnectionTarget(CxwlDepthDeviceManager *manager, uint32_t target, uint64_t check_id);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |
| `target` | in | AUTO、SAVED 或 USB；仅 USB 可以搭配非零 check_id。 |
| `check_id` | in | 当前有效的 USB 检查 ID；插拔、停止或登记库变化后重新检查。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。DEVICE_NOT_FOUND 登记目标不存在、未就绪或检查 ID 已失效。

## CxwlDepth_MaintainBoardFiles

在采集句柄已释放后检查／修复或维护受管板端文件。

```c
CxwlDepthResult CxwlDepth_MaintainBoardFiles(CxwlDepthDeviceManager *manager, const char *device_id_utf8, uint32_t operation);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效管理器句柄，必须在创建它的线程使用。 |
| `device_id_utf8` | in | 旧机用已登记 ID。CX101 客户机传入同一管理器本次扫描中可选设备的 device_id。 |
| `operation` | in | BOARD_REPAIR 执行修复，BOARD_MAINTENANCE 执行维护。CX101 客户机仅执行固件预设动作，操作后需重新扫描。 |

**返回值** OK 已受理；INVALID_ARGUMENT 句柄或参数无效；BUSY 尚未空闲或仍在回调；WRONG_THREAD 非所有者线程；UNAVAILABLE 内部操作失败。DEVICE_NOT_FOUND 登记目标不存在、未就绪或检查 ID 已失效。

## CxwlDepth_GetFramePointCloud

从当前深度回调取得 RV1103 计算的同帧 XYZ 点云。

```c
CxwlDepthResult CxwlDepth_GetFramePointCloud(const CxwlDepthFrame *depth, CxwlDepthFrame *cloud);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `depth` | in | 当前 Subscribe 回调的深度帧指针，或 SubscribeEx 回调中的 &frame_ex->frame。 |
| `cloud` | out | 调用前设置 size。图像为有序的小端 float32 XYZ，缺测点为 (0,0,0)，单位为米。 |

**返回值** OK 已取得点云，UNAVAILABLE 当前线程没有匹配的板端点云，INVALID_ARGUMENT 参数无效，BUFFER_TOO_SMALL 输出结构太小。

**说明** 与深度共用网格、序号、时间戳和会话代次。所有借用指针仅在所属回调内有效，跨线程或异步使用前须复制。

## CxwlDepth_SavePointCloudPly

将一帧板端 XYZ 点云保存为二进制 PLY。

```c
CxwlDepthResult CxwlDepth_SavePointCloudPly(const CxwlDepthFrame *frame, const char *path_utf8);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `frame` | in | 实时深度回调帧、板端 XYZ 帧或调用方拥有的同帧 XYZ 副本。图像支持行填充。副本须保留原帧的 SDK 档位 mode，且图像尺寸须与档位匹配。 |
| `path_utf8` | in | 以 NUL 结尾的 UTF-8 文件路径。父目录须已存在。成功时原子替换同名文件。 |

**返回值** OK 表示完整文件已提交，INVALID_ARGUMENT 表示帧或路径参数无效，UNAVAILABLE 表示实时帧缺少同帧点云，或文件写入、提交失败。

**说明** 同步、无需会话，可在工作线程使用拥有的帧副本。文件采用 PLY 1.0 binary_little_endian， 依行列顺序写入有效点的 float32 XYZ（ToF 坐标系，米）。全缺测帧生成零顶点 PLY。 注释保存宽、高、SDK 档位、会话代次、序号、纳秒时间戳和时钟域。

## CxwlDepth_ListDevicesAlloc (Alloc)

一次分配并返回会话设备列表的 UTF-8 JSON 快照。

```c
CxwlDepthResult CxwlDepth_ListDevicesAlloc(CxwlDepthSession *session, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效句柄；必须在创建句柄的所有者线程调用。 |
| `json_utf8` | out | SDK 分配的 NUL 结尾字符串；失败为 NULL。不得用 free/delete 释放。 |
| `byte_count` | out | 字节数，包含 NUL；失败为 0。 |

**返回值** OK 已取得快照；INVALID_ARGUMENT 句柄或输出指针无效；WRONG_THREAD 非所有者线程；UNAVAILABLE 查询或分配失败。公共日志重入返回 BUSY。

**说明** 该副本独立于句柄和后续查询，有效期至 CxwlDepth_FreeJson。调用方必须恰好释放一次，允许在关闭句柄后或其他线程释放；释放与读取不可并发。字段与 CxwlDepth_ListDevices 相同。

## CxwlDepth_GetStateAlloc (Alloc)

一次分配并返回会话诊断状态的 UTF-8 JSON 快照。

```c
CxwlDepthResult CxwlDepth_GetStateAlloc(CxwlDepthSession *session, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效句柄；必须在创建句柄的所有者线程调用。 |
| `json_utf8` | out | SDK 分配的 NUL 结尾字符串；失败为 NULL。不得用 free/delete 释放。 |
| `byte_count` | out | 字节数，包含 NUL；失败为 0。 |

**返回值** OK 已取得快照；INVALID_ARGUMENT 句柄或输出指针无效；WRONG_THREAD 非所有者线程；UNAVAILABLE 查询或分配失败。公共日志重入返回 BUSY。

**说明** 该副本独立于句柄和后续查询，有效期至 CxwlDepth_FreeJson。调用方必须恰好释放一次，允许在关闭句柄后或其他线程释放；释放与读取不可并发。字段与 CxwlDepth_GetState 相同。

## CxwlDepth_GetUsbStatusAlloc (Alloc)

一次分配并返回会话 USB 状态的 UTF-8 JSON 快照。

```c
CxwlDepthResult CxwlDepth_GetUsbStatusAlloc(CxwlDepthSession *session, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 有效句柄；必须在创建句柄的所有者线程调用。 |
| `json_utf8` | out | SDK 分配的 NUL 结尾字符串；失败为 NULL。不得用 free/delete 释放。 |
| `byte_count` | out | 字节数，包含 NUL；失败为 0。 |

**返回值** OK 已取得快照；INVALID_ARGUMENT 句柄或输出指针无效；WRONG_THREAD 非所有者线程；UNAVAILABLE 查询或分配失败。公共日志重入返回 BUSY。

**说明** 该副本独立于句柄和后续查询，有效期至 CxwlDepth_FreeJson。调用方必须恰好释放一次，允许在关闭句柄后或其他线程释放；释放与读取不可并发。字段与 CxwlDepth_GetUsbStatus 相同。

## CxwlDepth_ListSavedDevicesAlloc (Alloc)

一次分配并返回已登记设备列表的 UTF-8 JSON 快照。

```c
CxwlDepthResult CxwlDepth_ListSavedDevicesAlloc(CxwlDepthDeviceManager *manager, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效句柄；必须在创建句柄的所有者线程调用。 |
| `json_utf8` | out | SDK 分配的 NUL 结尾字符串；失败为 NULL。不得用 free/delete 释放。 |
| `byte_count` | out | 字节数，包含 NUL；失败为 0。 |

**返回值** OK 已取得快照；INVALID_ARGUMENT 句柄或输出指针无效；WRONG_THREAD 非所有者线程；UNAVAILABLE 查询或分配失败。公共日志重入返回 BUSY。

**说明** 该副本独立于句柄和后续查询，有效期至 CxwlDepth_FreeJson。调用方必须恰好释放一次，允许在关闭句柄后或其他线程释放；释放与读取不可并发。字段与 CxwlDepth_ListSavedDevices 相同。

## CxwlDepth_ListAttachedDevicesAlloc

在空闲管理器的所有者线程同步枚举已配置 USB 网卡，返回本轮 scan_id 和 devices。

```c
CxwlDepthResult CxwlDepth_ListAttachedDevicesAlloc(CxwlDepthDeviceManager *manager, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 空闲的设备管理器。 |
| `json_utf8` | out | SDK 分配的快照。失败时为 NULL。 |
| `byte_count` | out | 含结尾 NUL 的字节数。失败时为 0。 |

**说明** 每个接口独立核验，旧机或核验失败的设备不可按整机号选择。调用 CxwlDepth_FreeJson 释放快照。

**返回值** 成功返回 OK。处于离线模式或运行环境不可用时返回 UNAVAILABLE。

## CxwlDepth_QueryFirmwareAlloc

在管理器所有者线程重新读取当前相机的服务版本，可选核实镜像构建号。

```c
CxwlDepthResult CxwlDepth_QueryFirmwareAlloc(CxwlDepthDeviceManager *manager, const char *sn_utf8, const char *scan_id_utf8, uint32_t flags, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 已完成枚举且空闲的管理器。 |
| `sn_utf8` | in | 选中的 12 位大写整机 S/N，支持 4-4-4 分组。 |
| `scan_id_utf8` | in | 同一管理器上最近一次有效的 scan_id。 |
| `flags` | in | 传 0 只访问相机服务。传 CXWL_DEPTH_FIRMWARE_REQUIRE_BUILD 同时要求核实镜像构建号。 |
| `json_utf8` | out | 调用 CxwlDepth_FreeJson 释放的 UTF-8 快照。失败时为 NULL。 |
| `byte_count` | out | 含结尾 NUL 的字节数。失败时为 0。 |

**说明** 只读且同步。成功后同一扫描仍可连接，不会开始采集或登记主机。失败时应重新枚举。

**返回值** 成功返回 OK。换机或扫描过期返回 DEVICE_NOT_FOUND。缺少要求的实读信息返回 UNAVAILABLE。

## CxwlDepth_ConnectByProductSn

使用同一空闲管理器最近一次扫描的 scan_id 和 12 位大写整机 S/N 连接，支持 4-4-4 分组。

```c
CxwlDepthResult CxwlDepth_ConnectByProductSn(CxwlDepthDeviceManager *manager, const char *sn_utf8, const char *scan_id_utf8, uint32_t mode, CxwlDepthFrameCallback frame, CxwlDepthEventCallback event, void *user, CxwlDepthSession **session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 空闲的设备管理器。 |
| `sn_utf8` | in | 选定的整机 S/N。 |
| `scan_id_utf8` | in | 最新一次可用的扫描标识。 |
| `mode` | in | SDK 的六档模式之一。 |
| `frame` | in | 可选的借用帧回调。 |
| `event` | in | 可选事件回调。 |
| `user` | in | 传给回调的用户指针。 |
| `session` | out | 成功时返回采集句柄，失败为 NULL。 |

**说明** 启动前同步复核唯一设备、签发证书、启动 ID 和网卡。不登记主机。管理器须保留至断开完成。

**返回值** OK 表示已接受采集请求。重号、换机和过期扫描返回 DEVICE_NOT_FOUND。

## CxwlDepth_ApplyDualGreen

启动板端双绿校正或恢复出厂值。仅适用于支持此能力的已签发客户机。

```c
CxwlDepthResult CxwlDepth_ApplyDualGreen(CxwlDepthDeviceManager *manager, const char *sn_utf8, const char *scan_id_utf8, uint32_t operation);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 所有者线程上的空闲管理器。先完成停采和断开。 |
| `sn_utf8` | in | 本次扫描的整机号。 |
| `scan_id_utf8` | in | 最近一次扫描的标识。 |
| `operation` | in | CXWL_DEPTH_RGB_MEASURE 或 CXWL_DEPTH_RGB_RESTORE_FACTORY。 |

**返回值** OK 表示已受理。目标变化返回 DEVICE_NOT_FOUND。回调重入或正在采集返回 BUSY。

**说明** 继续调用 PollDeviceManager，收到 MAINTENANCE_CHANGED 后读取 maintenance。仅 state=ready 且 rgb_lsc.verified 为真表示完成。

## CxwlDepth_GetProductInfoAlloc

取得按号连接时核验的整机、参数及能力快照，使用 CxwlDepth_FreeJson 释放。

```c
CxwlDepthResult CxwlDepth_GetProductInfoAlloc(CxwlDepthSession *session, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 按整机号连接的采集句柄。 |
| `json_utf8` | out | SDK 分配的快照。失败时为 NULL。 |
| `byte_count` | out | 含结尾 NUL 的字节数。失败时为 0。 |

**返回值** 成功返回 OK。旧机或非整机号会话返回 UNAVAILABLE。

## CxwlDepth_GetDeviceManagerStateAlloc (Alloc)

一次分配并返回设备管理器诊断状态的 UTF-8 JSON 快照。

```c
CxwlDepthResult CxwlDepth_GetDeviceManagerStateAlloc(CxwlDepthDeviceManager *manager, char **json_utf8, uint32_t *byte_count);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 有效句柄；必须在创建句柄的所有者线程调用。 |
| `json_utf8` | out | SDK 分配的 NUL 结尾字符串；失败为 NULL。不得用 free/delete 释放。 |
| `byte_count` | out | 字节数，包含 NUL；失败为 0。 |

**返回值** OK 已取得快照；INVALID_ARGUMENT 句柄或输出指针无效；WRONG_THREAD 非所有者线程；UNAVAILABLE 查询或分配失败。公共日志重入返回 BUSY。

**说明** 该副本独立于句柄和后续查询，有效期至 CxwlDepth_FreeJson。调用方必须恰好释放一次，允许在关闭句柄后或其他线程释放；释放与读取不可并发。字段与 CxwlDepth_GetDeviceManagerState 相同。

## CxwlDepth_FreeJson

释放任意分配型 JSON 接口返回的字符串。

```c
CxwlDepthResult CxwlDepth_FreeJson(char *json_utf8);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `json_utf8` | in | 尚未释放的 SDK 分配地址，或 NULL。禁止传入回调内借用的元数据地址。 |

**返回值** OK 已释放或参数为 NULL；INVALID_ARGUMENT 地址不属于尚未释放的 SDK JSON；BUSY 日志回调内重入；UNAVAILABLE 内部异常。

**说明** 可在任意线程、句柄关闭后调用；同一地址只能释放一次。不能与该地址的读取并发。需在卸载共享库前释放所有副本。

## CxwlDepth_GetMotionCapabilities

核对已选设备并查询 IMU 能力。

```c
CxwlDepthResult CxwlDepth_GetMotionCapabilities(CxwlDepthSession *session, CxwlDepthMotionCapabilities *out);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 所有者线程上的已选机会话。 |
| `out` | out | 预先填写 size 的能力结构。 |

**返回值** 旧服务返回 OK 和零掩码。未选机返回 DEVICE_NOT_FOUND，忙时返回 BUSY。

**说明** 此查询需要设备通信。开流时还会重新核对设备和服务能力。

## CxwlDepth_SetMotionOptions

停采且空闲时配置 IMU。此操作不会自动开流。

```c
CxwlDepthResult CxwlDepth_SetMotionOptions(CxwlDepthSession *session, const CxwlDepthMotionOptions *options);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 所有者线程上的会话。 |
| `options` | in | 填写 size 和 profile，未用字段置零。 |

**返回值** 成功返回 OK。旧服务开启 IMU 返回 UNAVAILABLE，运行中返回 BUSY，选项无效返回 INVALID_ARGUMENT。

## CxwlDepth_SubscribeImu

订阅或取消 IMU 批次，独立于图像和事件回调。

```c
CxwlDepthResult CxwlDepth_SubscribeImu(CxwlDepthSession *session, CxwlDepthImuCallback callback, void *user);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 所有者线程上的会话。 |
| `callback` | in | 接收函数，传 NULL 取消。取消后仍需停采才能关闭硬件。 |
| `user` | in | 自定义指针，传给本回调。 |

**返回值** 成功返回 OK，回调内修改订阅返回 BUSY，跨线程返回 WRONG_THREAD。

## CxwlDepth_GetMotionStatus

读取当前代次的 IMU 运行状态与统计。

```c
CxwlDepthResult CxwlDepth_GetMotionStatus(CxwlDepthSession *session, CxwlDepthMotionStatus *out);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 所有者线程上的会话，可在 IMU 回调内读取。 |
| `out` | out | 预先填写 size 的状态结构。 |

**返回值** 成功返回 OK，结构容量不足返回 BUFFER_TOO_SMALL。

**说明** 停采后保留统计，重新配置或新一代开流时清零。停采完成由 GetSessionStatus 判断。

## CxwlDepth_OpenSelectedDevice

在管理器上选定相机，创建停采状态的会话，便于先查能力再开流。

```c
CxwlDepthResult CxwlDepth_OpenSelectedDevice(CxwlDepthDeviceManager *manager, const char *identifier_utf8, const char *scan_id_utf8, CxwlDepthSession **session);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `manager` | in | 空闲的设备管理器，保留至会话关闭。 |
| `identifier_utf8` | in | 旧机传 ListSavedDevicesAlloc 的设备 ID，客户机传整机 S/N。 |
| `scan_id_utf8` | in | 旧机必须传 NULL。客户机传最近一次 ListAttachedDevicesAlloc 的 scan_id。 |
| `session` | out | 成功时返回句柄，失败为 NULL。 |

**返回值** OK 已选机。无效输入返回 INVALID_ARGUMENT，扫描过期或目标变化返回 DEVICE_NOT_FOUND。

**说明** 不自动登记、不启动采集。通过 SubscribeEx 和 SubscribeImu 订阅，配置完成后调用 Start。

## CxwlDepth_GetDeviceCapabilities

查询已选设备的可用传感器、档位和安装角度。

```c
CxwlDepthResult CxwlDepth_GetDeviceCapabilities(CxwlDepthSession *session, CxwlDepthDeviceCapabilities *out);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 所有者线程上的会话。 |
| `out` | out | 填写 size 的输出结构。 |

**返回值** OK 查询成功，结构过小返回 BUFFER_TOO_SMALL，未选机返回 DEVICE_NOT_FOUND，设备不可用返回 UNAVAILABLE。

**说明** 停采时同步核对服务。稳定采集中读取当前代次的快照。切换中或回调内返回 BUSY。

## CxwlDepth_SetTofMount

为已核对的单台设备保存或清除本机 ToF 装配方向。

```c
CxwlDepthResult CxwlDepth_SetTofMount(CxwlDepthSession *session, uint32_t tof_index, int32_t degrees);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 停采且空闲的会话。 |
| `tof_index` | in | 物理 ToF 索引，当前只支持 0。 |
| `degrees` | in | 0、90 或 CXWL_TOF_MOUNT_UNKNOWN。 |

**返回值** OK 本机设置已更新，角度无效返回 INVALID_ARGUMENT。设备已声明角度时拒绝覆盖并返回 UNAVAILABLE。

**说明** 仅在设备档案旁保存。不会修改相机、原生像素、板端 XYZ 或外参。

## CxwlDepth_ConfigureStreams

核对已选设备支持的组合，一次设置深度来源、档位及可选 IMU。

```c
CxwlDepthResult CxwlDepth_ConfigureStreams(CxwlDepthSession *session, const CxwlDepthStreamOptions *options);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `session` | in | 停采且空闲的会话。 |
| `options` | in | 初始化后的采集选项。 |

**返回值** OK 配置成功，参数无效返回 INVALID_ARGUMENT，不支持的来源或组合返回 UNAVAILABLE。

**说明** 请求失败不会自动改选其他来源或关闭 IMU。成功后仍需调用 Start。

## 结构体成员

### CxwlDepthCapabilities

ABI v3 的六档采集能力、图像格式、测量质量数据和会话能力。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `mode_count` | `uint32_t` | modes 数组中的有效模式数。 |
| `modes[6]` | `uint32_t` | 本 SDK 支持的六个板端模式。 |
| `depth_width` | `uint32_t` | 基线 48×32 深度图宽度，实际尺寸从帧读取。 |
| `depth_height` | `uint32_t` | 基线 48×32 深度图高度，实际尺寸从帧读取。 |
| `depth_pixel_format` | `uint32_t` | 深度像素格式，当前为 CXWL_DEPTH_PIXEL_F32_LE。 |
| `video_width` | `uint32_t` | 原视频宽度，单位为像素。 |
| `video_height` | `uint32_t` | 原视频高度，单位为像素。 |
| `video_pixel_format` | `uint32_t` | 视频像素格式，当前为 CXWL_DEPTH_PIXEL_RGB8。 |
| `has_snr` | `uint32_t` | 为 1 时，可通过扩展帧取得首峰 SNR 图。 |
| `has_valid_mask` | `uint32_t` | 为 1 时，可通过扩展帧取得测距有效位图。 |
| `synchronized_rgb_depth` | `uint32_t` | 默认采集的视频与深度同步标志，当前为 0。三路同步能力由所选设备服务单独确认。 |
| `max_sessions` | `uint32_t` | 同一进程的最大采集会话数，当前固定为 1。 |

### CxwlDepthConnectOptions

指定一次自动连接的采集档位、设备目标和准备策略。

先清零结构体，再设置大小、ABI 版本和档位。已有设备管理器时，两个路径字段须填 NULL，由管理器提供路径。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `abi_version` | `uint32_t` | 填写 CXWL_DEPTH_ABI_VERSION。 |
| `mode` | `uint32_t` | 请求的采集档位，取公开的 SDK 采集档位常量。 |
| `target` | `uint32_t` | 设备目标，取 CXWL_DEPTH_TARGET_AUTO、CXWL_DEPTH_TARGET_SAVED 或 CXWL_DEPTH_TARGET_USB。 |
| `usb_check_id` | `uint64_t` | 指定 USB 目标时可传入当前管理器签发的有效检查 ID。0 表示未指定。 |
| `policy` | `uint32_t` | 设备准备策略，参见 CXWL_DEPTH_CONNECT_PREPARE 等常量。 |
| `runtime_directory_utf8` | `const char *` | SDK 运行目录的绝对路径。默认使用共享库所在目录或管理器的路径。 |
| `device_store_utf8` | `const char *` | 设备档案文件的绝对路径。默认使用当前用户档案或管理器的路径。 |
| `device_id_utf8` | `const char *` | 可选设备标识，仅用于 CXWL_DEPTH_TARGET_SAVED。为 NULL 时使用当前选中的设备。 |

### CxwlDepthDeviceCapabilities

已选设备支持的流组合。掩码第 mode-1 位对应公开档位 mode。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设置为 sizeof(CxwlDepthDeviceCapabilities)。 |
| `platform` | `uint32_t` | CXWL_PLATFORM_*，未声明时为 UNSPECIFIED。 |
| `rgb_count` | `uint32_t` | 可用的彩色源数量。 |
| `tof_count` | `uint32_t` | 可用的深度源数量，当前为 1。 |
| `imu_count` | `uint32_t` | 可用的独立 IMU 数量，当前为 0 或 1。 |
| `depth_modes` | `uint32_t` | RGB 与主 ToF 可用的档位掩码。 |
| `imu_modes` | `uint32_t` | 可同时启用独立 IMU 的档位掩码。 |
| `tof_mount_degrees` | `int32_t` | 主 ToF 相对 RGB 的方向，未知为 -1。 |
| `mount_source` | `uint32_t` | CXWL_MOUNT_SOURCE_*。 |

### CxwlDepthDeviceInfo

当前选中设备的档案信息和本会话观察到的标定版本。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `profile_ready` | `uint32_t` | 为 1 时，设备档案已达到连接准备条件。 |
| `device_id_utf8[128]` | `char` | SDK 用于标识当前设备的 UTF-8 字符串。 |
| `name_utf8[256]` | `char` | 设备档案中的显示名称。 |
| `serial_utf8[128]` | `char` | 设备档案中的序列号。 |
| `calibration_release_utf8[96]` | `char` | 最近深度元数据 calibration_release 的副本，与标定结构中的 board_release_utf8 同源。未观察到时为空。 |

### CxwlDepthErrorInfo

当前线程最近一次同步 API 失败的结果和诊断信息。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `code` | `CxwlDepthResult` | 最近一次记录的 API 错误码。尚无记录时为 CXWL_DEPTH_OK。 |
| `function_utf8[96]` | `char` | 产生错误的公开 API 名称。 |
| `message_utf8[512]` | `char` | 该错误码的简短诊断说明。 |

### CxwlDepthFrame

视频或深度回调提供的一帧图像及其采集信息。

帧和它引用的地址仅在回调期间有效。需要在回调返回后处理时，请先复制所需图像和字符串。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | SDK 填写的字节数。读取成员前可核对 size 至少覆盖该成员的偏移与大小。 |
| `stream` | `uint32_t` | 帧所属的数据流，取 CXWL_DEPTH_STREAM_* 常量。 |
| `mode` | `uint32_t` | 采集档位，取公开的 SDK 采集档位常量。 |
| `coordinate` | `uint32_t` | 深度为 CXWL_DEPTH_COORDINATE_SENSOR_RADIAL，视频为 CXWL_DEPTH_COORDINATE_NONE。 |
| `session_epoch` | `uint64_t` | SDK 生成的会话代次，用于区分重启、换档或恢复前后的帧。 |
| `sequence` | `uint64_t` | 帧在所属数据流内的序号。深度流使用板端测量序号。 |
| `timestamp_ns` | `uint64_t` | 帧时间戳，单位为纳秒。时钟来源由 clock_domain 指定。 |
| `clock_domain` | `uint32_t` | 同步三路均使用板端单调时钟。普通采集的视频使用主机单调时钟。 |
| `device_id_utf8` | `const char *` | 帧来源设备的 UTF-8 标识。 |
| `capture_generation_utf8` | `const char *` | 当前板端采集代次的不透明 UTF-8 标识，按字节判等。 |
| `image` | `CxwlDepthImage` | 帧的主图像。视频为 RGB8，深度为小端 float32 径向距离（米），0 表示缺测。 |
| `metadata_json_utf8` | `const char *` | 回调期间借用的 UTF-8 JSON，可能为 NULL，禁止传给 CxwlDepth_FreeJson。普通视频帧为空。已同步的彩色帧和深度帧均带有同组 sync 对象。 |

### CxwlDepthFrameEx

扩展帧回调提供的基础帧和同帧测量质量图。

质量图可用时，与深度帧的采集代次、序号和像素位置对应。所有图像与字符串在回调返回后失效。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | SDK 填写的扩展帧结构体字节大小。 |
| `frame` | `CxwlDepthFrame` | 本次回调的图像帧及元数据。 |
| `snr` | `CxwlDepthImage` | 非空时 pixel_format 为 CXWL_DEPTH_PIXEL_U8，表示首峰信噪比。视频或无同帧质量数据时，图像为空。 |
| `valid_mask` | `CxwlDepthImage` | 板端原始有效位图，格式为 CXWL_DEPTH_PIXEL_U8。0 表示无效，1 仍可能对应距离 0。仅使用同帧同位置有效位为 1 且径向距离为有限正数的测距点。视频或缺少同帧质量数据时图像为空。 |

### CxwlDepthImage

描述一幅图像的像素缓冲区、尺寸、行跨度和格式。

非空图像须满足 row_stride_bytes >= width * bpp 及 byte_count >= (height - 1) * row_stride_bytes + width * bpp。乘法前先转为 uint64_t，用 64 位无符号算术计算所需字节数并与 byte_count 比较。RGB8、F32_LE、U8 的 bpp 分别为 3、4、1。SDK 空图像的 data 为 NULL，宽高为 0。若图像通过帧回调提供，缓冲区在回调返回后失效。

| 成员 | 类型 | 说明 |
|---|---|---|
| `data` | `const void *` | 像素缓冲区的只读地址。无图像数据时为 NULL。 |
| `byte_count` | `uint64_t` | 缓冲区可读的总字节数，可包含行填充。 |
| `width` | `uint32_t` | 每行的像素数。 |
| `height` | `uint32_t` | 图像行数。 |
| `row_stride_bytes` | `uint32_t` | 相邻两行起始地址的字节间隔，含行填充。 |
| `pixel_format` | `uint32_t` | 像素格式，使用 CXWL_DEPTH_PIXEL_* 常量。 |

### CxwlDepthImuBatch

IMU 批次。指针和样本均仅在本次回调中有效。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` |  |
| `count` | `uint32_t` | 结构字节数及 samples 数组长度。 |
| `session_epoch` | `uint64_t` | 与图像流共用的会话代次。 |
| `capture_generation_utf8` | `const char *` | 借用的板端采集代次字符串。 |
| `imu_epoch` | `uint32_t` |  |
| `discontinuity` | `uint32_t` | IMU 连续区间编号、批次前的中断标志。 |
| `first_sequence` | `uint64_t` |  |
| `known_missing_before` | `uint64_t` | 首个序号和本批之前已知的缺失样本数。 |
| `fifo_done_ns` | `uint64_t` | 板端读完该批 FIFO 的单调时间，不代表单样本测量时间。 |
| `samples` | `const CxwlDepthImuSample *` | 按序号排列的样本。 |

### CxwlDepthImuRateLimiter

单路 IMU 消费者的选样状态。首次使用或更换相机时清零，跨批次保留。

| 成员 | 类型 | 说明 |
|---|---|---|
| `session_epoch` | `uint64_t` | 当前会话代次。 |
| `start_ns` | `uint64_t` | 首个选中样本的板端时刻，单位为纳秒。 |
| `last_ns` | `uint64_t` | 上一个选中样本的板端时刻，单位为纳秒。 |
| `imu_epoch` | `uint32_t` | 当前 IMU 连续区间编号。 |
| `started` | `uint32_t` | 当前区间已选中过有效样本时为 1。 |

### CxwlDepthImuSample

单个六轴样本，沿传感器自身 XYZ 轴排列。数组步长固定为 80 字节。

| 成员 | 类型 | 说明 |
|---|---|---|
| `sequence` | `uint64_t` | 当前采集代次内的样本序号。 |
| `timestamp_ns` | `uint64_t` | 板端单调时间估计，须检查 TIME_VALID。 |
| `earliest_ns` | `uint64_t` |  |
| `latest_ns` | `uint64_t` | 估计区间，须检查 INTERVAL_VALID。 |
| `tick24` | `uint32_t` |  |
| `flags` | `uint32_t` | 24 位芯片计数器及时间标志位。 |
| `gyro_raw[3]` | `int16_t` |  |
| `accel_raw[3]` | `int16_t` | 有符号原始读数。 |
| `gyro_rad_s[3]` | `float` | 角速度，弧度每秒。 |
| `specific_force_m_s2[3]` | `float` | 比力，米每二次方秒，包含静止时的重力响应。 |
| `reserved` | `uint32_t` | 保留为零。 |

### CxwlDepthManagerStatus

设备管理器的可操作状态、维护状态及 USB 检查结果标识。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `busy` | `uint32_t` | 为 1 时，采集会话或与其关联的后台操作处于忙状态。 |
| `can_manage` | `uint32_t` | 为 1 时，管理器空闲并可管理设备。 |
| `maintenance_running` | `uint32_t` | 为 1 时，板端文件维护正在执行。 |
| `usb_check_id` | `uint64_t` | 当前管理器签发的 USB 检查 ID。停止或登记库变化后失效，无有效结果时为 0。 |

### CxwlDepthMotionCapabilities

所选相机服务的 IMU 能力。imu_modes 的位序为公开档位值减一。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用方设置为 sizeof(CxwlDepthMotionCapabilities)。 |
| `protocol_version` | `uint32_t` | 0 表示服务未提供 IMU，1 表示支持当前批次格式。 |
| `imu_modes` | `uint32_t` | 支持的深度档位位图。硬件是否就绪需在开流时检查。 |
| `reserved_modes` | `uint32_t` | 保留为零。 |
| `axes` | `uint32_t` |  |
| `tick_bits` | `uint32_t` |  |
| `batch_capacity` | `uint32_t` | 轴数、计数器位数及每批最大样本数。 |
| `reserved` | `uint32_t` | 保留为零。 |
| `accel_range_g` | `float` |  |
| `gyro_range_dps` | `float` | 正向满量程，单位为 g 和度每秒。 |
| `accel_si_per_lsb` | `double` |  |
| `gyro_si_per_lsb` | `double` | 加速度与角速度的原始值换算系数。 |

### CxwlDepthMotionOptions

采集选项。新会话初始为 OFF。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 设置为 sizeof(CxwlDepthMotionOptions)。 |
| `profile` | `uint32_t` | CXWL_MOTION_OFF 或 CXWL_MOTION_IMU。 |
| `queue_batches` | `uint32_t` | 1 到 256 批。0 表示默认 64 批。 |
| `reserved` | `uint32_t` | 必须为零。 |

### CxwlDepthMotionStatus

当前代次的输入、派发和丢样统计。计数单位以字段说明为准。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` |  |
| `profile` | `uint32_t` |  |
| `state` | `uint32_t` |  |
| `imu_epoch` | `uint32_t` | 结构字节数、配置、运行状态、IMU 连续区间编号。 |
| `session_epoch` | `uint64_t` |  |
| `last_sequence` | `uint64_t` | 会话代次和最新接收的样本序号。 |
| `samples_received` | `uint64_t` |  |
| `samples_dispatched` | `uint64_t` | 接收样本数及所有者线程已从队列取出的样本数。 |
| `fifo_restarts` | `uint64_t` |  |
| `pipe_gaps` | `uint64_t` | FIFO 重启次数、板端通道中断次数。 |
| `host_dropped_samples` | `uint64_t` |  |
| `invalid_time_samples` | `uint64_t` | 主机队列溢出的样本数及时间无效样本数。 |
| `source_missing_samples` | `uint64_t` |  |
| `discarded_on_stop` | `uint64_t` | 板端已知缺失样本数及停采时剩余的样本数。 |
| `measured_hz` | `double` | 根据板端连续样本数和 FIFO 读完时间计算的平均采样率。 |
| `queued_batches` | `uint32_t` |  |
| `queue_high_water` | `uint32_t` | 待派发批数与本代次最大排队批数。 |

### CxwlDepthOptions

分步创建采集会话或指定设备管理器路径时使用的选项。

传入此结构体时，两个路径都须为绝对路径，UTF-8 字符串在调用期间保持有效。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `abi_version` | `uint32_t` | 填写 CXWL_DEPTH_ABI_VERSION。 |
| `runtime_directory_utf8` | `const char *` | 包含 SDK 运行依赖的目录。 |
| `device_store_utf8` | `const char *` | 设备档案文件路径，通常为 devices.json。 |

### CxwlDepthPoint

点云中一个三维点的坐标，也用来表示标称单位射线的三个分量。

点云坐标以米为单位。X 沿列号增加，Y 沿行号增加，Z 向前。用作单位射线时，三个分量为无量纲方向。

| 成员 | 类型 | 说明 |
|---|---|---|
| `x_m` | `float` | X 分量，沿图像列号增加方向。 |
| `y_m` | `float` | Y 分量，沿图像行号增加方向。 |
| `z_m` | `float` | Z 分量，沿 ToF 传感器前向。 |

### CxwlDepthSessionStatus

采集会话的状态快照，包含连接进度、两条数据流状态及切档信息。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `state` | `uint32_t` | 当前会话状态，使用 CXWL_DEPTH_STATE_* 常量。 |
| `error_category` | `uint32_t` | 会话错误类别，使用 CXWL_DEPTH_ERROR_* 常量。 |
| `mode` | `uint32_t` | 当前采集档位，取公开的 SDK 采集档位常量。 |
| `connection_stage` | `uint32_t` | 连接准备阶段，使用 CXWL_DEPTH_STAGE_* 常量。 |
| `busy` | `uint32_t` | 为 1 时，会话有正在执行或等待的操作。 |
| `video_available` | `uint32_t` | 为 1 时，当前视频流已有可用帧。 |
| `depth_available` | `uint32_t` | 为 1 时，当前深度流已收到帧。可用测距点数须逐像素判断。 |
| `retaining_display` | `uint32_t` | 为 1 时，断流恢复期间可临时保留上一帧的显示内容。 |
| `switch_active` | `uint32_t` | 为 1 时，采集档位正在切换。 |
| `switch_estimated_ms` | `uint32_t` | 最近一次切换的预计毫秒数，初始为 0。仅当 switch_active 为 1 时用于进度提示。 |
| `board_files_required` | `uint32_t` | 为 1 时，当前设备需要检查或修复板端采集文件。 |
| `session_epoch` | `uint64_t` | 当前会话代次，与帧中的同名字段对应。 |
| `video_fps` | `double` | 主机按约 1 秒统计窗口更新的视频帧率（帧／秒）。清除视频后为 0。 |
| `device_id_utf8[128]` | `char` | 当前设备的 UTF-8 标识。 |
| `board_files_device_id_utf8[128]` | `char` | 需要维护板端文件的设备标识，在 board_files_required 为 1 时读取。 |

### CxwlDepthStreamOptions

一次选择深度来源、档位及可选六轴流。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设置为 sizeof(CxwlDepthStreamOptions)。 |
| `mode` | `uint32_t` | 公开档位 1 至 6。 |
| `tof_index` | `uint32_t` | 从 0 开始的物理来源索引。当前仅 0 可用。 |
| `motion_profile` | `uint32_t` | CXWL_MOTION_OFF、CXWL_MOTION_IMU、CXWL_MOTION_SYNC 或 CXWL_MOTION_SYNC_RGB30。同步时独立 IMU 默认输出 1000 Hz。 |
| `queue_batches` | `uint32_t` | IMU 队列批数，0 使用默认值，最大 256。 |

### CxwlDepthSyncColor

有同组深度的彩色扩展帧。字段仅在本次彩色回调内有效。

| 成员 | 类型 | 说明 |
|---|---|---|
| `color` | `CxwlDepthFrameEx` | 当前彩色帧。 |
| `tof_sequence` | `uint64_t` | 同一采集代次内的配对深度序号。 |
| `tof_ns` | `uint64_t` | 配对 ToF 积分中心的板端单调时间，单位为纳秒。 |

### CxwlDepthSyncFrame

同步三路的深度扩展帧。在 SubscribeEx 深度回调内用 CxwlDepth_SynchronizedFrame 读取。

| 成员 | 类型 | 说明 |
|---|---|---|
| `depth` | `CxwlDepthFrameEx` | 同组深度、SNR 和有效位，时间为积分模型中心。 |
| `rgb` | `CxwlDepthImage` | 板端同组完整彩色图，RGB8。 |
| `imu` | `CxwlDepthImuSample` | 从全量六轴样本中选出的原始样本，独立于输出频率。 |
| `rgb_ns` | `uint64_t` | 同组彩色帧的板端时刻，单位为纳秒。 |
| `publish_ns` | `uint64_t` | ToF 结果发布的板端时刻，单位为纳秒。 |
| `sof_ns` | `uint64_t` | 帧起始的板端时刻，单位为纳秒。 |
| `span_ns` | `uint64_t` | 三路时间戳中最大值与最小值之差，单位为纳秒。 |
| `bound_ns` | `uint64_t` | 计入 IMU 时间区间的跨度上界，单位为纳秒。 |
| `rgb_sequence` | `uint32_t` | 同组彩色帧的序号。 |
| `sensor_frame` | `uint32_t` | 传感器帧号。 |
| `imu_epoch` | `uint32_t` | 匹配样本所在的 IMU 连续区间编号。 |
| `warning` | `uint32_t` | 本组的同步告警位。 |
| `rejected` | `uint32_t` | 本次采集累计未锁定或被拒绝的组数。 |
| `host_dropped` | `uint32_t` | 本次采集主机累计丢弃的完整组数。 |

### CxwlDepthSyncOptions

三路同步使用的选项。首成员的 size 填写整个结构大小。

| 成员 | 类型 | 说明 |
|---|---|---|
| `streams` | `CxwlDepthStreamOptions` | motion_profile 选 CXWL_MOTION_SYNC 或 CXWL_MOTION_SYNC_RGB30。 |
| `imu_max_hz` | `uint32_t` | 独立 IMU 回调的目标平均频率，单位为 Hz。1 至 1000，0 交付完整原始批次，含预热样本。 |

### CxwlDepthVersionInfo

SDK 的语义版本、ABI 版本和编译时间。

| 成员 | 类型 | 说明 |
|---|---|---|
| `size` | `uint32_t` | 调用前设为此结构体的字节大小。 |
| `abi_version` | `uint32_t` | 当前运行库支持的 ABI 版本号。 |
| `major` | `uint32_t` | SDK 主版本号。 |
| `minor` | `uint32_t` | SDK 次版本号。 |
| `patch` | `uint32_t` | SDK 修订版本号。 |
| `version_utf8[32]` | `char` | 运行库的完整版本字符串，格式为 major.minor.patch。 |
| `build_utf8[64]` | `char` | SDK 编译日期和时间字符串。 |

## 枚举值

### API 返回码

返回值类型为 CxwlDepthResult。异步请求受理后，应用通过状态或事件确认执行结果。 各函数列出其正常调用路径的返回码。日志回调应只记录消息。CxwlDepth_AbiVersion 与 CxwlDepth_GetLastError 可直接读取版本或线程错误，其余受保护入口在日志回调中返回 BUSY。内部异常映射为 UNAVAILABLE。 C/C++ 调用方无需创建 Qt 对象；首次创建句柄的线程负责整个会话的事件派发与释放。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_OK` | `0` | 操作成功，或异步请求已受理。 |
| `CXWL_DEPTH_INVALID_ARGUMENT` | `1` | 句柄、参数、选项或配置不符合接口要求。 |
| `CXWL_DEPTH_BUSY` | `2` | 当前会话或管理器暂不能执行该操作，例如仍在退出或正在派发回调。 |
| `CXWL_DEPTH_WRONG_THREAD` | `3` | API 调用线程不符合要求。句柄操作须在创建线程执行。 |
| `CXWL_DEPTH_DEVICE_NOT_FOUND` | `4` | 指定设备、已准备的档案或对应的 USB 检查结果不可用。 |
| `CXWL_DEPTH_BUFFER_TOO_SMALL` | `5` | 输出缓冲区或结构体容量不足。按该 API 规定的容量重试。 |
| `CXWL_DEPTH_UNAVAILABLE` | `6` | 操作在当前条件下不可用，例如运行依赖缺失、离线保护或内部操作失败。 |

### 采集档位

用于连接选项、CxwlDepth_SetMode 和帧中的 mode 字段。SDK 将下列常量映射至对应的板端预设。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_BOARD` | `1` | 普通档。对应板端 mode24，输出 48×32 径向深度。 |
| `CXWL_DEPTH_BOARD_HIGH_ACCURACY` | `2` | 高精度档。对应板端 mode25，输出 48×32 径向深度。 |
| `CXWL_DEPTH_BOARD_8X8` | `3` | 8×8 普通档。对应板端 mode30，传感器 -d 0。 |
| `CXWL_DEPTH_BOARD_8X8_HIGH_ACCURACY` | `4` | 8×8 高精度档。对应板端 mode31，传感器 -d 2。 |
| `CXWL_DEPTH_BOARD_16X16` | `5` | 16×16 普通档。对应板端 mode32，传感器 -d 5。 |
| `CXWL_DEPTH_BOARD_16X16_HIGH_ACCURACY` | `6` | 16×16 高精度档。对应板端 mode33，传感器 -d 6。 |

### 数据流类型

通过 CxwlDepthFrame 的 stream 字段区分回调中的视频帧和深度帧。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_STREAM_VIDEO` | `1` | 摄像头原视频流，图像格式为 RGB8。 |
| `CXWL_DEPTH_STREAM_POINT_CLOUD` | `3` | 与深度同帧的板端有序 XYZ 点云，由 GetFramePointCloud 获取。 |
| `CXWL_DEPTH_STREAM_DEPTH` | `2` | ToF 深度流，输出米制径向距离。 |

### 像素格式

用于 CxwlDepthImage 的 pixel_format 字段。读取图像时按 row_stride_bytes 定位每一行。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_PIXEL_RGB8` | `1` | 每像素 3 字节，依次为 R、G、B 三个 8 位分量。 |
| `CXWL_DEPTH_PIXEL_F32_LE` | `2` | 每像素一个 4 字节小端浮点数。SDK 深度像素为正的有限径向距离（米）或缺测值 0。 |
| `CXWL_DEPTH_PIXEL_XYZ_F32_LE` | `4` | 每个像素 12 字节，小端 float32 X、Y、Z，单位为米。 |
| `CXWL_DEPTH_PIXEL_U8` | `3` | 每像素一个无符号 8 位整数，用于首峰 SNR 图和测距有效图。 |

### 帧的坐标含义

用于 CxwlDepthFrame 的 coordinate 字段。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_COORDINATE_NONE` | `0` | 图像无需深度坐标解释，用于原视频帧。 |
| `CXWL_DEPTH_COORDINATE_SENSOR_XYZ` | `2` | ToF 传感器笛卡尔坐标，X 沿列、Y 沿行、Z 向前。 |
| `CXWL_DEPTH_COORDINATE_SENSOR_RADIAL` | `1` | 深度像素是沿 ToF 射线测得的径向距离，单位为米。 |

### 帧时间戳的时钟来源

用于 CxwlDepthFrame 的 clock_domain 字段。比较时间戳前须确认使用相同的时钟域。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_CLOCK_HOST_MONOTONIC` | `1` | 主机单调时钟，用于普通采集视频帧的解码时间。 |
| `CXWL_DEPTH_CLOCK_BOARD_MONOTONIC` | `2` | 板端单调时钟，用于深度帧和三路同步的测量时间。 |

### 会话与设备管理事件

通过 CxwlDepthEventCallback 的 event 参数传入。收到事件后可查询对应句柄的最新状态。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_EVENT_STATE_CHANGED` | `1` | 会话状态或采集配置发生变化。通过 CxwlDepth_GetSessionStatus 查询。 |
| `CXWL_DEPTH_EVENT_VIDEO_CLEARED` | `2` | 视频流的可用状态已清除。此前缓存的帧已过期。 |
| `CXWL_DEPTH_EVENT_DEPTH_CLEARED` | `3` | 深度流的可用状态已清除。此前缓存的深度帧和质量图已过期。 |
| `CXWL_DEPTH_EVENT_BOARD_FILES_REQUIRED` | `4` | 当前设备需要检查或修复板端采集文件。通过会话状态查询设备标识。 |
| `CXWL_DEPTH_EVENT_RESERVED_5` | `5` | ABI 保留值，勿使用。 |
| `CXWL_DEPTH_EVENT_USB_CHANGED` | `6` | USB 检查或登记状态发生变化。管理器用 CxwlDepth_GetDeviceManagerStateAlloc 查询，Open 会话用 CxwlDepth_GetUsbStatusAlloc 查询。 |
| `CXWL_DEPTH_EVENT_DEVICES_CHANGED` | `7` | 管理器的登记设备或当前选择发生变化。可重新调用 CxwlDepth_ListSavedDevicesAlloc。 |
| `CXWL_DEPTH_EVENT_MAINTENANCE_CHANGED` | `8` | 管理器的板端文件维护状态发生变化。可查询维护进度或结果。 |
| `CXWL_DEPTH_EVENT_RECOVERY_CHANGED` | `9` | 设备恢复状态变化。通过 GetDeviceManagerState 的 recovery 对象查询结果。 |

### 连接目标

用于 CxwlDepthConnectOptions 的 target 字段和 CxwlDepth_SetConnectionTarget。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_TARGET_AUTO` | `0` | 自动选择目标。优先尝试 USB，适用时使用当前登记设备。 |
| `CXWL_DEPTH_TARGET_SAVED` | `1` | 连接已登记的设备。可在连接选项中指定设备标识。 |
| `CXWL_DEPTH_TARGET_USB` | `2` | 通过 USB 接入设备。可绑定当前管理器签发的有效 USB 检查 ID。 |

### 板端文件维护操作

作为 CxwlDepth_MaintainBoardFiles 的 operation 参数。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_BOARD_REPAIR` | `0` | 检查并按需修复受管的板端采集文件。 |
| `CXWL_DEPTH_BOARD_MAINTENANCE` | `1` | 检查和修复文件，并在验证本机归档后清理板端可清理的回滚副本。 |

### 自动连接阶段

用于 CxwlDepthSessionStatus 的 connection_stage 字段。会话是否已开始采集可通过 state 判断。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_STAGE_IDLE` | `0` | 当前无需推进自动连接准备流程。 |
| `CXWL_DEPTH_STAGE_CHECKING` | `1` | 正在检查设备接入、USB 或运行条件。 |
| `CXWL_DEPTH_STAGE_RESERVED_2` | `2` | ABI 保留值，勿使用。 |
| `CXWL_DEPTH_STAGE_STARTING` | `3` | 正在启动板端采集。 |
| `CXWL_DEPTH_STAGE_WAITING_FOR_DEPTH` | `4` | 采集已启动，正在等待有效深度帧。 |

### 采集会话状态

用于 CxwlDepthSessionStatus 的 state 字段。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_STATE_STOPPED` | `0` | 会话已停止。若设备准备就绪，可再次调用 CxwlDepth_Start。 |
| `CXWL_DEPTH_STATE_CONNECTING` | `1` | 正在准备设备、启动采集或等待两条数据流就绪。 |
| `CXWL_DEPTH_STATE_STREAMING` | `2` | 视频和深度均已出帧。深度帧可能全部缺测。 |
| `CXWL_DEPTH_STATE_RECOVERING` | `3` | 采集链路中断，SDK 正在等待或执行恢复。 |
| `CXWL_DEPTH_STATE_STOPPING` | `4` | 停止或释放请求正在处理。 |
| `CXWL_DEPTH_STATE_ERROR` | `5` | 会话报告连接或采集失败。可读取 error_category 和详细诊断。 |

### 会话错误类别

用于 CxwlDepthSessionStatus 的 error_category 字段。完整诊断可通过 CxwlDepth_GetStateAlloc 查询。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_ERROR_NONE` | `0` | 当前无会话错误。 |
| `CXWL_DEPTH_ERROR_USB` | `1` | USB 发现、验证或准备失败。 |
| `CXWL_DEPTH_ERROR_BOARD_FILES` | `2` | 板端采集文件需要检查或修复。 |
| `CXWL_DEPTH_ERROR_CAPTURE` | `3` | 启动或恢复采集失败。 |

### 自动连接时的设备准备策略

用于 CxwlDepthConnectOptions 的 policy 字段。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_CONNECT_PREPARE` | `0` | 允许按需发现、验证和登记 USB 设备，并核验预装的采集服务。 |
| `CXWL_DEPTH_CONNECT_SAVED_ONLY` | `1` | 仅使用已登记的设备。SDK 将连接目标设为 CXWL_DEPTH_TARGET_SAVED。 |

### 日志级别和日志阈值

用于 CxwlDepth_SetLogCallback 的阈值和 CxwlDepthLogCallback 的消息级别。阈值接收数值小于或等于它的级别，同步调用失败按错误级记录，正常等待停采回执按信息级记录。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_LOG_ERROR` | `1` | 错误级，用于报告同步 API 失败。 |
| `CXWL_DEPTH_LOG_WARNING` | `2` | 警告级阈值，允许错误和警告级别。 |
| `CXWL_DEPTH_LOG_INFO` | `3` | 信息级阈值，允许错误、警告和信息级别。 |

### 复制深度图时选择的物理量。单位均为米，不改变原帧或相机档位。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_RADIAL` | `0` | 沿像素射线的原生距离 R。 |
| `CXWL_DEPTH_Z` | `1` | 同帧 XYZ 中沿 ToF 光轴向前的 Z 分量。 |

### 板端双绿校正操作。只允许从相机实采计算或恢复本机出厂值。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_RGB_MEASURE` | `1` | 对准均匀白场，执行采集、试载、校验和提交。 |
| `CXWL_DEPTH_RGB_RESTORE_FACTORY` | `2` | 恢复该机签发的出厂 IQ，保留身份。 |

### 要求从配套的 USB 维修服务核实镜像构建号。只读，无需密码。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_DEPTH_FIRMWARE_REQUIRE_BUILD` | `1` |  |

### 采集配置。默认关闭 IMU，独立 IMU 流不提供逐帧同步。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_MOTION_OFF` | `0` | 默认只采集 RGB 和 ToF。 |
| `CXWL_MOTION_IMU` | `1` | 原始批次接口，保留预热样本和全部六轴数据。 |
| `CXWL_MOTION_SYNC` | `2` | 三路同步。彩色和深度各 15 Hz。 |
| `CXWL_MOTION_SYNC_RGB30` | `3` | 三路同步。彩色 30 Hz，深度 15 Hz。 |

### 样本时间标志，可按位组合。只在 TIME_VALID 置位时使用板端单调时间。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_IMU_TIME_VALID` | `1u` | 样本的板端时间估计可用。 |
| `CXWL_IMU_INTERVAL_VALID` | `2u` | 时间估计的上下界可用。 |
| `CXWL_IMU_TICK_REJECTED` | `4u` | 芯片计数器未通过相邻样本检查。 |
| `CXWL_IMU_TIME_WARMUP` | `8u` | 时间拟合仍在收集锚点。 |
| `CXWL_IMU_NO_FIT` | `16u` | 缺少有效时间拟合。 |
| `CXWL_IMU_CLOCK_RESET` | `32u` | 连续性中断后重新建立时钟模型。 |

### 批次中断标志，可按位组合。遇到未知损失时应重置积分。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_IMU_FIFO_RESTART` | `1u` | 板端传感器 FIFO 已重启。 |
| `CXWL_IMU_PIPE_GAP` | `2u` | 板端输出中断。 |
| `CXWL_IMU_HOST_GAP` | `4u` | 主机队列已淘汰旧批次。 |
| `CXWL_IMU_UNKNOWN_LOSS` | `8u` | 缺失的总样本数无法确定。 |
| `CXWL_IMU_SOURCE_GAP` | `16u` | 源序号存在缺口。 |

### IMU 运行状态。时间拟合预热期间可先使用原始值。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_MOTION_IDLE` | `0` | 未采集或已停采。 |
| `CXWL_MOTION_STARTING` | `1` | 正在启动，等待首批数据。 |
| `CXWL_MOTION_RAW_READY` | `2` | 已有原始样本，时间有效性须逐项判断。 |
| `CXWL_MOTION_FAULT` | `5` | 本次 IMU 通道或采集发生故障。 |

### 平台标识。RV1126、RV1103B 仅预留编号，当前实现只接受 RV1103。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_PLATFORM_UNSPECIFIED` | `0` | 旧服务未声明主控。 |
| `CXWL_PLATFORM_RV1103` | `1` | RV1103 单 ToF。 |
| `CXWL_PLATFORM_RV1126` | `2` | 预留。 |
| `CXWL_PLATFORM_RV1103B` | `3` | 预留。 |

### ToF 相对于 RGB 的装配角度，单位为度。与用户的画面旋转设置独立。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_TOF_MOUNT_UNKNOWN` | `-1` | 未配置。传入 SetTofMount 时清除本机选择。 |
| `CXWL_TOF_MOUNT_0` | `0` | 同向。 |
| `CXWL_TOF_MOUNT_90` | `90` | 顺时针 90 度。 |

### 当前角度的来源。

| 常量 | 取值 | 说明 |
|---|---|---|
| `CXWL_MOUNT_SOURCE_UNKNOWN` | `0` | 方向未知，原生数据仍可用。 |
| `CXWL_MOUNT_SOURCE_LOCAL` | `1` | 当前设备在本机的显式设置。 |
| `CXWL_MOUNT_SOURCE_DEVICE` | `2` | 设备服务的明确声明。 |

## 宏定义

| 宏 | 定义 | 用途 |
|---|---|---|
| `CXWL_DEPTH_API` | `__declspec(dllimport)` | 公开共享库符号。Windows 使用 DLL 导入／导出，Linux 使用 ELF 默认可见性。 |
| `CXWL_DEPTH_DEPRECATED` | `` | 标记保留的旧接口。包含本头文件前定义 CXWL_DEPTH_NO_DEPRECATED 可关闭弃用警告。 |
| `CXWL_DEPTH_CALL` | `__cdecl` | 指定 SDK 函数和回调的调用约定。定义回调函数时，将此宏放在函数名之前，例如 void CXWL_DEPTH_CALL on_event(...)。 |
| `CXWL_DEPTH_WIDTH` | `48u` | 48×32 基线档的列数。实际深度和点云宽度取当前帧的 image.width。 |
| `CXWL_DEPTH_HEIGHT` | `32u` | 48×32 基线档的行数。实际深度和点云高度取当前帧的 image.height。 |
| `CXWL_DEPTH_VERSION` | `"3.4.0"` | SDK 语义版本字符串。 |
| `CXWL_DEPTH_VERSION_MAJOR` | `3` | SDK 主版本号。 |
| `CXWL_DEPTH_VERSION_MINOR` | `4` | SDK 次版本号。 |
| `CXWL_DEPTH_VERSION_PATCH` | `0` | SDK 修订版本号。 |
| `CXWL_DEPTH_ABI_VERSION` | `3u` | 当前 C 接口的 ABI 版本。首次创建句柄前与 CxwlDepth_AbiVersion() 比较。 |
| `CXWL_DEPTH_FILE_VERSION` | `3,4,0,0` |  |
| `CXWL_DEPTH_FILE_VERSION_STRING` | `"3.4.0.0"` |  |
| `CXWL_DEPTH_PRODUCT_NAME` | `"RGBD 深度相机"` |  |
| `CXWL_DEPTH_RELEASE_DATE` | `"2026-12-27"` |  |
| `CXWL_DEPTH_COPYRIGHT` | `"Copyright (C) 2026 RGBD Depth Camera SDK authors"` |  |

## 回调类型

### CxwlDepthFrameCallback

接收一帧视频或深度图像。

```c
typedef void (CXWL_DEPTH_CALL *CxwlDepthFrameCallback)(void *user, const CxwlDepthFrame *frame);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `user` | in | 注册回调时传入的上下文，由 SDK 原样传回。 |
| `frame` | in | 本次回调的只读帧。通过 stream 区分视频和深度。 |

在会话所有者线程调用。帧、像素和字符串只在本次回调期间有效，需要延后使用时先复制。可调用 CxwlDepth_GetSessionStatus 或 CxwlDepth_GetStateAlloc 查询。控制、重新订阅和释放会话必须在回调返回后执行。

### CxwlDepthEventCallback

接收会话或设备管理器的状态变化通知。

```c
typedef void (CXWL_DEPTH_CALL *CxwlDepthEventCallback)(void *user, uint32_t event);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `user` | in | 注册回调时传入的上下文，可用来识别事件来源。 |
| `event` | in | 事件类型，使用 CXWL_DEPTH_EVENT_* 常量。 |

在会话或管理器的所有者线程调用。可在回调中查询状态，控制操作必须在回调返回后执行。

### CxwlDepthLogCallback

接收 SDK 的同步调用及停采进度日志。

```c
typedef void (CXWL_DEPTH_CALL *CxwlDepthLogCallback)(void *user, uint32_t severity, const char *message_utf8);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `user` | in | 调用 CxwlDepth_SetLogCallback 时传入的上下文。 |
| `severity` | in | 本条日志的级别，使用 CXWL_DEPTH_LOG_* 常量。正常关闭中等待回执为信息级，错误线程或回调内禁止的操作仍为错误级。 |
| `message_utf8` | in | 以 NUL 结尾的 UTF-8 日志，包含 API 名和结果说明。地址仅在回调期间有效。 |

在报告错误的线程同步调用。回调中禁止调用 SDK。注册和注销必须与其他线程的 SDK 调用串行。

### CxwlDepthFrameExCallback

接收扩展帧及可用的同帧测量质量图。

```c
typedef void (CXWL_DEPTH_CALL *CxwlDepthFrameExCallback)(void *user, const CxwlDepthFrameEx *frame);
```

| 参数 | 方向 | 说明 |
|---|---|---|
| `user` | in | 注册回调时传入的上下文，由 SDK 原样传回。 |
| `frame` | in | 只读扩展帧，含基础帧和可用的首峰 SNR、测距有效图。使用前检查质量图的 data 指针。 |

在会话所有者线程调用。基础帧和质量图的缓冲区只在本次回调期间有效。可调用 CxwlDepth_GetSessionStatus 或 CxwlDepth_GetStateAlloc 查询。控制、重新订阅和释放会话必须在回调返回后执行。

### CxwlDepthImuCallback

所有者线程中的独立 IMU 批次回调。异步使用前必须复制。

```c
typedef void (CXWL_DEPTH_CALL *CxwlDepthImuCallback)(void *user, const CxwlDepthImuBatch *batch);
```


## 最小采集示例

包含目录为 `SDK/include` 和 `Example/common`，链接 CMake 目标 `CXWL::DepthSdk`。`sample_poll()` 每轮在所有者线程调用 `CxwlDepth_WaitForEvent`。

```c
/* QuickStart: connect and print both stream sizes; optionally reconnect once.
 * Requires a camera or a ready saved device. Expected exit code: 0.
 * 用法 / Usage: CxwlDepthQuickStart [board|high] [--reconnect] [--sn SN]
 * All SDK calls stay on this thread; no Qt development environment is needed. */
#include "DepthSdk.h"
#include "SampleSupport.h"
typedef struct Capture { uint64_t epoch; int video_received, depth_received; } Capture;
static void CXWL_DEPTH_CALL on_frame(void *user, const CxwlDepthFrame *frame)
{
    Capture *capture = (Capture *)user;
    const CxwlDepthImage *image = &frame->image;
    if (capture->epoch != frame->session_epoch) {
        capture->epoch = frame->session_epoch;
        capture->video_received = capture->depth_received = 0;
    }
    if (frame->stream == CXWL_DEPTH_STREAM_VIDEO && !capture->video_received) {
        printf("视频 / Video: %u x %u RGB8\n", image->width, image->height); capture->video_received = 1;
    } else if (frame->stream == CXWL_DEPTH_STREAM_DEPTH && !capture->depth_received) {
        printf("深度 / Depth: %u x %u radial metres, epoch=%llu\n", image->width, image->height,
            (unsigned long long)frame->session_epoch); capture->depth_received = 1;
    }
}
static int wait_frames(CxwlDepthSession *session, Capture *capture)
{
    const uint64_t deadline = sample_deadline(SAMPLE_CAPTURE_TIMEOUT_MS);
    uint32_t previous_stage = UINT32_MAX;
    while (sample_now_ms() < deadline) {
        CxwlDepthSessionStatus status = {0};
        if (!sample_poll_status(session, &status)) return 0;
        if (status.state == CXWL_DEPTH_STATE_STREAMING && status.session_epoch == capture->epoch
            && capture->video_received && capture->depth_received) return 1;
        sample_capture_progress(&status, &previous_stage);
    }
    fputs("等待两条流超时 / Timed out waiting for both streams.\n", stderr); return 0;
}
int main(int argc, char **argv)
{
    sample_console();
    uint32_t mode = CXWL_DEPTH_BOARD;
    int have_mode = 0, reconnect = 0;
    const char *sn = NULL;
    for (int i = 1; i < argc; ++i) {
        if (!sn && !strcmp(argv[i], "--sn") && i + 1 < argc && *argv[i + 1]) {
            sn = argv[++i];
        } else if (!reconnect && !strcmp(argv[i], "--reconnect")) {
            reconnect = 1;
        } else if (!have_mode && (!strcmp(argv[i], "board") || !strcmp(argv[i], "high"))) {
            have_mode = 1;
            mode = !strcmp(argv[i], "high") ? CXWL_DEPTH_BOARD_HIGH_ACCURACY : CXWL_DEPTH_BOARD;
        } else {
            fputs("用法 / Usage: CxwlDepthQuickStart [board|high] [--reconnect] [--sn SN]\n", stderr);
            return 2;
        }
    }
    if (!sample_logging()) return 1;
    Capture capture = {0};
    CxwlDepthDeviceManager *manager = NULL;
    CxwlDepthSession *session = NULL;
    CxwlDepthResult r = sample_connect(&manager, sn, mode, on_frame, NULL, &capture, &session);
    if (r) { sample_failure(NULL, "Connect", r); sample_close_manager(&manager); return 1; }
    int success = wait_frames(session, &capture);
    if (success && reconnect) {
        capture.video_received = capture.depth_received = 0;
        r = CxwlDepth_Reconnect(session);
        if (r) { sample_failure(session, "Reconnect", r); success = 0; }
        else success = wait_frames(session, &capture);
    }
    if (!sample_disconnect(&session) || !sample_close_manager(&manager)) success = 0;
    return success ? 0 : 1;
}
```

## 复制深度与测量质量

包含目录为 `SDK/include` 和 `Example/common`，链接 CMake 目标 `CXWL::DepthSdk`。`sample_poll()` 每轮在所有者线程调用 `CxwlDepth_WaitForEvent`。

```c
/* Copy depth, SNR and valid data from the SAME callback.
 * Requires a camera; reports coverage and the first usable distance in a copied frame.
 * Check capabilities and all dimensions/strides before copying. */
#include "SampleSupport.h"
#include <math.h>
typedef struct Sample {
    float *metres;
    unsigned char *snr, *valid;
    uint32_t width, height, depth_type;
    uint64_t sequence;
    int received, malformed;
} Sample;
static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthFrameEx *packet)
{
    Sample *sample = (Sample *)user;
    const CxwlDepthImage *depth = &packet->frame.image;
    if (sample->received || packet->frame.stream != CXWL_DEPTH_STREAM_DEPTH
        || !packet->snr.data || !packet->valid_mask.data) return;
    if (!sample_image(depth, CXWL_DEPTH_PIXEL_F32_LE, 4)
        || !sample_image(&packet->snr, CXWL_DEPTH_PIXEL_U8, 1)
        || !sample_image(&packet->valid_mask, CXWL_DEPTH_PIXEL_U8, 1)
        || !sample_same_grid(depth, &packet->snr) || !sample_same_grid(depth, &packet->valid_mask)
        || depth->width != sample->width || depth->height != sample->height) {
        sample->malformed = 1; return;
    }
    if (CxwlDepth_CopyDepthImage(&packet->frame, sample->depth_type, sample->metres,
                                 (uint64_t)depth->width * depth->height * 4, depth->width * 4) != CXWL_DEPTH_OK) {
        sample->malformed = 1; return;
    }
    for (uint32_t row = 0; row < depth->height; ++row) {
        memcpy(sample->snr + row * depth->width, (const char *)packet->snr.data + row * packet->snr.row_stride_bytes, depth->width);
        memcpy(sample->valid + row * depth->width, (const char *)packet->valid_mask.data + row * packet->valid_mask.row_stride_bytes, depth->width);
    }
    sample->sequence = packet->frame.sequence; sample->received = 1;
}
int main(int argc, char **argv)
{
    const char *sn = NULL;
    uint32_t type = CXWL_DEPTH_RADIAL;
    for (int i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--sn") && i+1 < argc && *argv[i+1] && !sn) sn = argv[++i];
        else if (!strcmp(argv[i], "--depth-type") && i+1 < argc) {
            const char *name = argv[++i];
            if (!strcmp(name, "z")) type = CXWL_DEPTH_Z;
            else if (!strcmp(name, "radial")) type = CXWL_DEPTH_RADIAL;
            else { fputs("Expected radial or z\n", stderr); return 2; }
        } else { fputs("CxwlDepthQuality [--sn SN] [--depth-type radial|z]\n", stderr); return 2; }
    }
    sample_console();
    CxwlDepthDeviceManager *manager = NULL;
    CxwlDepthSession *session = NULL;
    CxwlDepthCapabilities caps = {0}; caps.size = sizeof(caps);
    Sample sample = {0};
    sample.depth_type = type;
    int success = 0;
    if (!sample_logging()) return 1;
    CxwlDepthResult r = CxwlDepth_GetCapabilities(&caps);
    if (r) { sample_failure(NULL, "GetCapabilities", r); return 1; }
    if (!caps.has_snr || !caps.has_valid_mask) { fputs("质量图不可用 / Quality images unavailable.\n", stderr); return 1; }
    const size_t count = (size_t)caps.depth_width * caps.depth_height;
    sample.width = caps.depth_width; sample.height = caps.depth_height;
    sample.metres = (float *)calloc(count, sizeof(float));
    sample.snr = (unsigned char *)malloc(count); sample.valid = (unsigned char *)malloc(count);
    if (!sample.metres || !sample.snr || !sample.valid) goto cleanup;
    r = sample_connect(&manager, sn, CXWL_DEPTH_BOARD, NULL, NULL, NULL, &session);
    if (r) { sample_failure(NULL, "Connect", r); goto cleanup; }
    r = CxwlDepth_SubscribeEx(session, receive, NULL, &sample);
    if (r) { sample_failure(session, "SubscribeEx", r); goto cleanup; }
    const uint64_t deadline = sample_deadline(SAMPLE_CAPTURE_TIMEOUT_MS);
    while (!sample.received && !sample.malformed && sample_now_ms() < deadline)
        if (!sample_poll(session)) break;
    success = sample.received && !sample.malformed;
    if (success) {
        size_t usable = 0, first = 0;
        for (size_t i = 0; i < count; ++i) {
            /* The sensor flag can be set even when the distance is missing (zero). */
            if (sample.valid[i] == 1 && isfinite(sample.metres[i]) && sample.metres[i] > 0) {
                if (!usable) first = i;
                ++usable;
            }
        }
        printf("帧 / Frame %llu: %zu/%zu 可用点 / usable points\n",
            (unsigned long long)sample.sequence, usable, count);
        printf("Depth type: %s\n", type == CXWL_DEPTH_Z ? "z" : "radial");
        if (usable)
            printf("(%zu, %zu) %.4f m, SNR %u, valid %u\n", first % sample.width, first / sample.width,
                sample.metres[first], (unsigned)sample.snr[first], (unsigned)sample.valid[first]);
        else sample_depth_help();
    } else fputs("质量帧超时或布局不匹配 / No quality frame before timeout, or image layout mismatch.\n", stderr);
cleanup:
    if (!sample_disconnect(&session) || !sample_close_manager(&manager)) success = 0;
    free(sample.metres); free(sample.snr); free(sample.valid);
    return success ? 0 : 1;
}
```

## 术语与模式映射

应用传入公开 SDK 常量，由 SDK 选择匹配的板端预设和驱动参数。完整映射见本手册的「原生深度档位与测距范围」。

| 中文／English | 对应值或含义 |
|---|---|
| 普通模式 / Standard depth mode | 选用对应分辨率的默认测距预设。 |
| 高精度模式 / High accuracy depth mode | 选用对应分辨率的近距高精度预设。 |
| 启动器 / Launcher | Windows 包在 `Example/bin` 提供示例启动器。 |
| 运行依赖 / Runtime dependencies | 随包运行库包括 SDK、Qt 网络组件和对应部署档位的图像及视频库。 |
| 径向距离 / Radial distance | 从 ToF 传感器沿该像素射线到目标的距离，单位米；不等同于光轴 Z。 |
| F6 标定 / Calibration preset F6 | 六档共用的配套相机几何与视场校正方案代号。 |
| `dtof_fov_correction` | 诊断元数据中的 ToF 视场校正选择值；本产品为 6，对应 F6。应用无需自行传板端参数。 |
| SNR / Signal-to-noise ratio | 传感器报告的首峰信噪比。 |
| 可用测距点 | 径向距离为有限正数。同帧有效位图可用时，还须满足 `valid_mask` 为 1。 |
| 采集代次 / Capture generation | 区分重新启动／恢复前后的采集；配合 `session_epoch` 拒绝旧帧。 |
| 原视频 / Camera video | 板端发送 H.265，SDK 主机解码为 RGB8；与深度为独立数据流。 |

| RNDIS / Remote Network Driver Interface Specification | Windows 主机通过 USB 网卡与相机通信的接口。 |
| CX2 | 相机 USB 网卡上的控制与媒体传输协议，端点为 `172.32.0.93:8943/TCP`。 |
| dToF / direct time of flight | 直接飞行时间测距。TMF8829 是相机的 dToF 传感器。 |
| RV1103、SC3336 | RV1103 为板端处理器，SC3336 为可见光图像传感器。 |
| LSG2 | SDK 与板端交换原生测量数据的协议标识。 |
| PDB / Program Database | 用于还原匹配 Windows 二进制调用栈的调试符号文件。 |
| ABI / Application binary interface | 二进制调用与结构布局契约。本版为 ABI v3。 |
| 分段时延 / Bounded segment latency | 板端完整帧发布至 SDK 回调的时间区间估计，不包含完整光学成像链路。 |

## 设备能力与 ToF 安装角度

同一套 SDK 可连接不同装配的相机。先按设备身份选机，再按设备支持的流组合启动。安装方向、是否启用 IMU 和显示角度分别设置。

### 选择配置

| 相机 | 安装角度 | 开流选择 |
|---|---|---|
| RV1103，RGB 与单 ToF，同向安装 | 0° | `tof_index = 0`，`CXWL_MOTION_OFF` |
| RV1103，RGB 与单 ToF，旋转安装 | 90° | `tof_index = 0`，`CXWL_MOTION_OFF` |
| RV1103，RGB、单 ToF 与 IMU | 依该台实际装配确定 | 默认双流。需要六轴数据时，检查所选档位的 `imu_modes`，再请求 `CXWL_MOTION_IMU` |
| 方向尚未确认 | 未知（-1） | 可采集原生深度、质量图和 XYZ。暂不使用带方向假设的投影 |

角度描述 **ToF 相对 RGB 的物理安装方向**。按原生 ToF 网格到右手 RGB 光学平面的方向约定，0° 时 ToF 的 +X 轴大致指向 RGB 的 +X，90° 时指向 RGB 的 +Y（图像平面向下，顺时针）。输出 RGB 的镜像、整机安装旋转和 Viewer 的用户显示设置均单独处理。若装配实际是反方向的 90°，请保持未知并核对外参。

### 首次设置及读回

Windows Viewer 用户先停采，在「设备管理」中选中已登记的相机，单击「ToF 安装角度」。设置前核对实际装配，选择 0° 或 90°，也可清除。显示面板的「输入角度」只改变预览。更换设备后按各自的设置显示。

命令行在示例的 `bin` 目录运行。Windows 可加 `.exe`，Linux 在程序名前加 `./`。将 `ID` 替换为 `list` 返回的已登记设备 ID。对支持整机号选机的构建和设备，改用 `profile-sn` 及机身整机号 `SN`。下例各行是独立操作。

```text
CxwlDepthDeviceManagement list
CxwlDepthDeviceManagement profile ID
CxwlDepthDeviceManagement profile ID 0
CxwlDepthDeviceManagement profile ID 90
CxwlDepthDeviceManagement profile ID clear
CxwlDepthDeviceManagement attached
CxwlDepthDeviceManagement profile-sn SN
CxwlDepthDeviceManagement profile-sn SN 90
```

不带角度只查询。设置后命令会读回结果，`tof_mount_degrees` 为 -1、0 或 90，`mount_source` 的 0、1、2 分别代表未知、本机设置、设备声明。设备明确上报方向时，以设备为准，拒绝本机覆盖。`clear` 只清除本机设置。型号、料号、整机号前缀及 IMU 能力都不能证明安装方向。

本机设置保存在设备登记文件旁的同名 `.mounts` 目录，使用 USB 序列号和核验过的设备身份共同绑定。设置不会写入相机或更改登记文件。换主机、使用另一套档案路径、重新签发身份或更换服务实例后，先重新查询。文件缺失、损坏或身份不一致时按未知处理。

### 开发接入

1. 创建 `CxwlDepth_OpenDeviceManager` 管理器。已登记设备取 `CxwlDepth_ListSavedDevicesAlloc` 返回的 ID，扫描标识传 `NULL`。整机号设备从 `CxwlDepth_ListAttachedDevicesAlloc` 取得最新扫描标识，与整机号一起使用。复制需要的字符串并用 `CxwlDepth_FreeJson` 释放返回数据。
2. 调用 `CxwlDepth_OpenSelectedDevice` 创建停采会话。此操作不会改写默认登记选择。扫描标识只用于当前选择，身份或能力变化时请重新扫描。
3. 调用 `CxwlDepth_GetDeviceCapabilities` 查询当前设备。`CxwlDepth_GetCapabilities` 始终描述 SDK 整体能力。旧服务未上报平台时 `platform` 为 `CXWL_PLATFORM_UNSPECIFIED`，仍按已验证的单源协议工作。
4. 需要设置角度时，在停采且空闲时调用 `CxwlDepth_SetTofMount`，再查询确认。后续运行无需重复设置。程序不要在启动时自动填入默认角度。
5. 用 `CxwlDepth_ConfigureStreams` 一次选好档位、ToF 索引和 IMU 开关，安装回调，调用 `CxwlDepth_Start`。若请求失败，检查错误码和设备能力，原选择不变。不要将失败当作已自动降级。
6. 在所有者线程派发事件，等待视频和深度就绪。停采时继续派发直到确认释放，关闭会话后再关闭管理器。详细调用见 C 和 C++ 的 `Imu` 示例。

`depth_modes` 和 `imu_modes` 使用同一套位定义。档位 1 至 6 分别对应从最低位开始的六位。仅当 `mode` 在 1 至 6 之间时计算 `1u << (mode - 1)`。例如 63 表示六档均可用，2 表示仅档位 2 可用。IMU 采集还需要启动回执和有效样本，设备能力声明不能代替运行状态。

以下 C 片段接收一个已选定且停采的会话。双流调用传 `with_imu = 0`。三流调用传非零值。

```c
static CxwlDepthResult select_streams(CxwlDepthSession *camera, uint32_t mode, int with_imu)
{
    CxwlDepthDeviceCapabilities caps = {0};
    caps.size = sizeof(caps);
    CxwlDepthResult result = CxwlDepth_GetDeviceCapabilities(camera, &caps);
    if (result != CXWL_DEPTH_OK) return result;
    if (mode < 1 || mode > 6) return CXWL_DEPTH_INVALID_ARGUMENT;
    const uint32_t bit = 1u << (mode - 1);
    if (!(caps.depth_modes & bit) || (with_imu && !(caps.imu_modes & bit)))
        return CXWL_DEPTH_UNAVAILABLE;
    CxwlDepthStreamOptions request = {sizeof(request), mode, 0,
        with_imu ? CXWL_MOTION_IMU : CXWL_MOTION_OFF, 0};
    return CxwlDepth_ConfigureStreams(camera, &request);
}
```

C++17 对应 `cxwl::Session(manager.get(), identifier, scan_id)`、`device_capabilities()`、`set_tof_mount(degrees)` 和 `configure_streams(mode, motion)`。仅使用原有双流的应用可继续通过 `CxwlDepth_Connect` 启动。使用新入口的程序需要同时更新头文件和运行库。

### 数据和配准

深度帧元数据中的 `tof_index`、`tof_mount_degrees` 和 `tof_mount_source` 记录本次采集的来源和方向。SDK 保留原生行列、径向距离、SNR、有效位和板端同帧 XYZ。拼接或投影必须使用对应装配、镜头和工作分辨率的实测标定。不要将显示旋转重复施加到 XYZ，也不要把 ToF 角度用于旋转 IMU 轴。

当前只提供 ToF 索引 0。RV1126、RV1103B 及第二路 ToF 为扩展预留，当前版本没有这些平台的采集支持。请求未实现的来源会返回 `CXWL_DEPTH_UNAVAILABLE`。

## 图像、测量质量与坐标

| 数据 | 约定 |
|---|---|
| 深度 | 8×8、16×16 或 48×32，F32_LE，径向距离，单位米，缺测为 0 |
| 点云 | GetFramePointCloud 返回与深度同尺寸、同序号、同时间戳的板端 XYZ。每像素 12 字节，小端 float32，缺测为 (0,0,0) |
| 视频 | 2304×1296，RGB8；按 row_stride_bytes 读取 |
| SNR | SubscribeEx 的 U8 图，传感器首峰 SNR，不是概率 |
| 有效位图 | SubscribeEx 的 U8 原始有效位，与深度同序号和采集代次。0 表示无效，1 仍须检查距离 |
| 时间 | 普通采集的视频为主机单调时钟，深度为板端单调时钟，不可直接相减。三路同步时视频和深度均为板端单调时钟 |

帧回调借出的 `image.data`、`device_id_utf8`、`capture_generation_utf8`、`metadata_json_utf8` 及扩展质量图在回调返回时失效。延后使用时按行复制像素，并复制所需字符串。`*Alloc` 查询另行分配的快照可在句柄关闭后读取，最后调用 `CxwlDepth_FreeJson`。`CxwlDepthQuality` 示例演示把距离、SNR 和有效位复制到调用方缓冲区。

SDK 通过帧回调分别提供深度和视频数据，帧类型由 stream 字段标识。以帧中的 `image.width`、`image.height` 和 `image.row_stride_bytes` 读取像素。GetCapabilities 返回本 SDK 支持的六档模式。GetCapabilities 的 synchronized_rgb_depth 为 0。停止、换设备、换档和恢复会使此前的帧失效。收到清除事件或 `session_epoch` 变化时丢弃旧缓存。`capture_generation_utf8` 是不透明 UTF-8 标识，复制后按字节判等。同一代次内按 `stream` 分开比较 `sequence`，视频和深度各自编号。

### 径向距离 R 与光轴深度 Z

同一个测距点可以读出两个值。R 是从 ToF 光心到该点的直线距离，Z 是该点在 ToF 光轴方向的分量，单位均为米。靠近光轴时两者接近，越靠画面边缘，同一测距点的 R 与 Z 相差越大。例如板端 XYZ 为 (0.30, 0, 0.40) 米时，R 为 0.50 米，Z 为 0.40 米。

| 需要的数据 | 选择 | 取值 |
|---|---|---|
| 沿当前像素射线测距 | `CXWL_DEPTH_RADIAL` | 原深度图的 R，等于同帧点的三维长度 |
| 计算相对 ToF 光心的前向深度 | `CXWL_DEPTH_Z` | 同帧板端 XYZ 的第三分量 |

SDK 3.3.0 在头文件中提供 `CxwlDepth_CopyDepthImage`。在深度回调内传入原始帧指针，两种取值可以分别复制到不同缓冲区。扩展回调传入 `&packet->frame`。下例使用当前最大网格的容量，实际行数和列数仍取自帧头。

```c
static void CXWL_DEPTH_CALL receive(void *user, const CxwlDepthFrame *frame)
{
    float r[CXWL_DEPTH_WIDTH * CXWL_DEPTH_HEIGHT];
    float z[CXWL_DEPTH_WIDTH * CXWL_DEPTH_HEIGHT];
    if (frame->stream != CXWL_DEPTH_STREAM_DEPTH) return;
    uint32_t stride = frame->image.width * sizeof(float);
    if (CxwlDepth_CopyDepthImage(frame, CXWL_DEPTH_RADIAL, r, sizeof(r), stride)
        != CXWL_DEPTH_OK) return;
    if (CxwlDepth_CopyDepthImage(frame, CXWL_DEPTH_Z, z, sizeof(z), stride)
        != CXWL_DEPTH_OK) return;
    /* r[y * frame->image.width + x] 与 z[y * frame->image.width + x] 对应同一像素。 */
    (void)user;
}
```

C++17 在回调内调用 `cxwl::depth_image(*frame)` 取得 R，调用 `cxwl::depth_image(*frame, cxwl::DepthType::Z)` 取得 Z。两次调用分别返回按行紧凑排列的 `std::vector<float>`。C++ 异常需在回调内处理。C 的 `dst_bytes` 为整个缓冲区的字节容量，`row_stride_bytes` 至少为宽度乘 4。输出区域与源图像不可重叠。

R 和 Z 均保留原行列，缺测为 0。没有同帧点云时，读取 Z 返回 `CXWL_DEPTH_UNAVAILABLE`，R 仍可单独读取。对同一帧切换取值无需停采。既有 `CxwlDepthFrame.image`、`coordinate`、原始元数据、PLY 点云与六个采集档位保持原义。Z 的坐标系为 ToF，投影到彩色图还需要相应的标定参数。

在 `Example/bin` 中运行 `CxwlDepthQuality --depth-type z` 读取 Z。省略参数或指定 `--depth-type radial` 读取 R。Windows Viewer 的深度图可在「径向距离 R」和「光轴深度 Z」之间切换。图像、悬停读数和保存的深度文件使用当前选择。R 文件沿用 `depth_` 前缀，Z 文件使用 `depth_z_` 前缀，元数据中 `depth_unit` 为 `sensor_z_m_float32`。点云录制仍保存板端 XYZ。

### 如何判断测距点可用

`STREAMING` 和 `depth_available` 表示已收到对应的数据帧。即使整帧距离都是 0，深度帧也可能正常到达。板端的 `valid_mask` 为 1 时，距离仍可能是缺测值 0，对应的 XYZ 为 (0, 0, 0)。

逐行读取深度和有效位图，分别使用各自的 `row_stride_bytes`。对同一帧、同一像素，先检查 `isfinite(depth_m) && depth_m > 0`。同帧有效位图可用时，还须满足 `valid_mask == 1`。有效位图为空时跳过该平面，不能沿用上一帧的有效位。SNR 可用于进一步筛选。

如果视频正常但深度全为 0 或可用点很少，先将镜头对准 **1 米内、能覆盖画面中心的静止物体**，观察连续几帧。目标过远可能导致缺测，尤其在 48×32 或 16×16 高精度档。可切换到同分辨率普通档复查。

### 标定与点云

RV1103 在采集到每个原生测量时计算有序 XYZ，并与同帧径向距离和质量数据一起发送。上位机显示和录制直接使用收到的 XYZ。传感器坐标系中 X 沿列号增加、Y 沿行号增加、Z 向前，单位为米。当前回调缺少匹配的板端点云时返回 UNAVAILABLE。延迟写盘应复制 XYZ 像素和同帧元数据。仅保存了径向深度的帧无法导出 PLY。实际使用的 F6 标定版本可查询 CxwlDepth_GetDeviceInfo 的 calibration_release_utf8。

#### 读取实时点云

在深度回调中将当前帧传给 `CxwlDepth_GetFramePointCloud`。返回的点云按原始网格排列，缺测点为 (0, 0, 0)。下例放在 C 帧回调内，需包含 `<string.h>` 和 `<stdio.h>`。它打印有效中心像素的 XYZ，单位为米。扩展回调传入 `&extended->frame`。C++ 可用 `cxwl::frame_point_cloud(*frame)` 取得相同的视图。

```c
CxwlDepthFrame cloud = {0};
cloud.size = sizeof(cloud);
if (frame->stream == CXWL_DEPTH_STREAM_DEPTH &&
    CxwlDepth_GetFramePointCloud(frame, &cloud) == CXWL_DEPTH_OK) {
    const size_t x = cloud.image.width / 2, y = cloud.image.height / 2;
    const unsigned char *row = (const unsigned char *)cloud.image.data
                             + y * cloud.image.row_stride_bytes;
    CxwlDepthPoint p;
    memcpy(&p, row + x * sizeof(p), sizeof(p));
    if (p.z_m > 0) printf("%.3f %.3f %.3f m\n", p.x_m, p.y_m, p.z_m);
}
```

#### 将深度帧导出为 PLY

在深度回调中调用 `CxwlDepth_SavePointCloudPly(frame, path_utf8)`，即可将板端同帧 XYZ 同步写成一个 PLY 文件。六个采集档位均可导出。路径用 UTF-8，父目录须已存在。成功写入会替换同名文件。C++ 对应函数为 `cxwl::save_point_cloud_ply(*frame, path_utf8)`。

连续录制时给每帧分配独立文件名。要录制 10 秒，可在应用中启动单调计时器，在回调内按行复制 XYZ，并保留网格、档位、采集代次、帧号、时间戳和时钟域。后台线程使用这些副本写盘。满 10 秒时停止加入新帧，等已入队的帧写完即可。C++ 可用 `cxwl::Image(view.image)` 复制回调内的像素。

传入自有点云副本时，`mode` 须保留原帧的 SDK 档位（1–6）。档位未知或与图像尺寸不符时，保存函数返回 `CXWL_DEPTH_INVALID_ARGUMENT`，已有文件保持不变。全缺测的合法帧会生成零顶点 PLY。


#### 读取录制的 PLY 文件

Viewer 的 `frame-00000001.ply` 等文件各保存一帧，可用点云查看器打开。坐标原点是 ToF 传感器，X 沿原始网格列号增加，Y 沿行号增加，Z 向前，单位为米。Viewer 的旋转、缩放和色标只影响预览。

| 文件头字段 | 含义 |
|---|---|
| `element vertex N` | 实际保存的有效点数。N 为 0 表示这一帧全部缺测。 |
| `width`、`height` | 原始网格的列数、行数。点按行保存并跳过缺测格，仅凭 PLY 无法还原缺测格的位置。 |
| `mode` | 1、2 为 48×32，3、4 为 8×8，5、6 为 16×16。每组依次为普通、高精度。 |
| `session_epoch`、`sequence` | 采集代次和设备帧号。可用同一代次内的帧号检查连续性。文件名中的编号表示保存顺序。 |
| `timestamp_ns`、`clock_domain` | 测量时间和时钟域。时钟域 2 表示板端单调时钟。同一代次两帧的时间戳之差除以十亿，即为间隔秒数。 |

在录制目录中将以下代码保存为 `read_cloud.py`，运行 `python read_cloud.py`。它用 Python 3 标准库读取文本头，按小端格式解析 `end_header` 行后的数据。每个点依次占用三个 float32，共 12 字节。

```python
from pathlib import Path
from struct import iter_unpack

for path in sorted(Path(".").glob("frame-*.ply")):
    header, data = path.read_bytes().split(b"end_header\n", 1)
    lines = header.decode("ascii").splitlines()
    if lines[:2] != ["ply", "format binary_little_endian 1.0"]:
        raise ValueError(f"Unexpected PLY format: {path.name}")
    count = int(next(s.split()[2] for s in lines
                     if s.startswith("element vertex ")))
    meta = dict(s[8:].split(" ", 1) for s in lines if s.startswith("comment "))
    if len(data) != count * 12:
        raise ValueError(f"Unexpected XYZ byte count: {path.name}")
    points = list(iter_unpack("<fff", data))
    print(path.name, meta["sequence"], len(points), points[:1])
```

每行输出文件名、设备帧号、有效点数和首个 XYZ。空帧的首点列表为 `[]`。如果同时录制深度，`depth/` 中的同编号文件保留完整的径向深度网格。选录 RGB 时，`rgb/` 保存独立编号的 JPEG，可用 `frames.csv` 的 `host_elapsed_ns` 查找接收时间最接近的画面。

### 深度与 RGB 的对齐条件

SDK 从相机接收 ToF 坐标系的 XYZ。随包的独立配准示例提供普通 48×32 与原生 RGB 配套的内参、畸变参数和 ToF 到 RGB 的外参，同格式的自有标定也可加载。见 [深度与彩色配准](#用内参和外参将-tof-深度配准到彩色图) 。

普通采集的两路序号独立，时间戳属于不同的时钟域。近似配对可在同一主机单调时钟记录两路回调到达时间，并评估传输与解码延迟。

使用支持三路同步的 IMU 相机时，按 @ref sdk_motion 配置同步采集。彩色扩展回调内调用 `CxwlDepth_SynchronizedColor` 判断本帧有无配对深度。深度扩展回调内调用 `CxwlDepth_SynchronizedFrame` 直接读取匹配的彩色图和六轴样本。三路时间均来自板端单调时钟。时间匹配不改变像素位置或相机内外参，投影到彩色图时仍需空间配准。

设备信息来自选中档案，profile_ready 表示设备档案的连接准备状态。实时连接状态通过 GetSessionStatus 查询。

质量图示例见[复制深度与测量质量](#复制深度与测量质量)。

## 六轴 IMU 采集

两份示例都订阅 RGB、深度和六轴回调，在同一会话代次内收到三路数据后输出计数。示例显式选择 256 批队列，库默认值仍为 64 批。出现缺口时，连续 IMU 样本数重新累计。输出的三路计数表示该代次的接收情况，不代表曝光或积分时刻同步。

### 使用条件

SDK 3.2.0 在 ABI v3 上增加四个 IMU 入口。原有 RGB、深度、SNR、有效图、板端 XYZ 和停采接口保持原布局和语义。未设置时为 `CXWL_MOTION_OFF`。仅能从配有 IMU 且采集服务支持该扩展的相机获取六轴数据。应用部署时请使用配套的共享库，旧版 3.1.2 库没有新符号。

推荐用 `CxwlDepth_OpenSelectedDevice` 选机，`CxwlDepth_GetDeviceCapabilities` 查询当前相机，`CxwlDepth_ConfigureStreams` 同时指定档位和 IMU。示例 `CxwlDepthImu`、`CxwlDepthCppImu` 支持 `--id ID`、`--sn SN` 和 `RUNTIME REGISTRY SAVED_DEVICE_ID` 三种参数。前两种使用当前用户的默认档案。切换相机或重新创建会话后，按新设备能力重新选择。IMU 有无和 ToF 安装方向相互独立。

| 接口 | 如何使用 |
|---|---|
| `CxwlDepth_GetMotionCapabilities` | 选机后查询。`imu_modes & (1u << (mode - 1))` 判断当前公开档位。旧服务正常返回零掩码。 |
| `CxwlDepth_SetMotionOptions` | 停采且空闲时切换 `CXWL_MOTION_OFF` 和 `CXWL_MOTION_IMU`。显式要求 IMU 时，旧服务返回 `CXWL_DEPTH_UNAVAILABLE`。 |
| `CxwlDepth_SubscribeImu` | 设置独立的批次回调及用户指针。传 `NULL` 取消订阅。 |
| `CxwlDepth_GetMotionStatus` | 读取采样率、队列、时间质量和缺口统计。停采后仍可查询上一次结果。 |

传给接口的结构先清零，再填 `size`。所有操作和回调在会话所有者线程执行。通过 `CxwlDepth_Open` 创建初始停止的会话，使用 `CxwlDepth_SelectDevice` 选择已登记 ID，然后设置档位、查询能力、设置选项、订阅并 `CxwlDepth_Start`。正在采集的会话须先调用 `CxwlDepth_Stop`，继续派发直到 `GetSessionStatus` 报告 `STOPPED` 且 `busy == 0`。使用 `CxwlDepth_Connect` 等自动开流接口时也遵循此规则。原有程序无需修改即可继续采集双流。

### 三路同步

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

### 数据与时钟

- 使用 `CXWL_MOTION_IMU` 时，IMU 和图像共用采集会话，独立传输。IMU 开启后仍可同时读取板端点云。此模式不提供逐帧匹配、绝对姿态或曝光同步保证。
- 按 `count` 消费一批内的全部样本。当前服务的原始批次每批 24 个，约每秒 1,710 个样本。将 `samples` 和 `capture_generation_utf8` 在回调返回前复制出来。将采集代次、`session_epoch`、`imu_epoch` 和 `sequence` 一起用于去重。切档、重连或重启后重建积分状态。
- 坐标按芯片自身 XYZ 轴排列。角速度输出 rad/s，比力输出 m/s²。原始整数乘能力结构中的系数即可复原换算。未应用零偏、温漂、重力补偿或相机外参。静止时比力通常包含重力响应。
- `tick24` 是会回绕的芯片计数。`timestamp_ns` 是按板端单调时钟拟合的估计。`TIME_VALID` 置位时才使用它。`INTERVAL_VALID` 置位时才读取 `earliest_ns` 和 `latest_ns`。时间无效时仍可使用六轴原始值。前 46 批用于预热，还需后一批检查相邻样本。`fifo_done_ns` 是读完 FIFO 的时刻。不同流的时间字段不能直接相减来认定物理同步。

### 按时间选取样本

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

### 队列和故障

`CxwlDepth_WaitForEvent` 或宿主事件循环推动回调。接收线程持续读入，默认队列为 64 批，可选 1 至 256 批。队列满时淘汰最早的整批，并将 `CXWL_IMU_HOST_GAP` 和已知缺失量传给后续批次。统计中的 `samples_dispatched` 表示所有者线程已取出的样本数，取消回调后仍会排空。回调内可读状态，禁止停采或嵌套派发。

`CXWL_IMU_FIFO_RESTART` 表示传感器 FIFO 重新启动，`CXWL_IMU_PIPE_GAP` 表示板端输出中断，`CXWL_IMU_SOURCE_GAP` 表示序号证明存在缺口。出现 `CXWL_IMU_UNKNOWN_LOSS` 时，`known_missing_before` 仅为已知部分。发生中断后应重置滤波器和积分，等待新的连续数据。

开流和停采均为异步操作。`CXWL_MOTION_RAW_READY` 表示收到原始批次，时间是否有效仍逐样本判断。明确开启 IMU 后若通道中断，状态进入 `CXWL_MOTION_FAULT` 并停止本代次。读取 `CxwlDepth_GetStateAlloc` 获取诊断。正常停采后 `discarded_on_stop` 包含待拟合的最后一批及尚未派发的队列，不计为传输丢样。再次启动前请确认停采回执。

### C 与 C++ 示例

两份示例都使用 48×32 普通模式。C 版本展示 `CxwlDepth_ConfigureStreams` 和回调，C++ 版本使用 `cxwl::Session` 的 `device_capabilities()`、`configure_streams()`、`subscribe_imu()` 和 `motion_status()`。传入三个位置参数时，前两项依次为运行库目录和设备档案文件的绝对路径，第三项为已登记的设备 ID。

## Python、ROS 2 和 C#

基础版和 IMU 适配版均提供下列工程。选择与主机架构对应的 SDK，先在包根目录按 `README.md` 连接相机，再用 `CxwlDepthDeviceManagement list` 查看已登记设备。以下命令中的 `ID` 取自该相机的 `id` 字段。每台相机同时只运行一个采集程序。

| 接入方式 | 目录 | 运行条件 |
|---|---|---|
| Python | `Example/python` | 64 位 Python 3.9 及以上、NumPy 1.21 及以上 |
| ROS 2 | `Example/ros2/cxwl_depth_camera` | C++17、ROS 2、colcon、CMake 和对应平台的 SDK |
| C# | `Example/csharp` | .NET 8 SDK 和对应架构的运行时 |

Windows 的运行目录为 `SDK/bin`，Linux 为 `SDK/lib`。保留目录内的动态库和插件，Linux 还需保留符号链接。原 C/C++ 应用可单独使用，无需安装上述依赖。以下示例默认关闭 IMU，启用前确认当前档位支持六轴数据。

### Python 采集

将工作目录切换到解压目录。在 Windows PowerShell 使用 `python`，在 Linux 使用 `python3`。建议在独立的 Python 环境中安装。已安装 NumPy 时，安装命令加 `--no-index` 即可离线安装随包的 wheel。

```bash
python -m pip install ./Example/python/cxwl_depth-3.4.0-py3-none-any.whl
python Example/python/capture.py --id ID --depth-type z --ply cloud.ply
```

封装源码在 `Example/python/bindings`。需要从源码安装时执行 `python -m pip install ./Example/python/bindings`。wheel 提供 Python 接口，运行时仍需本包的原生库。随附示例从包内查找运行目录，自有程序可指定 `runtime`，也可将 `CXWL_DEPTH_RUNTIME` 设为该目录的绝对路径。

```python
import os
from cxwl_depth import Camera, DepthFrame, list_devices

runtime = "SDK/bin" if os.name == "nt" else "SDK/lib"
print(list_devices(runtime=runtime))
with Camera(runtime=runtime, device_id="ID", mode=1, color=False) as camera:
    frame = camera.read(timeout_ms=30000)
    if not isinstance(frame, DepthFrame):
        raise TimeoutError("No depth frame")

r = frame.depth()
z = frame.depth(depth_type="z")
print(r.shape, z.shape, frame.valid.sum())
frame.save_ply("cloud.ply")
```

`read` 每次返回一幅彩色帧、一幅深度帧或一批 IMU 样本。超时返回 `None`，参数为 0 时只处理已就绪的数据。使用上下文管理器，在同一线程打开、读取、切档和关闭。已返回的数组在关闭后仍可使用。

| 对象或方法 | 数据与用法 |
|---|---|
| `ColorFrame.rgb` | 高度、宽度、3 通道的 RGB8 数组。OpenCV 显示前转为 BGR |
| `DepthFrame.depth()` | 二维 float32，默认 `radial`。指定 `z` 读取同帧 XYZ 的第三分量。缺测为 0 |
| `DepthFrame.xyz_m` | 高度、宽度、3 通道的米制 XYZ。`points()` 取出有效点，`save_ply` 保存米制点云 |
| `snr`、`valid_mask`、`valid` | 首峰 SNR、原始有效位、结合距离判断的布尔数组。没有质量图时前两项为 `None` |
| `Camera.set_mode(3)` | 等待停采回执后改用 8×8 普通档。可选 1 至 6 |
| `Camera.capabilities` | 选机后读取档位掩码和安装方向。`supports(1, imu=True)` 判断普通 48×32 档能否开启 IMU |

可按需关闭 `color`、`points` 或 `quality` 以减少复制。关闭 `points` 或没有同帧点云时，`xyz_m` 为 `None`，读取 Z 或保存点云会抛出 `SdkError`。事件队列默认最多 16 项，达到 `queue_size` 后移除最早的一项，`dropped_events` 记录移除次数。耗时处理宜移到其他线程。

使用整机证书接入时，用 `product_sn="SN"` 替换 `device_id="ID"`，命令行用 `--sn SN` 替换 `--id ID`。封装在本轮扫描后按整机序列号选机。需另选已登记的设备档案时指定 `registry` 或 `--registry`。

#### 彩色图、点云与六轴数据

按需要安装 OpenCV 或 Open3D。可从各自的 Python 软件包或适配当前架构的安装源取得。无图形界面时使用 `--save`。没有 Open3D 时，仍可用 `capture.py --ply` 导出点云。

```bash
python Example/python/opencv_view.py --id ID --save color.png
python Example/python/open3d_cloud.py --id ID --save cloud.ply
python Example/python/imu.py --id ID
```

最后一条命令使用 IMU 适配版。自有程序在 `Camera` 中指定 `imu=True`。`ImuBatch.samples` 为结构化数组，可读取 `gyro_rad_s`、`specific_force_m_s2`、`sequence` 和 `flags`。仅在 `flags & TIME_VALID` 非零时使用 `timestamp_ns`。若 `discontinuity` 非零、代次变化或队列有丢弃，重新建立连续积分状态。

按样本时间选取数据时可运行 `python Example/python/imu.py --id ID --imu-max-hz 1000`。从 `cxwl_depth` 导入 `ImuRateLimiter`，在读取循环前创建 `rate = ImuRateLimiter(1000)`，每收到一个 `ImuBatch`，用 `rate.select(batch)` 取得选中的样本数组。原数组保持不变。

使用支持三路同步的 IMU 相机时，运行 `python Example/python/imu.py --id ID --sync`。同步时彩色图默认 15 Hz。需要 30 Hz 彩色图时加 `--rgb-hz 30`，深度仍约为 15 Hz。自有程序可按以下方式区分配对帧和中间彩色帧。

```python
from cxwl_depth import Camera, ColorFrame

with Camera(device_id="ID", synchronized=True, rgb_hz=30, imu_max_hz=1000) as camera:
    while True:
        frame = camera.read(500)
        if not isinstance(frame, ColorFrame):
            continue
        if frame.has_synced_tof:
            print(frame.sequence, frame.sync["tof_sequence"])
        else:
            print(frame.sequence, "没有配对深度")
```

在 `DepthFrame.sync` 读取 `rgb_sequence`、`imu_sequence`、`gyro_rad_s`、`specific_force_m_s2`、`span_ns` 和 `bound_ns`。同组 `ColorFrame.sync` 具有相同字段，普通帧和中间彩色帧返回 `None`。配对标记表示相机已完成匹配。应用分别读取两帧时，按会话、采集代次和两路序号核对。队列淘汰后不要直接取最近收到的彩色帧。只开启 `imu=True` 仍交付独立原始批次。

### ROS 2 节点

Windows x64 使用 ROS 2 Jazzy 和 VS 2022 x64 开发环境。Ubuntu 22.04 x86-64 和 ARM64 使用 ROS 2 Humble。准备 `rclcpp`、`sensor_msgs`、`std_msgs`、`rcl_interfaces`、`launch_ros` 与 `ament_cmake`。下列命令在包根目录执行，使用独立的构建目录。

#### Windows x64

先在已配置 ROS 2 和编译器的 PowerShell 窗口中加载 ROS 2 环境，再执行下列命令。建议使用较短的解压路径。

```powershell
$pkg = (Get-Location).Path
$env:Path = "$pkg\SDK\bin;$env:Path"
$src = "$pkg\Example\ros2\cxwl_depth_camera"
New-Item -ItemType Directory -Force ..\cxwl_ws | Out-Null
Set-Location ..\cxwl_ws
colcon build --merge-install --base-paths "$src" --cmake-args "-DCxwlDepthSdk_DIR=$pkg/SDK/cmake"
. .\install\local_setup.ps1
ros2 launch cxwl_depth_camera camera.launch.py device_id:=ID depth_output:=both
```

#### Linux x86-64 和 ARM64

```bash
source /opt/ros/humble/setup.bash
pkg="$PWD"
mkdir -p ../cxwl_ws
cd ../cxwl_ws
colcon build --merge-install --base-paths "$pkg/Example/ros2/cxwl_depth_camera" \
  --cmake-args "-DCxwlDepthSdk_DIR=$pkg/SDK/lib/cmake/CxwlDepthSdk"
source install/local_setup.bash
ros2 launch cxwl_depth_camera camera.launch.py device_id:=ID depth_output:=both
```

#### 选机与输出

默认从 `config/camera.yaml` 读取参数，启动命令中的同名值优先。参数在启动时读取。按 Ctrl+C 停采，等节点退出后再启动其他程序。

| 参数 | 说明 |
|---|---|
| `device_id`、`product_sn` | 任选其一，分别填写已登记设备 ID 或整机序列号 |
| `runtime`、`registry` | 默认使用共享库所在目录及当前用户的设备档案。需要另选档案时，同时填写 SDK 运行目录和档案文件的绝对路径 |
| `mode` | 1、2 为 48×32，3、4 为 8×8，5、6 为 16×16。每组前者普通，后者高精度 |
| `depth_output` | `z` 只发布光轴深度图，`radial` 只发布径向距离图，`both` 同时发布。默认 `z` |
| `publish_color`、`publish_points` | 在参数文件中分别设置彩色图、点云，默认均开启 |
| `color_max_fps` | 彩色图、彩色相机信息和时间话题的发布帧率上限，单位为帧/秒。仅开启独立 IMU 时默认 5，双流或三路同步默认不限速。`imu.yaml` 明确指定 5。设为 `0` 取消上限 |
| `enable_imu` | 默认关闭。IMU 适配版可用 `enable_imu:=true` 或指定 `params_file:=配置文件绝对路径` 选用 `config/imu.yaml` |
| `synchronized` | 默认关闭。设为 `true` 时请求板端三路同步，同时开启 IMU。需配套服务支持，否则启动失败 |
| `rgb_hz` | 三路同步的彩色采集目标帧率。默认 15，可选 30。深度均约 15 Hz。普通采集保持原设置 |
| `imu_max_hz` | `imu/data_raw` 的目标平均频率，默认 500 Hz，取 1 至 1000 的整数。设为 0 发布全部时间有效的样本。传感器采样率、组内匹配和 `imu/timing` 批次频率不变 |
| `namespace`、`duration_s` | 默认命名空间为 `camera`。默认持续采集。设为 1 至 86400 的整数时，双流就绪后按指定秒数采集 |

以下两条命令分别开启独立 IMU 和三路同步。任选一条运行。第一条每 1 毫秒选取首个时间有效的原始样本。第二条使用默认的 500 Hz，每 2 毫秒选取一次。空段不补点，同一批中的样本可能连续发布。

```bash
ros2 launch cxwl_depth_camera camera.launch.py device_id:=ID enable_imu:=true imu_max_hz:=1000
ros2 launch cxwl_depth_camera camera.launch.py device_id:=ID synchronized:=true
```

需要同时订阅同步组和中间彩色帧时，设置彩色采集目标帧率为 30 Hz，并取消彩色发布限频。

```bash
ros2 launch cxwl_depth_camera camera.launch.py device_id:=ID synchronized:=true rgb_hz:=30 color_max_fps:=0
```

节点使用相对话题名。下表省略默认的 `/camera/` 前缀。每台相机使用独立的节点进程和命名空间。多台相机使用不同坐标系名称，在参数文件中分别填写 `tof_frame`、`color_frame`、`imu_frame`。

| 话题 | 消息 | 内容 |
|---|---|---|
| `depth/image` | `Image` | `32FC1`，米制 Z，无效点为 NaN |
| `tof/radial_m` | `Image` | `32FC1`，米制 R，缺测为 0 |
| `tof/points` | `PointCloud2` | 有序 XYZ，保留网格，无效点三个坐标均为 NaN |
| `tof/snr`、`tof/valid_mask` | `Image` | `mono8`，分别为首峰 SNR 和原始有效位 |
| `color/image_raw` | `Image` | `rgb8`，使用彩色相机坐标系 |
| `depth/camera_info`、`color/camera_info` | `CameraInfo` | 与相应图像共用时间戳及坐标系。未提供匹配光学模型时 K 的首项为 0 |
| `imu/data_raw` | `Imu` | 芯片轴向的角速度和比力。只发送时间有效的样本，姿态协方差首项为 -1 |
| `sync/imu` | `Imu` | 每个同步组匹配的原始六轴测量。独立于 `imu_max_hz` |
| `sync/timing` | `UInt64MultiArray` | 每组的源时间、原始序号、同步质量及缺口计数 |

同一 ToF 帧的图像、质量图与点云使用相同的消息头。没有同帧 XYZ 时跳过 Z 和点云。点云直接取自板端。节点不填入估算内参，不发布未标定的相机与 IMU 外参。查看点云时将 RViz 的固定坐标系设为 `tof_optical_frame`。

普通采集的图像消息头用主机接收时刻的 ROS 时间。IMU 以首批 FIFO 读完时刻及主机接收时间建立偏移，保留有效样本的板端时间间隔。重连、代次变化或缺口后重新建立偏移。

三路同步时，同组彩色、深度、点云和 `sync/imu` 共用由 ToF 积分中心换算的 ROS 时间戳。按此时间戳取齐整组。消息分话题传输，接收端可能缺少其中一项。`sync/timing` 依次给出 ROS 时间、会话代次、ToF 序号与时间、彩色序号与时间、IMU 代次、IMU 序号与时间、三路时间跨度、时间上界、告警、未锁定或拒绝的累计组数、主机淘汰的累计组数。时间单位为纳秒。原始时间保留各自的差值。

`tof/timing` 和 `color/timing` 使用 `UInt64MultiArray`，按顺序给出 ROS 时间、会话代次、帧号、源时间、时钟域和档位。仅在三路同步且 `rgb_hz:=30` 时，`color/timing` 增加第七项 `data[6]`。非零值为配对的 ToF 序号，0 表示中间彩色帧。中间帧使用自身采集时刻换算出的 ROS 时间戳，不产生深度、点云或 `sync/imu`。普通采集和 15 Hz 同步保留六项。

`imu/timing` 给出 ROS 接收时间、会话代次、IMU 代次、首样本号、FIFO 读完时间、批内样本数、发布数、缺口标记和已知缺失数。时间单位为纳秒。

#### 订阅、录制与回放

话题使用传感器数据 QoS，订阅端选择 Best Effort 和 Volatile。IMU 按批接收并逐样本发布，订阅高频数据时可从 Keep Last、深度 512 开始，再按处理耗时调整。应用应同时检查时间、代次和丢样情况。原始批次与时间有效位可通过 SDK 的 IMU 接口读取。

检查高频 IMU 时，在同一采集代次内按以下顺序核对。数组下标从 0 开始。

1. 先检查 `imu/timing`。上一批的首样本号 `data[3]` 加上批内样本数 `data[5]` 应等于下一批的首样本号。同时检查缺口标记 `data[7]` 和已知缺失数 `data[8]`。时间话题本身有缺口时，不能按收到的批次还原完整发布量。
2. 批次连续时，累计 `data[6]` 得到已发布样本数。停采后先处理完队列中剩余的消息，再与同一时段收到的 `imu/data_raw` 条数比较。限频后，发布数可以小于原始样本数。
3. 若少收消息，可另开进程仅订阅 `imu/data_raw` 和 `imu/timing`，与同时处理彩色图和点云的进程比较。高频回调中先保存时间和数据，图像转换、显示和写盘放到其他线程或进程。

在另一个已加载相同 ROS 2 和工程环境的终端中执行下列命令。录制示例需在 `depth_output:=both` 下运行。按 Ctrl+C 结束录制，再停止相机节点，最后执行回放命令。使用 RViz 时加载 `rviz/camera.rviz`。

```bash
ros2 topic list
ros2 topic hz /camera/depth/image
ros2 bag record -o depth_run /camera/depth/image /camera/tof/radial_m /camera/tof/points
ros2 bag info depth_run
ros2 bag play depth_run
```

#### 同机订阅与录制

在 Ubuntu 22.04、ROS 2 Humble 和 Fast DDS 环境中，同机订阅大幅面彩色图或高频 IMU 数据时，可选用随包的共享内存配置。基础版和 IMU 适配版均提供该配置。跨主机通信时请保留原网络配置。

在虚拟机内同时发布 2304×1296 彩色图、点云和高频 IMU 时，先用 `synchronized:=true color_max_fps:=5` 检查主机负载和订阅端缺口。彩色图限频后，只有部分组带彩色话题，深度及 `sync/imu` 仍逐组发布。确需每组取齐时改用 `color_max_fps:=0`，核对各话题时间戳以及 `sync/timing` 最后一项。主机持续处理不及时可能导致整组淘汰或采集中断。只增加 IMU 订阅队列不能解决图像处理超时。

三路同步时，节点在图像回调内复制彩色像素，由独立线程发布 `color/image_raw`。队列最多等待 6 幅图。积压时丢弃最早的待发彩色图并输出警告。各话题到达次序可能改变。订阅端按相同时间戳取齐一组，同时检查 `color/timing` 和实际图像数。彩色话题的单独丢帧不计入 SDK 整组淘汰数。

在两个终端分别进入包根目录，加载工程环境并执行下列命令。共享内存段设为 32 MiB，多进程运行时应预留足够的 `/dev/shm` 空间。设置只对当前终端及其子进程生效。

```bash
cfg="$PWD/Example/ros2/cxwl_depth_camera/config"
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROS_LOCALHOST_ONLY=1
export FASTRTPS_DEFAULT_PROFILES_FILE="$cfg/fastdds-local.xml"
```

同机需要连续接收全分辨率彩色图时，也可在两个终端改用以下配置。此配置只使用共享内存，每段 128 MiB。先确认 `/dev/shm` 空间足够，启动前在所有参与进程中使用同一配置。

```bash
cfg="$PWD/Example/ros2/cxwl_depth_camera/config"
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
unset ROS_LOCALHOST_ONLY
export FASTRTPS_DEFAULT_PROFILES_FILE="$cfg/fastdds-shm-only.xml"
export FASTDDS_DEFAULT_PROFILES_FILE="$FASTRTPS_DEFAULT_PROFILES_FILE"
```

Windows x64 使用 ROS 2 Jazzy 和 Fast DDS 时，若同机订阅大幅面彩色图有缺帧，可在发布端和订阅端分别进入包根目录，在 PowerShell 中执行下列命令。配置仅使用共享内存，每段 128 MiB。所有参与进程需能访问同一共享内存。跨主机、虚拟机之间以及共享内存空间不足时不要使用此配置。

```powershell
$env:RMW_IMPLEMENTATION = "rmw_fastrtps_cpp"
$env:ROS_LOCALHOST_ONLY = $null
$env:ROS_AUTOMATIC_DISCOVERY_RANGE = "SYSTEM_DEFAULT"
$env:FASTRTPS_DEFAULT_PROFILES_FILE = (Resolve-Path "Example/ros2/cxwl_depth_camera/config/fastdds-shm-only.xml").Path
$env:FASTDDS_DEFAULT_PROFILES_FILE = $env:FASTRTPS_DEFAULT_PROFILES_FILE
```

订阅彩色图时，在一个终端启动相机节点，在另一个终端用 `ros2 topic hz /camera/color/image_raw` 查看接收频率。独立 IMU 模式下彩色图默认每秒最多发布 5 帧。逐帧发布时，在启动命令末尾加 `color_max_fps:=0`，并检查 `imu/timing` 的缺口标记。若出现主机队列缺口，可降低彩色图发布频率或在参数文件中关闭 `publish_color`。

IMU 适配版另提供录制参数。录制 IMU 时，先在录制端执行下列命令。示例使用默认命名空间 `/camera`，修改命名空间时同步修改 `imu-record.yaml` 中的话题名。

```bash
ros2 bag record --qos-profile-overrides-path "$cfg/imu-record.yaml" -o imu_run \
  /camera/depth/image /camera/tof/radial_m /camera/tof/points \
  /camera/imu/data_raw /camera/imu/timing
```

再在相机端启动节点。将 `ID` 替换为设备列表中的 ID。

```bash
ros2 launch cxwl_depth_camera camera.launch.py device_id:=ID \
  params_file:="$cfg/imu.yaml" depth_output:=both
```

停止相机节点后，按 Ctrl+C 结束录制。在录制端查看消息数并回放。

```bash
ros2 bag info imu_run
ros2 bag play imu_run
```

`imu/timing` 每批发布一条，`imu/data_raw` 每个选中的时间有效样本发布一条。按下列步骤核对录制结果。

1. 在同一采集代次内，检查相邻批次的首样本号是否连续，查看缺口标记和已知缺失数。
2. 数组下标从 0 开始。将各批 `data[6]` 的发布数相加，与 `imu/data_raw` 的录制条数比较。`data[5]` 是原始样本数，包含时间尚未有效的样本和按上限跳过的样本。不能将两列的差值计为丢样。
3. 批次消息本身有缺失时，不宜用两者的差值推算板端丢样数。队列可缓冲短时积压，仍需核对接收端的持续处理能力。

### C# 采集

`Example/csharp/Cxwl.Depth` 为封装工程，`Example/csharp/Capture` 为命令行示例。Windows 在包根目录执行下列命令，Linux 将 `SDK/bin` 改为 `SDK/lib`。使用 IMU 时在命令末尾加 `--imu`。

```bash
dotnet run --project Example/csharp/Capture -- SDK/bin --list
dotnet run --project Example/csharp/Capture -- SDK/bin --id ID --depth-type z
```

应用引用 `Cxwl.Depth.csproj`。在同一线程创建、读取和释放相机。独立采集线程可将收到的数组交给界面线程显示，释放时仍要等待原线程退出。以下代码在取得深度帧后读取 R 和 Z。

```csharp
using Cxwl.Depth;

var runtime = OperatingSystem.IsWindows() ? "SDK/bin" : "SDK/lib";
using var camera = new Camera(runtime, "ID", mode: 1, color: false);
if (camera.Read(30000) is DepthFrame frame)
{
    float[] r = frame.Depth();
    float[] z = frame.Depth(DepthType.Z);
    Console.WriteLine($"{frame.Info.Width} x {frame.Info.Height}");
}
```

二维深度图按行紧凑排列，像素下标为 `y * frame.Info.Width + x`。`XyzM` 中同一点从该下标乘 3 处开始，依次是 X、Y、Z。`IsValid` 结合有效位和距离判断。缺少点云时 `XyzM` 为空，读取 Z 抛出 `SdkException`。

`Read` 超时返回 `null`，会话报错时抛出 `InvalidOperationException`。事件队列默认最多 16 项，`DroppedEvents` 表示已丢弃的事件数。用 `camera.Device.Supports(3)` 检查档位，再调用 `camera.SetMode(3)` 切到 8×8 普通档。切档等待停采回执，超时后应释放相机再重新打开。

按整机序列号打开时，将第二个参数改为整机序列号并指定 `bySerial: true`。启用 `imu: true` 后，`Read` 还会返回 `ImuBatch`。遍历 `Samples` 读取 `AngularVelocity` 和 `SpecificForce`，仅在 `TimeValid` 为真时使用 `TimestampNs`。

示例可加 `--imu --imu-max-hz 1000`。自有程序在读取循环前创建 `var rate = new ImuRateLimiter(1000);`，每批调用 `rate.Select(batch)` 取得选中的样本数组。与 Python 示例相同，选样函数取 1 至 1000 的整数，传 0 时保留全部时间有效的样本。更换相机时重新创建选样对象。

需要三路匹配时加 `--sync`，彩色默认 15 Hz。需要 30 Hz 时再加 `--rgb-hz 30`，或调用 `new Camera(runtime, id, synchronized: true, imuMaxHz: 1000, rgbHz: 30)`。用 `ColorFrame.HasSyncedTof` 判断是否配对，`SyncedTofSequence` 给出配对深度序号，无配对时为 `null`。完整匹配信息见 `frame.Info.MetadataJson` 的 `sync` 对象。Python 与 C# 同步模式的独立 IMU 输出默认 1000 Hz。传 0 接收完整原始批次，预热期间需检查时间有效位。组内 IMU 始终从全量数据中选取。

## 用内参和外参将 ToF 深度配准到彩色图

独立 C++ 示例 `CxwlDepthRgbdOverlay` 把每个有效 ToF 测距点投到 SDK 原始 RGB8 图像，在对应像素画一个绿点。随包参考参数适用于同一光学及装配规格的 SC3336 与 TMF8829、普通 48×32 深度和 2304×1296 彩色输出。装配角度、镜头或图像裁切发生变化时，应复核配准精度。

随附 `tof_to_rgb.json` 标记为 `tof_mount_degrees = 90`。0° 版本须传入 `--calibration` 和该装配的实测参数文件，文件内标明 `tof_mount_degrees = 0`。标定文件中的角度只声明外参适用范围，不能设置设备方向。单改字段无法把 90° 外参转换成 0° 外参。

### 运行示例

先用设备管理示例登记并选中相机，关闭占用采集的程序。在 Windows 包根目录双击 `Example/bin/CxwlDepthRgbdOverlay.exe`，左侧显示 SDK 原始彩色图，可勾选叠加绿点。右侧单独显示 ToF 深度。Linux x86-64、ARM64 可在无桌面环境下直接保存一张配准图。

在 Windows PowerShell 的 SDK 包根目录执行下列命令。管道会等待 PNG 写完，并在终端显示投影点数。

```powershell
./Example/bin/CxwlDepthRgbdOverlay.exe --save overlay.png | Out-Host
```

| 用途 | 在 SDK 包根目录执行 |
|---|---|
| Linux 保存叠加图 | `./Example/bin/CxwlDepthRgbdOverlay --save overlay.png` |
| 离线验算一个点 | 在相应程序后加 `--project 0,0,1`，结果为 `1256.623857 687.355004`，单位为 RGB 像素 |

三个平台的 `--save` 都会将带 ToF 投影点的原分辨率彩色图写成 PNG。示例收到第一对有效帧后，给视频解码器留出 3 秒启动时间，再保存当前的叠加图并退出。程序默认使用编译时内置的参考参数。使用同格式的自有标定时，在任一模式后加 `--calibration my_tof_to_rgb.json`。

### 选择对应的参数

两份 JSON 随源码位于 `Example/cpp/RgbdOverlay/parameters/`。

| 文件或字段 | 坐标系与用途 |
|---|---|
| `rgb_intrinsics.json` | SDK 原生 RGB 像素模型。单独处理原始 RGB、做镜头去畸变时读取其中的 `K` 和 `D`。 |
| `tof_to_rgb.json` 中的 R 和 t_m | 将原生 ToF XYZ 变换到右手 RGB 光学坐标。矩阵按行存储，点为列向量，平移单位为米。 |
| `rgb_optical_model` 中的 K 和 D | 与上述外参配套的右手光学内参和五个畸变系数。投影时两者都从该对象取。 |
| `rgb_optical_model.model_pixels_to_sdk_pixels` | 将光学模型像素变换为 SDK RGB8 原始像素的矩阵 H。 |

本组参数使用 8×11 内角点、格长 40 mm 的棋盘板标定。复测时，在近、远距离和不同画面位置采集多个倾角。用 RGB 角点拟合镜头模型，在同一姿态的 ToF 点云中框选板面内部，通过两坐标系中的板面求解 R 和 t。预留独立姿态检验误差。本次 10 个姿态用于拟合，3 个用于验证，验证中最差的 RGB 重投影 RMS 为 0.319 像素，ToF 点到板面 RMS 为 4.62 mm。这些数值描述本次参考标定。

### 从同帧 XYZ 得到彩色像素

1. 以 `CXWL_DEPTH_BOARD` 接入已登记相机，通过 `CxwlDepth_SubscribeEx` 接收帧。在深度回调中调用 `CxwlDepth_GetFramePointCloud` 取同一帧 48×32 的 XYZ。按行跨度读取，跳过无效掩码、非有限测距和非正深度。SDK 深度图记录沿射线的径向距离，点云提供投影所需的三个米制坐标。

2. 用外参将 ToF 点变换到 RGB 光学系。保留位于相机前方的点，将其除以光学轴深度得到归一化坐标。

3. 应用五参数畸变、内参和像素变换 H。式中的 `fx, fy, cx, cy` 来自光学 `K`，畸变系数顺序为 `k1, k2, p1, p2, k3`。

```text
[X, Y, Z] = R * P_tof + t_m
x = X / Z,  y = Y / Z                         (Z > 0)
r2 = x*x + y*y
s = 1 + k1*r2 + k2*r2*r2 + k3*r2*r2*r2
xd = x*s + 2*p1*x*y + p2*(r2 + 2*x*x)
yd = y*s + p1*(r2 + 2*y*y) + 2*p2*x*y
u_opt = fx*xd + cx,  v_opt = fy*yd + cy
[u, v, 1] = H * [u_opt, v_opt, 1]
```

4. 保留 `0 <= u < 2304`、`0 <= v < 1296` 的点，在原始 RGB 图上绘制。若要生成带单位的稀疏深度图，在目标像素记录 RGB 光学系的 `Z`（米）。多个点落到同一像素时取最近的正 Z，无测量像素留空。

这套参数的 H 给出 `u = 2303 - u_opt` 和 `v = v_opt`。SDK 像素的单相机内参与右手光学内参具有不同的水平主点和切向畸变系数，混用会造成水平偏移。图像需要缩放或裁切时，先投影到原生 RGB，再把同一像素变换应用于图像和投影点。

### 安装角度、预览方向和时间

这套外参将 ToF 原点变换到 RGB 光学系的约 `(-9.14, 7.22, -1.06) mm` 处，两光心相距约 11.69 mm，两根前向光轴夹角约 2.37°。完整三维旋转由 R 给出。

先用 `CxwlDepthDeviceManagement profile ID` 或 `profile-sn SN` 查询 ToF 相对 RGB 的安装方向。旧服务未声明方向时，在核对实物后显式设置。示例按深度帧元数据选择预览方向。在参考 RGB 水平镜像模型下，0° 保持 48×32，格点 `(u,v)` 显示在 `(47-u,v)`。90° 先顺时针旋转再水平镜像，输出 32×48，格点显示在 `(v,u)`。未知方向保留原生网格。

实时投影要求角度已知、来源为 ToF 0、标定文件的方向与装配相符。条件不足时保留独立预览，禁用叠加，`--save` 返回失败。`--project` 只做离线几何计算，不验证所接相机。直接把同帧原生 XYZ 传入 `projectToRgb`，用完整外参投影一次。方向校验只能发现明显不匹配，最终精度须用实物验证。

RGB 和 ToF 分别采集。示例在同一设备和采集代次中，选择主机接收时刻最接近的 RGB 帧，最大接收时差 120 ms。快速移动的物体可能出现时间错位。检查空间配准时，让有清楚轮廓的目标静止，分别观察近处和远处的有效投影。

## 产品信息与测量规格

本页区分软件接口契约、传感器典型指标与历史实验室实测，选型时应同时查看每项条件。
### 产品版本

| 项目 | 内容 |
|---|---|
| 产品 | RGBD 深度相机 |
| SDK | 3.4.0（ABI v3） |
| 相机服务 | RV1103 固定地址完整镜像预装 `1.0.0-preview.3-usb-direct`。 |


### 原生深度档位与测距范围

使用下表的 SDK 常量连接或切档。深度、SNR、有效位和板端 XYZ均按所选原生网格逐行排列。

| 档位 | SDK 常量和值 | 板端预设与驱动参数 | 预设标称上限 |
|---|---|---|---:|
| 48×32 普通 | `CXWL_DEPTH_BOARD = 1` | mode24，`-d 11` | 5.7 m |
| 48×32 高精度 | `CXWL_DEPTH_BOARD_HIGH_ACCURACY = 2` | mode25，`-d 12` | 1.4 m |
| 8×8 普通 | `CXWL_DEPTH_BOARD_8X8 = 3` | mode30，`-d 0` | 5.7 m |
| 8×8 高精度 | `CXWL_DEPTH_BOARD_8X8_HIGH_ACCURACY = 4` | mode31，`-d 2` | 5.7 m |
| 16×16 普通 | `CXWL_DEPTH_BOARD_16X16 = 5` | mode32，`-d 5` | 5.7 m |
| 16×16 高精度 | `CXWL_DEPTH_BOARD_16X16_HIGH_ACCURACY = 6` | mode33，`-d 6` | 1.4 m |

上限来自厂商预设表。8×8 高精度提高近距精度，标称上限为 5.7 m。厂商从 20 cm × 26 cm、18% 反射率灰卡测得典型最小探测距离为 10 mm。厂商还在 350 lux 荧光照明下，用 16×16 高精度档扫描 10 mm–1 m，图中比较 600K 和 1800K 积分。可用距离取决于目标反射率、照明、积分、SNR 阈值及像素位置。 [TMF8829 数据手册表 6](https://look.ams-osram.com/m/4215c1ea1a30e283/original/TMF8829-Time-of-flight-sensor.pdf#page=25) · [表 5 与图 3](https://look.ams-osram.com/m/4215c1ea1a30e283/original/TMF8829-Time-of-flight-sensor.pdf#page=17)


### 版本兼容矩阵与验收范围

| 主机与接口 | 相机与验证范围 |
|---|---|
| Windows x64，SDK 3.4.0，ABI v3 | RV1103 通过 CX2 USB 直连。SDK 提供六个采集档位，Viewer 提供两个 48×32 档位。 |
| Linux x86-64 与 Linux ARM64，SDK 3.4.0，ABI v3 | 使用相同的 CX2 协议和六档 C/C++ 接口。查阅对应架构的离线与单机实测回执。 |

实机验收使用一台相机，比较导出 PLY 与相机传回的同帧 XYZ，并检查有效深度、视频和会话释放。表中的标称测距指标来自传感器数据手册。

### 普通 48×32 模式的典型有效探测距离

下表取自 TMF8829 数据手册的 48×32 普通模式典型值。传感器测距测试使用 66 ms 周期、1200k 积分迭代，目标处为 350 lux 荧光照明。SDK 2.0.0 的历史帧率实验另用 600k。600k 和 1200k 分别表示约 60 万次、120 万次积分迭代。寄存器每单位对应 1024 次迭代。1.5 m × 1.5 m 的测试目标垂直于被测区域。反射率在 940 nm 处定义。

| 目标 | 中心像素 | 边角像素 |
|---|---|---|
| 90% 白卡 | 2.7 m | 1.9 m |
| 18% 灰卡 | 1.2 m | 0.8 m |

中心与边角分别按手册给出的像素位置读取。目标反射率、环境光、入射角、遮挡和安装都会影响现场结果。 [TMF8829 数据手册 §5.1](https://look.ams-osram.com/m/4215c1ea1a30e283/original/TMF8829-Time-of-flight-sensor.pdf#page=16)

视频和深度使用不同单调时钟域，不能直接相减作为链路延迟。测延迟需使用共同事件及同一时钟的端到端记录；从连续深度帧时间戳可计算深度测量间隔，从会话状态可读取 video_fps。

### 精度与坐标

准确度描述相对参考距离的偏差，重复性描述静态重复采样的分散程度。SDK 使用板端生成、与深度帧对应的 ToF 坐标系米制 XYZ。X 沿列号增加，Y 沿行号增加，Z 向前。

## JSON 返回契约

以下为 ABI v3 的 JSON 契约。五个接口返回 UTF-8 JSON，末尾 NUL 计入 size；空设备列表为 `[]`，不是空指针。深度帧 metadata_json_utf8 仅在回调内有效；视频帧该指针为 NULL，不是字符串 `null`。

JSON Schema（draft 2020-12）和脱敏示例随文档提供。新增字段属于兼容扩展，调用方必须忽略未知字段；删除必有字段、改变已有字段类型或含义需要新的 ABI 契约。诊断文字和 phase 可变化，勿据此硬编码业务状态。未知状态值应保留原始 JSON 并走保守的未知分支。`check_id`、`tof_timestamp_ns` 在所有取值范围内都是 JSON integer。`raw_host_dispatch_ns` 等标为十进制字符串的诊断计时字段在所有取值下都是 string。按字段的 Schema 解析，类型不会在 2^53 处切换。Python 的 `json.loads` 保留整数精度；JavaScript 应在首次解析时使用保留整数原文的解析器，或从 C 结构读取时间戳和检查 ID。先解析成双精度浮点再转 BigInt 可能已经丢失低位。

下方“必有”只表示所在对象出现时必须有；可选字段可以缺省，只有明确列出 null 的字段允许 null。Open 与 Connect 系列的 GetState 字段有差异，业务控制优先使用 GetSessionStatus/GetManagerStatus。


### 一次分配的 JSON 快照

五个查询分别提供 ListDevicesAlloc、GetStateAlloc、GetUsbStatusAlloc、ListSavedDevicesAlloc、GetDeviceManagerStateAlloc，返回格式与对应缓冲区函数完全相同。参数为句柄、char **、uint32_t *；成功容量包含末尾 NUL，失败输出设为 NULL 和 0。

~~~c
char *json = NULL;
uint32_t bytes = 0;
CxwlDepthResult result = CxwlDepth_GetStateAlloc(session, &json, &bytes);
if (result == CXWL_DEPTH_OK) {
    /* 在这里解析 json；bytes - 1 是 UTF-8 内容长度。 */
    CxwlDepth_FreeJson(json);
}
~~~

查询仍在句柄所有者线程调用，支持帧／事件回调内的只读查询。返回字符串不依附句柄，可以在关闭句柄后继续读取，并在任意线程调用 FreeJson 释放；同一指针只释放一次，不能同时读写与释放。FreeJson(NULL) 成功。不得使用 free、delete 或其他模块的释放函数；在卸载 SDK 共享库前释放全部快照。帧里的 metadata_json_utf8 仍是回调借用内存，不能传给 FreeJson。

C++ 可用 cxwl::state、cxwl::devices、cxwl::manager_state 获取 std::string，辅助函数自动释放 SDK 快照。

#### 会话登记设备列表

[机器可读 Schema](sdk/schemas/ListDevices.schema.json)

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `id` | string | 是 | 设备 ID；Open 为内部登记 ID，Connect 为不透明 ID；勿解析。 |
| `name` | string | 是 | 显示名，可为空。 |
| `host` | string | 是 | 设备连接地址；对外日志须脱敏。 |
| `serial` | string | 是 | 登记序列号，可为空；须脱敏。 |
| `ready` | boolean | 是 | 设备档案的连接准备状态。实时连接状态通过 GetSessionStatus 查询。 |
| `selected` | boolean | 是 | 是否当前所选。 |
| `family` | string | 是 | 兼容的设备族标识。 |
| `modes` | array | 是 | 为兼容旧客户端保留的 48×32 档位 `[1, 2]`。 |
| `supported_modes` | array | 否 | 运行库支持的全部 SDK 档位，本版为 `[1, 2, 3, 4, 5, 6]`。较早的运行库缺少此字段时可回退读取 `modes`。 |

#### 管理器登记设备列表

[机器可读 Schema](sdk/schemas/ListSavedDevices.schema.json)

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `id` | string | 是 | 不透明设备 ID，供管理器及连接选项使用。 |
| `name` | string | 是 | 自定义显示名。档案使用系统默认名称时，此查询返回空字符串，档案本身不变。 |
| `selected` | boolean | 是 | 是否当前默认。 |
| `ready` | boolean | 是 | 设备档案的连接准备状态。实时连接状态通过 GetSessionStatus 查询。 |

#### GetState 的 state 与 connection_state 字段

[机器可读 Schema](sdk/schemas/GetState.schema.json)

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `connection_state` | string | 是 | connecting/connected/reconnecting/error/stopping/stopped/disconnecting；所有连接入口均提供。 |
| `error` | string | 是 | Connect 系列为错误分类字符串或空；Open 会话为内部诊断文本或空。程序优先读取 GetSessionStatus.error_category。 |
| `busy` | boolean | 是 | 操作执行／退出中。 |
| `mode` | integer | 是 | SDK 档位 1–6。调用连接和切档接口时传入此编号，对应关系见下方帧元数据表。 |
| `video_available` | boolean | 是 | 当前代次视频可用。 |
| `depth_available` | boolean | 是 | 当前代次已收到深度帧，可用测距点数须逐像素判断。 |
| `connection_stage` | integer | 是 | 0=IDLE，1=CHECKING，3=STARTING，4=WAITING_FOR_DEPTH；保留 2。 |
| `retaining_display` | boolean | 是 | 恢复期间可临时保留上一帧像素。 |
| `switch_active` | boolean | 是 | 正在切换采集模式。 |
| `switch_estimated_ms` | integer | 是 | 最近一次切换的预计毫秒数，仅在 switch_active 为 true 时用于进度提示。 |
| `video_fps` | number | 是 | 主机按约 1 秒窗口统计的视频帧率，清除视频后为 0。 |
| `depth_clear_reason` | string | 是 | 深度清除原因；诊断字符串，可为空。 |
| `board_files_device_id` | string | 是 | 需要修复的设备不透明 ID；无则空。 |
| `usb_error` | string / null | 否 | USB 诊断文本；没有 USB 对象时可能省略或为 null。 |
| `device_id` | string | 否 | Open 会话选中设备的登记 ID。 |
| `user_stopped` | boolean | 否 | Open 会话主动停止标志。 |
| `retry_pending` | boolean | 否 | Open 会话待重连。 |
| `board_files_required` | boolean | 否 | Open 会话要求修复板端文件。 |
| `epoch` | integer | 否 | Open 会话的展示代次；Connect 系列从结构化状态读取 session_epoch。 |
| `state` | string | 否 | Open 会话可读状态文字，不作为枚举解析。 |
| `detail` | string | 否 | Open 会话的详细状态文字。 |

`device_id/user_stopped/retry_pending/board_files_required/epoch/state/detail` 仅 Open 会话提供。其余公共字段两条路径都有；usb_error 根据 USB 对象是否存在可能缺省。Connect 系列中的 error 是空字符串或 usb_setup_failed/board_files_required/capture_failed，Open 中 error 为内部诊断文本。

#### 会话 USB 状态

[机器可读 Schema](sdk/schemas/GetUsbStatus.schema.json)

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `state` | string | 是 | idle/checking/ready/network_required/update_required/registration_required/enrolling/enrolled/using_saved_device/cancelled/error。`checking`、`enrolling` 时继续派发。会话停止且空闲，检查 ID 有效且状态为 `ready`、`network_required`、`update_required` 或 `registration_required` 时可提交 `CxwlDepth_EnrollUsb`。`start_after=0` 时等登记完成再启动。检查取消或 ID 失效后重新检查。 |
| `check_id` | integer | 是 | 按 64 位整数读取。停止或登记库变化后，原检查结果变为 `cancelled`，ID 归零，须重新检查。 |
| `phase` | string | 否 | 诊断阶段字符串；可新增。无检查对象时省略。 |
| `error` | string | 否 | 诊断文本，成功时可为空；无检查对象时省略。 |
| `device_id` | string | 否 | 会话级 USB 状态中的内部登记 ID。 |
| `runtime_replaced` | boolean | 否 | 是否替换运行文件。 |
| `attachment_id` | string | 否 | 接入指纹，不透明值。 |
| `host_authorization_id` | string | 否 | 当前系统用户对这台相机的主机授权标识。登记成功后可将此标识交给设备管理员，用于单独授予维护或标定权限。 |
| `known` | boolean | 否 | 发现时是否已登记。 |
| `absent` | boolean | 否 | 是否未发现 USB。 |

#### 设备管理器状态

[机器可读 Schema](sdk/schemas/GetDeviceManagerState.schema.json)

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `busy` | boolean | 是 | 内部会话／后台操作忙。 |
| `can_manage` | boolean | 是 | 无采集句柄且管理器空闲。 |
| `usb` | object | 是 | 使用上面的会话 USB 字段表，管理器省略 `device_id`。 |
| `maintenance` | object | 是 | 对象，字段见下表。 |
| `recovery` | object | 是 | 设备恢复进度与结果，字段见下表。 |

#### recovery 子对象

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `state` | string | 是 | idle/running/ready/error；ready 表示恢复完成，可以重新连接。 |
| `error` | string | 否 | 错误说明；成功时为空。 |
| `exit_code` | integer | 否 | 完成后的 设备操作结果码。 |
| `faults_cleared` | boolean | 否 | 本次恢复及运行环境验证是否完成。 |
| `cleared_fault_count` | integer | 否 | 清理的故障标记数。 |
| `board_archive` | string | 否 | 板端故障证据目录。 |
| `runtime_replaced` | boolean | 否 | 是否更新了配套运行文件。 |

#### maintenance 子对象

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `state` | string | 是 | idle/running/ready/error。必须检查 ready 才能判断维护成功。 |
| `exit_code` | integer | 否 | 设备操作结果码；完成后出现，-1 表示启动／异常失败。 |
| `error` | string | 否 | 错误说明；错误或完成后出现，可为空。 |
| `archived_rollbacks` | integer | 否 | 成功归档的旧副本数；完成回执中出现。 |
| `runtime_replaced` | boolean | 否 | 是否替换当前载荷；完成回执中出现。 |

### CxwlDepthFrame.metadata_json_utf8

[机器可读 Schema](sdk/schemas/FrameMetadata.schema.json)

`CxwlDepthFrame.mode` 与 `GetStateAlloc` 的 `mode` 使用 SDK 档位。元数据中的 `sensor_mode` 和 `candidate_mode` 用于诊断。`width`、`height` 与 `dtof_width`、`dtof_height` 分别相等。

| SDK 档位 | 网格 | 精度 | `sensor_mode` | `candidate_mode` | `dtof_bytes` |
|---|---|---|---|---|---|
| 1 | 48×32 | 普通 | 11 | 24 | 6144 |
| 2 | 48×32 | 高精度 | 12 | 25 | 6144 |
| 3 | 8×8 | 普通 | 0 | 30 | 256 |
| 4 | 8×8 | 高精度 | 2 | 31 | 256 |
| 5 | 16×16 | 普通 | 5 | 32 | 1024 |
| 6 | 16×16 | 高精度 | 6 | 33 | 1024 |

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `width` | integer | 是 | 输出深度列数。 |
| `height` | integer | 是 | 输出深度行数。 |
| `depth_unit` | string | 是 | 径向米制 float32。 |
| `depth_location` | string | 是 | 原生测距。 |
| `native_order` | boolean | 是 | 保留原网格顺序。 |
| `interpolation` | boolean | 是 | 不插值。 |
| `source_generation` | string | 是 | 板端采集代次；与帧 capture_generation_utf8 对应。 |
| `generation` | integer | 是 | 主机展示代次；与 session_epoch 对应。 |
| `frame_id` | integer | 是 | 板端测量帧号。 |
| `tof_sequence` | integer | 是 | 板端深度序号。 |
| `tof_timestamp_ns` | integer | 是 | 板端单调时间，纳秒；按 64 位整数读取。 |
| `calibration_release` | string | 是 | 板端帧报告的标定发布标识，对应配套标定清单的 release_id。 |
| `sensor_mode` | integer | 是 | 传感器预设。 |
| `candidate_mode` | integer | 是 | 板端普通／高精度模式。 |
| `model` | string | 是 | 当前模式显示名。 |
| `raw_age_ms` | number | 是 | 接收路径估计的数据年龄，包含请求往返耗时，单位毫秒。 |
| `raw_board_age_ms` | number | 否 | 板端驱动完整帧发布时间到 接收端采样时刻的数据年龄，毫秒。 |
| `raw_request_roundtrip_ms` | number | 否 | 主机本次取数的完整往返时间，毫秒。 |
| `raw_host_dispatch_ns` | string | 否 | 主机入队时单调时钟纳秒，十进制字符串；仅供本进程时延诊断。 |
| `raw_callback_dispatch_ms` | number | 否 | 主机入队到 SDK 准备回调的时间，毫秒。 |
| `raw_age_lower_bound_ms` | number | 否 | 驱动完整帧发布到准备回调的时延下界。 |
| `raw_age_upper_bound_ms` | number | 否 | 同一分段时延上界，以下界加本次完整 RTT 保守估算。 |
| `dtof_fov_correction` | number | 是 | 深度处理采用的 ToF 视场校正档位，本产品为 6（F6）。传感器自身的档位见 sensor_fov_correction。 |
| `tof_reused` | boolean | 是 | 未重用旧深度。 |
| `work_mode` | string | 是 | 原生深度路径。 |
| `dtof_width` | integer | 是 | 原始测距列数。 |
| `dtof_height` | integer | 是 | 原始测距行数。 |
| `dtof_bytes` | integer | 是 | 原始测距包字节数（每点 4 字节）。读取图像时按各自的 `row_stride_bytes` 换行。 |
| `dtof_format` | string | 是 | 板端原始数据布局。 |
| `dtof_range_unit` | string | 是 | 原始测距量化单位；输出图像已换成米。 |
| `dtof_source` | string | 是 | 原始测距来源标识。 |
| `dtof_coordinate` | string | 是 | 原生径向坐标。 |
| `tof_filter_raw_preserved` | boolean | 是 | 原始测距保留。 |
| `pairing_policy` | string | 是 | 深度和视频的输出方式；independent_streams 表示分别输出。 |
| `sensor_fov_correction` | integer | 否 | 板端回执的传感器 FOV 设定；有标定回执时出现。 |
| `processing_fov_correction` | number | 否 | 标定回执中的处理档位，与 dtof_fov_correction 对应，本产品为 6。 |
| `temporary_fov_calibration` | boolean | 否 | 是否临时覆盖；有标定回执时出现。 |
| `tof_calibration` | object | 否 | 对象，字段见下表。 |

#### tof_calibration 子对象

| 字段 | 类型 | 必有 | 含义 |
|---|---|---|---|
| `schema` | number | 是 | 板端标定回执版本。 |
| `run_id` | string | 是 | dtof_ 加板端采集代次。 |
| `sensor_fov_correction` | integer | 是 | 传感器 FOV 设定。 |
| `processing_fov_correction` | number | 是 | 标定回执中的处理视场校正档位，6 对应 F6。 |
| `temporary_calibration` | boolean | 是 | 传感器 FOV 与处理 FOV 是否不同。 |

分段时延统计区间为板端完整帧发布至 SDK 准备回调。其他底层传输附带的 boot_id、protocol、raw_*、video_* 等字段保留为扩展诊断，不属于应用控制契约。生产日志应对设备／接入身份脱敏。

### 脱敏示例

[samples.json](sdk/schemas/samples.json) 包含所有接口及 Open/Connect 两条状态路径。设备 ID、地址和代次为合成值；字段与实现一致，不表示一次实际硬件测试。

```json
{
  "ListDevices": [
    {
      "id": "sample-device",
      "name": "RGBD Camera",
      "host": "192.0.2.1",
      "serial": "SAMPLE",
      "ready": true,
      "selected": true,
      "family": "CXWL Depth Camera",
      "modes": [
        1,
        2
      ],
      "supported_modes": [
        1,
        2,
        3,
        4,
        5,
        6
      ]
    }
  ],
  "ListSavedDevices": [
    {
      "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "name": "",
      "selected": true,
      "ready": true
    }
  ],
  "GetState_Connect": {
    "connection_state": "connected",
    "error": "",
    "busy": false,
    "mode": 1,
    "video_available": true,
    "depth_available": true,
    "connection_stage": 0,
    "retaining_display": false,
    "switch_active": false,
    "switch_estimated_ms": 0,
    "video_fps": 29.8,
    "depth_clear_reason": "",
    "board_files_device_id": "",
    "usb_error": ""
  },
  "GetState_Open": {
    "connection_state": "connected",
    "error": "",
    "busy": false,
    "mode": 1,
    "video_available": true,
    "depth_available": true,
    "connection_stage": 0,
    "retaining_display": false,
    "switch_active": false,
    "switch_estimated_ms": 0,
    "video_fps": 29.8,
    "depth_clear_reason": "",
    "board_files_device_id": "",
    "usb_error": "",
    "device_id": "sample-device",
    "user_stopped": false,
    "retry_pending": false,
    "board_files_required": false,
    "epoch": 1,
    "state": "采集中",
    "detail": ""
  },
  "GetUsbStatus": {
    "state": "registration_required",
    "check_id": 1,
    "phase": "adb_identity_and_delivery_probe",
    "error": "",
    "device_id": "",
    "runtime_replaced": false,
    "attachment_id": "sample-attachment",
    "known": false,
    "absent": false
  },
  "GetUsbStatus_Idle": {
    "state": "idle",
    "check_id": 0
  },
  "GetDeviceManagerState": {
    "busy": false,
    "can_manage": true,
    "usb": {
      "state": "registration_required",
      "check_id": 1,
      "phase": "adb_identity_and_delivery_probe",
      "error": "",
      "runtime_replaced": false,
      "attachment_id": "sample-attachment",
      "known": false,
      "absent": false
    },
    "maintenance": {
      "state": "ready",
      "exit_code": 0,
      "error": "",
      "archived_rollbacks": 1,
      "runtime_replaced": false
    },
    "recovery": {
      "state": "idle"
    }
  },
  "FrameMetadata": {
    "width": 48,
    "height": 32,
    "depth_unit": "sensor_radial_m_float32",
    "depth_location": "native_sensor",
    "native_order": true,
    "interpolation": false,
    "dtof_fov_correction": 6,
    "tof_reused": false,
    "work_mode": "dtof_candidate",
    "dtof_width": 48,
    "dtof_height": 32,
    "dtof_bytes": 6144,
    "dtof_format": "range_uq2_u16le_snr_u8_valid_u8",
    "dtof_range_unit": "0.25_mm",
    "dtof_source": "tmf8829_ipc_first_peak",
    "dtof_coordinate": "sensor_radial_native",
    "tof_filter_raw_preserved": true,
    "pairing_policy": "independent_streams",
    "processing_fov_correction": 6,
    "source_generation": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "generation": 1,
    "frame_id": 20,
    "tof_sequence": 20,
    "tof_timestamp_ns": 1000000000,
    "calibration_release": "sample-f6-release",
    "sensor_mode": 11,
    "candidate_mode": 24,
    "model": "Native48",
    "raw_age_ms": 0.4,
    "sensor_fov_correction": 6,
    "temporary_fov_calibration": false,
    "tof_calibration": {
      "schema": 1,
      "run_id": "dtof_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "sensor_fov_correction": 6,
      "processing_fov_correction": 6,
      "temporary_calibration": false
    }
  }
}
```

## 状态、错误与排查

先区分同步返回码、异步会话状态与设备维护结果，再决定修正参数、重新连接还是恢复设备。
### 返回码与动作

| 返回码 | 常见触发 | 应用动作 | 自动重试 |
|---|---|---|---|
| OK (0) | 同步成功或异步请求已受理 | 异步操作继续派发事件，并查询对应状态 | 不适用 |
| INVALID_ARGUMENT (1) | 空指针、失效句柄、模式／路径冲突、在已有宿主事件循环中调用 Poll 或 WaitForEvent | 修正调用，使用有效句柄 | 否 |
| BUSY (2) | 尚在操作、回调中控制或释放未完成 | 回调返回后继续派发；Disconnect/Close 要保留句柄和上下文直到 OK | 可，有界业务等待；退出清理继续完成 |
| WRONG_THREAD (3) | 调用线程不是句柄所有者 | 将操作投递回所有者线程；C/C++ 无需创建 Qt 对象 | 否 |
| DEVICE_NOT_FOUND (4) | 目标不存在、档案未就绪或 USB 检查 ID 过期 | 重新枚举／扫描，再明确选择目标 | 条件修复后 |
| BUFFER_TOO_SMALL (5) | JSON 容量不足或输出结构 size 过小 | JSON 按返回容量重新分配；结构体设 size=sizeof(type) | 容量修复后 |
| UNAVAILABLE (6) | 初始化／内部操作失败、离线保护、USB 登记无法受理 | 立即 GetLastError；再读状态诊断 | 先定位原因 |

每个函数的具体返回码以头文件为准。公共异常边界与日志回调重入规则在返回码枚举中说明。GetLastError 保存本线程最近一次同步失败，成功调用不清除；异步失败可能没有新的 last error，必须读取结构化状态。

### 按会话错误类别处置

| error_category | 典型含义 | 处理 |
|---|---|---|
| NONE (0) | 无会话错误 | 结合 state 和帧可用位判断 |
| USB (1) | USB 网卡、设备序号或实例核对、准备失败 | 检查 USB 数据线和设备管理器，运行诊断脚本并保存脱敏的 usb_error |
| BOARD_FILES (2) | 板端文件需要修复 | 先 Disconnect 至 OK，再 MaintainBoardFiles(BOARD_REPAIR)，等待维护结果后连接 |
| CAPTURE (3) | 采集启动、视频或深度恢复失败 | 保存 GetStateAlloc 快照，确认网络和供电，再在空闲后 Reconnect |

### 有视频但测不到距离

先确认 `depth_available` 为 1，或已进入深度帧回调。若已收到深度帧但可用点很少，请将镜头对准 1 米内、能覆盖画面中心的静止物体，再观察连续几帧。目标过远可能没有有效返回。也可切换到同分辨率的普通档复查。

按像素统计有限且大于 0 的径向距离。同帧 `valid_mask` 可用时，还要检查对应位置的有效位为 1。只统计有效位会把部分零距离像素计入测距结果。如果一直收不到深度帧，请检查订阅、事件派发和会话错误类别。

### 登记实例不匹配

仅使用已登记档案连接时，若相机的设备实例与档案不符，`GetSessionStatus` 返回 `CXWL_DEPTH_ERROR_USB` 类别。用 `CxwlDepth_GetStateAlloc` 查看 `usb_error`。核对机身序号，重新扫描并确认登记，刷新设备列表后使用新 ID 连接。

### 设备故障恢复

设备报告故障且重连未恢复时，使用 CxwlDepth_RecoverDevice。Viewer 的“设备管理 → 恢复设备”和 C 示例的 recover 命令使用同一接口。

1. 调用 Disconnect，派发事件直到返回 OK，释放采集句柄。
2. 用 ListSavedDevicesAlloc 取得目标设备 ID，调用 CxwlDepth_RecoverDevice(manager, id)。OK 表示请求已受理。
3. 继续 PollDeviceManager，或使用宿主事件循环。收到 CXWL_DEPTH_EVENT_RECOVERY_CHANGED 后，用 GetDeviceManagerStateAlloc 查询 recovery 对象。
4. recovery.state 为 ready 时，用 ConnectWithOptions 连接该已登记设备并启动所需模式；为 error 时读取 recovery.error。

恢复操作保存故障证据、核对设备及采集所有权、清理故障状态并准备配套运行文件。存在活动采集客户端或未释放的设备资源时，结果会给出相应原因。recovery.board_archive 为板端证据目录，cleared_fault_count 为本次清理的故障标记数。

```powershell
./Example/bin/CxwlDepthDeviceManagement.exe list
$deviceId = Read-Host '请输入上一条 list 输出中目标设备的 id'
./Example/bin/CxwlDepthDeviceManagement.exe recover $deviceId
```

### 状态转换

```text
Open -> STOPPED --Start--> CONNECTING --两条流就绪--> STREAMING
                            |                         |
                         失败 v                    断流 v
                           ERROR <---------------- RECOVERING
                            |                         |
                            +--重连/条件修复----------+--> CONNECTING
任意活动状态 --Stop--> STOPPING --> STOPPED（句柄仍有效）
任意状态 --Disconnect/Close--> STOPPING --OK--> 句柄失效
```

connection_stage 是连接准备阶段，不是 state：IDLE=0、CHECKING=1、STARTING=3、WAITING_FOR_DEPTH=4；2 为 ABI 保留值。单纯收到一个深度帧不代表两条流已就绪。切换采集模式、停止或断流清除事件会撤销旧帧的可用性。

### 首次使用与支持材料

首次启动且没有登记设备时，Viewer 显示等待接入。Windows 识别相机的 RNDIS 网卡后，选择「USB 一键连接」并核对相机。SDK 验证预装服务并登记，采集就绪后出现深度图、RGB 视频和点云。示例最多等待 360 秒。若提示固件不匹配，请核对相机所配的服务和 SDK 版本。

反馈问题时附上 Viewer 状态栏「复制诊断」得到的 JSON、`SelfTest -Report` 报告和严格校验结果。同步失败记录 SDK 返回码，异步失败记录当时的状态、阶段和错误类别。发送前请移除凭据、私钥及设备档案内容。

SDK 按 Windows 用户管理默认设备档案并沿用已有登记。应用显式传入 `CxwlDepthOptions.device_store_utf8` 时，档案保存在该路径。Viewer 的界面偏好使用 `$env:LOCALAPPDATA/CXWL/DepthSdkViewer/`，设备凭据由 Windows 凭据管理器保存。`RemoveSavedDevice` 只移除所选登记记录。需重置默认档案时先退出所有 SDK／Viewer 程序，由支持人员指导备份和重置。应用分发包应省略设备档案。


### 收集崩溃现场

程序挂起但仍在运行时，可在 Windows 任务管理器的“详细信息”中右键实际进程（如 `CxwlDepthViewer.exe`），选择创建内存转储，记录生成路径。对于启动后立即崩溃，可由管理员按 [Windows Error Reporting LocalDumps](https://learn.microsoft.com/en-us/windows/win32/wer/collecting-user-mode-dumps) 为该 exe 单独配置 `DumpType=2`，默认目录为 `$env:LOCALAPPDATA/CrashDumps`；若此前没有该程序的 LocalDumps 配置，可在管理员 PowerShell 中运行以下命令。已有配置时先记录原 DumpType，复现后恢复原值。

```powershell
$key = 'HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\CxwlDepthViewer.exe'
reg.exe add $key /v DumpType /t REG_DWORD /d 2 /f
# 完成采集后移除本次新增的值
reg.exe delete $key /v DumpType /f
```

一并保存 SDK 版本、`sdk-manifest.json`、出错时间、日志和复现步骤。dump 可能包含相机帧、内存与凭据，只通过双方确认的支持渠道交付。客户包不包含核心 PDB；支持方需用与该 DLL 精确匹配的内部符号解析，不能使用其他构建的 PDB。

## C 与 C++ 示例

C 和 C++ 链接同一份 CxwlDepthSdk.lib、加载同一个 DLL，无需分别构建 SDK。C 使用 DepthSdk.h；C++ 可直接使用该头文件，也可包含仅由头文件实现的 DepthSdk.hpp，获得错误异常、结构初始化和拥有数据的图像／深度帧副本。C++ 辅助层不改变会话所有者线程、帧有效期或关闭规则。

| 示例 | 运行参数 | 演示及输出 |
|---|---|---|
| CxwlDepthDeviceManagement | `profile ID` 或 `profile-sn SN`，后面可加 `0`、`90` 或 `clear` | 读取设备能力，显式设置或清除本机 ToF 安装角度 |
| CxwlDepthImu、CxwlDepthCppImu | `--id ID` 或 `--sn SN` | IMU 适配版先选机再启用运动流，等待有效时间，读取样本并停采 |
| CxwlDepthRgbdOverlay | `--save overlay.png`，可加 `--sn SN`、`--calibration file.json` | 仅在安装角度与外参匹配时叠加同帧原生 XYZ |
| CxwlDepthQuickStart | 可选模式 `board` 或 `high`，可选参数 `--reconnect` | 日志、诊断、等待两条流、主动重连、BUSY 关闭 |
| CxwlDepthQuality | 可加 `--depth-type radial` 或 `--depth-type z` | 逐行复制同帧深度、SNR 和有效位，统计可用点并显示首个可用点。默认 R，可选择光轴深度 Z |
| CxwlDepthPointCloud | `[-Out dir]` | 保存板端 XYZ 点云和同帧径向深度图，需要相机 |
| CxwlDepthDeviceManagement | list / scan / connect-usb / connect-saved ID / select ID / remove ID / repair ID / maintain ID / recover ID | 列出登记设备，核验 USB 并登记，按 ID 采集指定相机，或执行维护与恢复。两路就绪后打印设备 ID 并释放会话。 |
| CxwlDepthCppQuickStart | 无 | C++ Session、错误处理、回调中复制、回调外读取副本 |
| CxwlDepthThreadedCapture | 无 | 工作线程创建、轮询、关闭；消费线程只读副本；最新帧覆盖队列 |
| CxwlDepthViewer | 无 | 预编译的 Qt Widgets 图形程序，支持查看 RGB、深度与点云 |
| CxwlDepthRgbdOverlay | `--save overlay.png` 或 `--project 0,0,1` | 独立配准示例。把同帧 ToF XYZ 投到 SDK 原始彩色图，Windows 无参数时显示实时窗口。见 [深度与彩色配准](#用内参和外参将-tof-深度配准到彩色图) 。 |

### 推荐运行顺序

```powershell
powershell -File Script/verify-sdk.ps1 -Strict
$out = Join-Path ([IO.Path]::GetTempPath()) ('cxwl-sdk-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $out | Out-Null
# 首次连接先扫描，核对唯一的目标相机后再登记
./Example/bin/CxwlDepthDeviceManagement.exe scan
./Example/bin/CxwlDepthDeviceManagement.exe connect-usb
# 已登记时从此处开始
./Example/bin/CxwlDepthDeviceManagement.exe list
./Example/bin/CxwlDepthPointCloud.exe -Out $out
./Example/bin/CxwlDepthQuickStart.exe board
./Example/bin/CxwlDepthQuickStart.exe high --reconnect
```

PointCloud 在 `-Out` 指定的已有目录创建 cloud.ply 与 depth.pgm。省略参数时使用当前目录。PGM 保存大端 16 位毫米值，0 表示无效。该命令行示例的 cloud.ply 以 ASCII 文本写入有效 XYZ，单位米。Viewer 和 `CxwlDepth_SavePointCloudPly` 导出小端二进制 PLY。文件写入失败返回非零。

### USB 路径选择

| 生命周期 | 检查 | 登记／开始 | 用途 |
|---|---|---|---|
| 推荐：管理器 + ConnectWithOptions | ScanUsb，GetManagerStatus.usb_check_id | target=USB，传入同一管理器的检查 ID | 有设备选择、维护或管理界面的应用 |
| Open 的分步会话 | CheckUsb，GetUsbStatusAlloc 返回 check_id | EnrollUsb(check_id, start_after)，随后可 Start | 自行控制配置和启动时机 |
| 默认自动接入 | Connect 内部执行 | SDK 按默认策略处理 | QuickStart 与简单集成 |

两台相机可同时接入 Windows。登记时在当前进程设置 `CXWL_DEPTH_USB_SERIAL` 为目标机身序号，运行 `scan` 核对目标，再运行 `connect-usb`。每次 `connect-usb` 都会自行扫描并在同一管理器内使用新的检查 ID。登记后运行 `list`，将返回的 `id` 传给 `connect-saved ID`。两个进程各指定一个不同的设备 ID，即可同时采集。

这些是仍受支持的互补入口，不能仅因功能相近而标为弃用。Subscribe 适合只收图像；SubscribeEx 适合同时读取质量图，两者互相替换。

共享 C 辅助函数在 Example/common/SampleSupport.h。示例提示使用 UTF-8 中英双语；API 标识、JSON 字段和底层诊断原文保持不变，便于检索。异步失败使用 error_category，不能把旧的 GetLastError 当成此次异步操作的结果。跨线程示例不让 SDK 句柄离开工作线程。


### 任务 → API 与示例

| 我要完成的任务 | API／字段 | 参考示例 |
|---|---|---|
| 无相机验证运行库 | `CxwlDepth_AbiVersion`、`CxwlDepth_GetCapabilities` | 使用 `DepthSdk.h` 直接调用 |
| 快速连接并接收两条流 | `CxwlDepth_Connect`、`CxwlDepth_WaitForEvent`、`frame.stream` | C QuickStart |
| 连接指定已登记设备 | `CxwlDepth_ConnectWithOptions`、`CXWL_DEPTH_TARGET_SAVED`、`CXWL_DEPTH_CONNECT_SAVED_ONLY` | DeviceManagement connect-saved ID |
| 检查 USB 后登记 | `CxwlDepth_ScanUsb`、`CxwlDepthManagerStatus.usb_check_id` | DeviceManagement connect-usb |
| 判断断流／恢复进度 | `CxwlDepthSessionStatus.state`、帧可用位、`CxwlDepth_GetStateAlloc` | QuickStart、QtViewer |
| 读取同帧质量图 | `CxwlDepth_SubscribeEx`、`snr`、`valid_mask` | DepthQuality |
| 保存米制点云与深度图 | `CxwlDepth_GetFramePointCloud` | PointCloud 采集后导出 PLY 和 PGM |
| 读取板端 XYZ、导出一帧或录制连续点云 | `CxwlDepth_GetFramePointCloud`、`CxwlDepth_SavePointCloudPly` | QtViewer 点云面板 |
| 工作线程采集 | `CxwlDepth_WaitForEvent`、回调内复制、同线程关闭 | ThreadedCapture |
| 重连或切换采集模式 | `CxwlDepth_Reconnect`、`CxwlDepth_SetMode` | QuickStart `--reconnect`、QtViewer |
| 停采并彻底释放 | `CxwlDepth_Disconnect` 或 `CxwlDepth_Close` 返回 BUSY 时派发并重试 | SampleSupport.h |
| 修复载荷／故障恢复 | `CxwlDepth_MaintainBoardFiles`、`CxwlDepth_RecoverDevice` | DeviceManagement repair／recover |
| 保存诊断 JSON | `CxwlDepth_GetStateAlloc`、`CxwlDepth_FreeJson` | C++ 辅助头；DeviceManagement |

### Viewer 窗口

深度图的「成像方案」提供「48×32 普通」和「48×32 高精度」。在自己的应用中，可调用 `CxwlDepth_Connect` 或 `CxwlDepth_SetMode` 选择 8×8、16×16 和 48×32 的任一精度档。

采集出帧后，在右侧点云工具栏点击「录制点云」并选择保存目录。录制前可独立勾选「同时录制深度」与「同时录制 RGB」，默认只保存点云。深度写入同编号的 `depth/frame-*.f32`，RGB 按相机帧率单独编号并写入 `rgb/frame-*.jpg`。勾选 RGB 后，`frames.csv` 记录各帧的来源时间和上位机接收时间。点击「停止录制并保存」，界面会显示已写入的帧数和目录。每帧保存为一个按接收顺序编号的 PLY 文件。录制中可以切档，文件头保留每帧的实际网格、档位和时间戳。停止采集或关闭窗口也会保存已录帧。写盘中断时，已完整写出的文件保存在带 `.partial` 后缀的目录中。

左上为径向深度，左下为独立 RGB 视频，右侧为 ToF 坐标系点云。点云左键旋转、中键平移、滚轮缩放；“重置”恢复视角。点状／网格和固定／动态／直方图色标可以独立设置。点云输入角度与视频显示旋转分开保存，改变显示角度不会重新标定设备。

状态栏的「复制诊断」会将 SDK 版本、ABI、设备 ID、连接状态及最近一次采集错误复制为 JSON。

下图由相同 Viewer 控件离线渲染，深度为合成演示，视频区无相机输入；用于说明窗口操作，不是实机拍摄或精度证据。

![Viewer 点状显示](sdk/images/viewer-points.png)

![Viewer 网格显示](sdk/images/viewer-mesh.png)

## 构建示例与运行部署

在包根目录查看 `README.md`，按应用是否采集和显示选择运行依赖。
### 系统要求

运行预编译 Viewer 和示例需要 Windows x64。首次安装驱动和配置 USB 网络可能需要管理员权限，已配置的设备可用普通用户运行。

使用直连 USB 数据线与稳定供电。相机 RNDIS 网卡需要 IPv4 地址，并允许访问 TCP 8943。应用接收 RGB8 解码结果与米制深度。部署文件字节数见 SDK/runtime-components.json。

### 包目录

| 目录 | 用途 |
|---|---|
| SDK/include | DepthSdk.h、DepthSdkVersion.h；可选 C++ 辅助头 DepthSdk.hpp |
| SDK/lib | CxwlDepthSdk.lib，DLL 导入库 |
| SDK/bin | SDK、Qt／FFmpeg／MSVC 运行依赖与 USB 安全通信插件 |
| SDK/cmake | 版本化 find_package 和导入目标 CXWL::DepthSdk |
| Example/c、Example/cpp、Example/common | C/C++ 示例及共享诊断函数 |
| StartCapture.cmd | 启动所选版本的双流或三流示例 |
| Example/cpp/RgbdOverlay | 独立配准示例及两份标定参数 JSON |
| Example/bin | 可直接双击的启动器，共用 SDK/bin |
| Doc | HTML、Markdown、PDF 三种格式的开发手册 |
| Script | USB 网卡配置、文件完整性核对和部署清单生成 |
| Licenses | 第三方许可、构建配置和来源材料 |

### C 与 C++

以下命令在包根目录执行，默认无需 Qt 开发环境：

```powershell
cmake -S Example -B ../cxwl-build -G "Visual Studio 17 2022" -A x64
cmake --build ../cxwl-build --config Release
../cxwl-build/bin/STANDARD/Release/CxwlDepthQuickStart.exe
```

MSVC 项目必须使用 UTF-8 源码选项；CMake 导入目标自动传递 /utf-8。C 使用 DepthSdk.h；C++ 可直接用同一接口或 DepthSdk.hpp，不需要另一套 DLL。CMake 3.21+ 的部署脚本逐文件 copy_if_different，避免反复重写未变运行库。

控制台示例输出到 `bin/STANDARD/Release`，IMU 适配版另含 C 与 C++ 三流示例。将构建目录放在包外以保持原始目录结构。

### 独立配准示例

配准示例可单独构建。在 CMake 配置中传入 `-DCXWL_BUILD_RGBD_OVERLAY=ON` 和 `-DCMAKE_PREFIX_PATH=Qt安装路径`。Windows 可执行文件位于 `bin/FULL/Release`。运行方式见 [深度与彩色配准](#用内参和外参将-tof-深度配准到彩色图) 。

### QtViewer

客户包包含预编译的 `Example/bin/CxwlDepthViewer.exe`。完整 Viewer 源码随开发仓库维护。运行 Viewer 可查看 RGB、深度和同帧点云，提供两档 48×32 模式。关闭 Viewer 后再运行其他采集程序。

### 集成应用

```cmake
cmake_minimum_required(VERSION 3.21)
project(MyCameraApp LANGUAGES CXX)
find_package(CxwlDepthSdk 3.0 CONFIG REQUIRED)
add_executable(MyCameraApp main.cpp)
target_link_libraries(MyCameraApp PRIVATE CXWL::DepthSdk)
cxwl_deploy_runtime(MyCameraApp PROFILE STANDARD)
```

配置时将 CxwlDepthSdk_DIR 指向包内 SDK/cmake。仅 C 项目将 LANGUAGES 改为 C。不要只复制 SDK DLL；视频解码依赖 FFmpeg，即使客户界面不用 Qt 也需要 SDK 内部运行依赖。



### 完整性

在包根目录运行 `./Script/verify-sdk.ps1 -Strict`，核对清单中的 SHA-256 和额外文件。

### 分层部署与安装

| PROFILE | 包含 | 可用范围 |
|---|---|---|
| MINIMAL | SDK、Qt Core/Gui/Network 及基础依赖、许可证 | 版本／能力查询、已有 XYZ 的 PLY 导出、离线档案操作 |
| STANDARD（默认） | MINIMAL + FFmpeg 和 USB 安全通信 | 完整 C/C++ 深度与 RGB 采集、USB 登记 |
| FULL | STANDARD + Widgets、Svg、界面插件与资源 | 需要交付 Qt Viewer 界面的应用 |

`SDK/runtime-components.json` 列出每个部署档位的文件及字节数。用 Python 3.10+ 在包根目录运行 `python Script/generate_runtime_components.py --check` 复核 JSON 和 CMake 清单，无需写入包。在用于开发的副本中运行同一命令并省略 `--check` 可重新生成两份文件。FULL 提供 Viewer 需用的运行依赖。Example/bin 的启动器将参数、工作目录和退出码传给 SDK/bin 中的实际示例。

~~~cmake
cxwl_deploy_runtime(MyCameraApp PROFILE STANDARD)
install(TARGETS MyCameraApp RUNTIME DESTINATION bin)
cxwl_install_runtime(PROFILE STANDARD DESTINATION bin)
~~~

已有 Qt 的宿主可用 `cxwl_deploy_runtime(MyCameraApp PROFILE STANDARD DESTINATION cxwl-runtime)` 将文件复制到可执行文件旁的子目录。直接导入 DLL 的应用在进入 main 前已启动加载，须在启动前配置搜索路径。需要隔离不同版本的同名 Qt DLL 时，在独立进程中运行 SDK；仅改变复制目录无法隔离同一进程中已加载的 Qt。

部署使用 CMake 3.21 的 `file(COPY_FILE ... ONLY_IF_DIFFERENT)` 在单一进程内复制清单中有变化的文件，不删除应用目录中的其他文件。缩小档位时使用新的输出目录，避免旧文件残留。离线查询与 XYZ 保存选择 MINIMAL，深度／视频采集选择 STANDARD，需要 Viewer 界面依赖时选择 FULL。交付包提供 Release 动态运行库，Debug 客户通过同一 C ABI 调用，分配型 JSON 统一用 SDK 释放。

SDK 自带安装工程和 install(EXPORT)，安装后的 find_package 与直接使用解压包保持同一目标。以下命令在包根目录执行：

~~~powershell
$prefix = [IO.Path]::GetFullPath("$PWD/../cxwl-sdk-install")
cmake -S SDK -B ../cxwl-sdk-build -G "Visual Studio 17 2022" -A x64 -DCXWL_RUNTIME_PROFILE=STANDARD
cmake --install ../cxwl-sdk-build --config Release --prefix "$prefix"
~~~

配置应用工程时，可将 `CMAKE_PREFIX_PATH` 指向安装目录 `$prefix`，也可将 `CxwlDepthSdk_DIR` 指向其下的 `share/CxwlDepthSdk`。安装目录可整体搬移，部署时可选择已安装的运行时档位或更小档位。

Integration 目录提供 vcpkg overlay 与 Conan 2 本地配方；均读取本包 SDK，校验版本，复用上述安装规则，不下载相机私有源码。操作步骤见 Integration/README.md。

## USB 接入与相机登记

使用 USB 数据线接入一台配套的 CXWL Depth Camera。固定地址版镜像在相机 USB 网卡上仅配置 `172.32.0.93/16`，USB 重新枚举后沿用该地址。上位机的相机 USB 网卡使用同网段内另一个地址，例如 `172.32.0.100/16`。Windows 在设备管理器中确认 RNDIS 网卡已启用。首次需要配置网卡时，在 SDK 包根目录的管理员 PowerShell 中运行以下命令。

```powershell
.\Script\configure_cxwl_depth_camera_usb.ps1 -Serial (Read-Host '机身上的 16 位 USB 序号')
```

Linux 使用随包的 `sudo sh Script/cxwl-usb-network configure "$serial"`，其中 `serial` 为机身上的 16 位 USB 序号。网卡就绪后，在 Windows Viewer 的设备管理窗口选择 USB 一键连接，或在 C 程序中调用 `CxwlDepth_Connect`。

### CX101 客户版按整机号连接（开发预览）

以下步骤需要支持 CX3 的客户固件、已签发的设备身份及内置相应设备公有信任根的 SDK。普通构建缺少信任根时，设备核验会失败。旧版镜像继续按后文的 CX2 流程接入。

eMRGBD-105 标准装对应设备声明中的型号代码 `EMRGBD-105` 和主机料号 `EMRGBD-105-STD`。两项必须与设备证书和本次读回一致。不能以外观相同、USB 序号相同或其他型号的证书代替。既有 CX101 设备沿用其原型号和配置。

1. 在操作系统中确认 USB 网卡已就绪。配置脚本仍使用 USB 枚举的 16 位硬件序号。它与机身及包装上的 12 位整机 S/N 分开保存。
2. 在所有者线程创建空闲的设备管理器，调用 `CxwlDepth_ListAttachedDevicesAlloc`。在 `devices` 中只选择 `verified`、`selectable` 均为真的条目。核对 `public_sn`、`model`、`part_no`、`usb_serial` 和当前端口，保存同一快照的 `scan_id`。复制所需值后调用 `CxwlDepth_FreeJson`。
3. 将同一个管理器、整机号、`scan_id` 和所需模式传入 `CxwlDepth_ConnectByProductSn`。输入接受 12 位大写字符或用短横线分成三组四位。字母排除 I、O，数字为 2 至 9。SDK 会再次核对身份和网卡。占用、重号、启动变化或扫描失效时，应核对实物后重新扫描。
4. 请求被受理后，用 `CxwlDepth_GetProductInfoAlloc` 获取已核验的整机号、绑定版本、能力、配置摘要、RGB 摘要及来源。继续轮询会话并等待实际出帧。回调中的图像和点云只在本次回调内可用。结束时先完成停采与 `CxwlDepth_Disconnect`，收到 OK 后再释放管理器。

设备管理示例 `CxwlDepthDeviceManagement attached` 做只读扫描，`CxwlDepthDeviceManagement connect-sn <整机号>` 连接并等待双流。C++ 示例 `CxwlDepthCppQuickStart <整机号>` 读取深度和同帧点云。带尖括号的内容需替换为实物标签。CX3 不占用原有板端主机名额，操作也不向旧登记库追加记录。

| 扫描状态 | 含义与操作 |
| --- | --- |
| `ready` | 已核验且空闲，再核对标签与能力 |
| `in_use` | 相机正被占用，先由现有会话释放 |
| `conflict` | 序号冲突，逐台接入核对，暂停写入 |
| `unverified` | 网卡、协议或证书核验失败，检查配套版本与物理连接 |
| `legacy_cx2` | 当前接口为 CX2，按旧流程核对，无法据此推算整机号 |

#### 实读正在运行的固件

在管理器所有者线程先调用 `CxwlDepth_ListAttachedDevicesAlloc`，核对唯一、可选的整机号和当次 `scan_id`。调用 `CxwlDepth_QueryFirmwareAlloc` 后记得用 `CxwlDepth_FreeJson` 释放返回的 JSON。只读查询不会登记主机、开始采集、修改参数或登录维修服务。查询成功后同一轮扫描仍可用于连接。

| 调用 | 访问范围 | 结果 |
| --- | --- | --- |
| `flags = 0` | 重新核对 USB 相机服务及其证书 | `service_version` 是实读版本，`image_build` 为 null，`build_verified` 为 false |
| `flags = CXWL_DEPTH_FIRMWARE_REQUIRE_BUILD` | 另行核对支持该功能的 USB 维修服务 | 只有证书、整机号、修订、硬件号与启动标识全部一致才返回构建号和 `build_verified = true` |

`service_version` 可随服务更新而变化。镜像构建号来自当前系统，不能据此推断整板文件的 SHA-256、上次升级是否验收通过或相机是否符合交付条件。缺少版本、设备尚未完成设置或维修端不可用时，严格查询会失败。请重新扫描，避免沿用上一次查询值。正常采集和仅查服务版本均不连接维修端口。

```text
CxwlDepthDeviceManagement firmware-sn <SN>
CxwlDepthDeviceManagement build-sn <SN>
CxwlDepthCppQuickStart --firmware <SN>
CxwlDepthCppQuickStart --build <SN>
```

C++ 可用 `cxwl::query_firmware(manager, sn, scanId)`，第 4 个参数可传 `CXWL_DEPTH_FIRMWARE_REQUIRE_BUILD`。示例须使用附带该扩展的动态库。此前发布的 ABI v3 库没有此新符号。

#### 采集示例按整机号选机

先用 `CxwlDepthDeviceManagement attached` 查找设备，核对机身与扫描结果的 12 位整机号。将下列命令中的 `SN` 替换为实物号码。Windows 下在各示例运行目录中执行，PowerShell 可在程序名前加 `.\`。Linux 使用相应平台的可执行文件。

```text
CxwlDepthDeviceManagement connect-sn SN
CxwlDepthQuickStart board --reconnect --sn SN
CxwlDepthQuickStart high --sn SN
CxwlDepthCppQuickStart --sn SN
CxwlDepthQuality --sn SN
CxwlDepthPointCloud --sn SN -Out .
CxwlDepthThreadedCapture --sn SN
CxwlDepthRgbdOverlay --sn SN --save overlay.png
```

点云和叠加示例会写入文件，请使用可写的空目录。叠加示例需要适配的配准参数，默认示例图不能用作逐台标定结果。每次按号连接都会重新扫描，检查证书和本次持钥证明。找不到、冲突或验签失败时停止，不会切换到其他相机。C++ 快速示例仍接受单个位置参数。其余采集示例省略 `--sn` 时沿用原有 CX2 用法。离线自检不连接设备。

#### 客户维护与双绿校正

停采并完成断开后重新扫描。对具有 `maintenance` 能力的条目，使用本轮的 `device_id` 调用 `CxwlDepth_MaintainBoardFiles` 或 `CxwlDepth_RecoverDevice`。客户固件只执行预设的修复与恢复动作。完成后重新扫描并核对状态。故障恢复不包含整板刷机。

双绿写入要求 `dual_green` 为真。确认机身标签、稳定供电及用户选择后，调用 `CxwlDepth_ApplyDualGreen`。测量前将均匀照明的平整白板充满画面。使用 `CXWL_DEPTH_RGB_MEASURE` 执行本机测量，或使用 `CXWL_DEPTH_RGB_RESTORE_FACTORY` 恢复该机出厂版。设备管理示例分别使用 `calibrate-sn <整机号>`、`restore-sn <整机号>`，二者都会更改相机上的生效参数。

C++ 接口使用 `cxwl::attached_devices(manager.get())` 读取快照。应用解析并核对快照后，在原线程调用 `cxwl::apply_dual_green(manager.get(), sn, scan_id, operation)`。C 和 C++ 都需要继续调用 `CxwlDepth_PollDeviceManager`。从 `CxwlDepth_GetDeviceManagerStateAlloc` 或 `cxwl::manager_state(manager.get())` 获取 `maintenance`。核对 `kind=dual_green`、`state=ready`、`rgb_lsc.verified=true`、`rgb_lsc.trial_loaded=true` 以及预期的 `source`。若回执丢失，重新扫描核对摘要后再决定如何处理，禁止自动重发写入。

### CX2 核对相机与登记

SDK 根据 USB 枚举序号、物理网卡和相机首次启动时生成的设备实例标识核对实物。每个上位机系统用户首次登记时自动生成独立密钥，板端登记其公钥。Windows 私钥保存在当前用户的凭据管理器，Linux 私钥保存在当前用户专用的 `usb-host-authorizations` 目录。分发镜像和 SDK 不包含这些私钥。

更换相机时先核对实物，再在设备管理中确认登记。API 客户端使用 `CxwlDepth_ScanUsb` 发起检查，等待管理器空闲，通过 `CxwlDepth_GetManagerStatus` 获取非零 `usb_check_id`，再将它传给 `CxwlDepth_ConnectWithOptions`。检查和连接须使用同一管理器。停止会话或修改登记库后，原检查 ID 失效，状态查询返回 0。设备在两步之间拔插或重启时也须重新扫描。使用旧 ID 收到 `CXWL_DEPTH_DEVICE_NOT_FOUND` 时，重新检查并明确指定新目标。

### 传输安全与迁移

相机直接接入受控上位机的 USB 数据口。SDK 将 CX2 控制和媒体连接绑定到该 USB 网卡，访问 `172.32.0.93:8943`。控制请求使用一次性挑战签名，板端核验已登记的主机公钥、操作权限和采集所有权。控制回执、RGB 和深度数据以明文 TCP 传输。设备识别依赖 USB 直连和标识核对，适用范围为受控的物理链路。工厂包签名使用独立的固件签名密钥。

部分整板镜像预装 `1.0.0-preview.3-usb-direct`。它与 `1.0.0-preview.2-usb-direct` 使用同一个 CX2 协议，已有 USB 直连 SDK 可连接这两版服务。历史 `1.0.0-preview.1` 证书版使用原配 SDK。

换用直连版或给同一台相机全擦后，在 Viewer 选择 USB 连接，或使用 SDK 的 `CXWL_DEPTH_CONNECT_PREPARE`。SDK 核对 USB 网卡和机身序号，再按新实例登记。相机名称和本地配置会沿用，重新登记完成后按列表返回的设备 ID 连接。`CXWL_DEPTH_CONNECT_SAVED_ONLY` 适用于已完成登记的实例。维护和校正权限按新主机登记标识重新授予。

### 可选的多机选机

两台相机可同时保持 USB 连接，每台仍使用 `172.32.0.93`。按各自的 USB 序号配置对应主机网卡，主机地址分别使用同网段内未占用的地址。首次登记时，在当前 PowerShell 窗口用 `$env:CXWL_DEPTH_USB_SERIAL = Read-Host '目标相机的 16 位机身序号'` 指定实物，用 DeviceManagement 的 `scan` 核对目标，再运行 `connect-usb`。依次登记两台，记录每台双流就绪时输出的 SDK 设备 ID。登记结束后在该窗口运行 `Remove-Item Env:CXWL_DEPTH_USB_SERIAL`。

已登记设备可从 `CxwlDepth_ListSavedDevicesAlloc` 的 `id` 字段选取，每个采集进程将自己的 ID 传给 `CxwlDepthConnectOptions.device_id_utf8`，同时选择 `CXWL_DEPTH_TARGET_SAVED` 和 `CXWL_DEPTH_CONNECT_SAVED_ONLY`。单进程每次采集一台，同时采集两台需要两个进程，各自使用不同的 ID。包内设备管理示例的 `connect-saved ID` 演示了这一流程。

### 检查连接

1. 确认相机 USB 网卡已启用，并配置了可访问 `172.32.0.93` 的同网段 IPv4 地址。
2. 确认该网卡允许连接相机的 TCP 8943。在设备管理中再次扫描。
3. 出现固件不匹配提示时，核对 SDK 与相机服务的配套版本。
4. 若报告设备实例变化，核对机身序号及刷机记录，通过 USB 连接完成重新登记。

使用 Windows 设备管理器查看 USB 接口和 RNDIS 驱动状态。可在 PowerShell 运行 `Get-NetIPAddress -AddressFamily IPv4` 核对相机网卡的 IP 地址。

### 维护与标定

普通登记主机可以使用 `CxwlDepth_Reconnect` 恢复采集。设备管理器的 `CxwlDepth_RecoverDevice` 用于清理故障锁、恢复板端运行文件，需要维护授权。

设备登记完成后，从 `CxwlDepth_GetDeviceManagerStateAlloc` 返回的 `usb.host_authorization_id` 读取主机授权标识。每台相机与每个上位机系统用户分别登记。

停止并释放采集会话，再使用设备管理中的维护功能，或启动独立工具 CxwlRgbCalibration.exe 进行 RGB 校正。preview.3 及更早的 USB 直连服务按主机身份核对操作权限。权限不足时联系设备管理员，并提供设备序号及主机授权标识。

preview.4 设备级工位可以在相机上分别开通维护权和 RGB 双绿校正权。开通记录绑定硬件序号和当前相机实例。换电脑后完成正常的 USB 登记即可使用已开通项。早先授予具体主机的权限仍按原登记身份识别，整板全擦后由工位重新开通设备级权限。

成功的 RGB 标定可从校正状态、实际 ISP 试载回执及 IQ 摘要复核。

## Windows 独立 RGB 校正工具

在解决方案中构建 CxwlRgbCalibration。运行 CxwlRgbCalibration.exe，按 USB 序列号选择已登记相机，点击“查看校正状态”。工具使用 SDK 的 USB 网卡核对和本机主机授权。使用单独设备档案时点击“选择设备档案”，也可以传入 --device-store 路径。

需要重新标定时，先停止所选相机的采集，让均匀照明的平整白板充满画面。点击“采集并写入校正”，核对序列号后确认。工具采集 21 帧，计算双绿网格、试加载并核验板端写入结果。结果会区分已写入、现有校正有效、样本不足和设备错误。日常采集由板端 ISP 使用已经部署的校正。

只读查询可使用以下命令。

```powershell
./CxwlRgbCalibration.exe --check --serial <USB序列号>
```
