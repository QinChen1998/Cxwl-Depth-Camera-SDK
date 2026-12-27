# 项目结构

| 位置 | 用途 |
|---|---|
| `sdk/`、`sdk/examples/` | ABI v3、C++17 封装与客户示例 |
| `sdk/bindings/` | Python、ROS 2 和 C# 工程。Python 与 C# 按 ABI v3 调用原生库，ROS 2 直接链接 CMake 目标 |
| `sdk/windows/` | 共享 USB 直连协议、会话和媒体通道，另含 Windows 的 RNDIS 和主机签名实现 |
| `sdk/linux/` | Linux USB/RNDIS 接口识别、出接口绑定及用户主机授权存储 |
| `demo/`、`sensors/` | Viewer、点云录制、采集控制与显示 |
| `tools/rgb_calibration/` | 已登记相机的独立 RGB 校正程序与估计算法 |
| `tools/rv_capture/`、`tools/rv_photon/` | 采集协议、原生网格与传感器数据类型 |
| `private_build/windows-device-service/` | 本地 RV1103 服务、固定板端运行输入、工厂配置与验收工具 |
| `tools/sdk_package/` | 客户 SDK 暂存、部署与示例构建模板 |
| `tools/sdk_extensions.py` | 按版别组装接入工程、生成离线 wheel 并核对内容 |
| `tools/linux/` | Linux CMake/pkg-config 接入、两架构运行库暂存、验证、交付及 USB 网络配置 |

六个公开档位 1–6 对应板端 24、25、30、31、32、33。相机通过 HELLO 报告支持档位，START 返回采集代次与 F6 标定回执。读取帧时使用实际图像尺寸和行跨度。

## 产品配置与扩展

各产品维护同一份 ABI、选机和会话代码。客户端按操作系统与架构构建，按已核验的设备能力选择流。装配变更只影响单台方向与配套标定，增加 IMU 不改变深度档位和 ToF 坐标。示例不按型号、料号或序列号前缀分支。

基础版和 IMU 适配版使用同一套封装源码。`tools/sdk_extensions.py` 中的 `COMMON` 声明公共文件，`EXTRAS` 只列各版增量。新版本先定义硬件能力和专用示例，再在 `tools/customer_sdk.py` 及汇总脚本中登记版别、文件和验收条件。封装、配置与示例从清单写入 `Example`，不从已交付的文件夹反向复制。`sdk/product.json` 记录产品版本，更新后运行 `tools/generate_sdk_version.ps1` 并重建手册。

深度回调保持径向距离 R。`CxwlDepth_CopyDepthImage` 与 `cxwl::depth_image` 只在读取时选择 R 或同帧板端 XYZ 中的 Z。Viewer 保留同帧副本，预览切换不改变录制输入。托管语言在回调内复制所需平面，队列按采集代次清空。ROS 2 节点在原生坐标下发布，`depth/image` 固定为 Z，`tof/radial_m` 固定为 R。没有同帧 XYZ 时跳过相应输出。

| 位置 | 维护内容 |
|---|---|
| `sdk/DeviceProfiles.h` | 从 HELLO 的 `modes`、可选 `imu_protocol` 和 `device_profile` 得到平台、传感器数量、可用档位以及设备声明的安装角度。位图统一从 `sensors/RvImagingSchemes.h` 转换。 |
| `sdk/TofMountStore.h` | 已核对的 USB 序列号与设备身份共同确定本地设置。CX2 使用服务实例，CX3 使用证书指纹。设置单独原子写入，不改变原登记库、整机旋转、信任根或板端。 |
| `sdk/DepthSdk.cpp`、`sdk/windows/DeviceService.cpp` | 配置前验证组合，实际开流时重新核验。设备声明优先，本机设置其次，缺失时为未知。固定本代次的能力快照，防止采集中途方向变化。 |
| `sensors/RvSessionController.cpp` | 深度帧携带 `tof_index`、`tof_mount_degrees` 和 `tof_mount_source`。方向只参与预览和标定匹配。原生样本及板端点云顺序不变。 |

以下是可选协议的示意。当前主机兼容缺少整个 `device_profile` 的旧服务。此时主控为未声明，按既有单源协议检查可用档位，不推断方向。设备只要支持 `imu_protocol = 1` 就能按兼容档位报告 IMU。配置中的 `imu_modes` 只能缩小该集合，编号使用板端模式。没有方向信息时省略 `tof_mount_degrees`。设备明确声明尚不支持的平台、版本或来源数时拒绝开流。

```json
{
  "modes": [24, 25, 30, 31, 32, 33],
  "imu_protocol": 1,
  "device_profile": {
    "schema": 1,
    "soc": "RV1103",
    "rgb_count": 1,
    "tof_count": 1,
    "tof_mount_degrees": 90,
    "imu_modes": [24, 25]
  }
}
```

后续支持 RV1126 时，在设备协议适配层验证身份、视频格式、原生网格、六轴时钟和停采回执，再开放对应平台。RV1103B 双 ToF 需要协议中明确每路来源、时间戳、独立标定与帧序号，按来源隔离队列、XYZ 与回调。当前 `tof_index` 只接受 0，不能把第二路映射到索引 0。扩展公开数据结构时使用新的带 `size` 的结构或新入口，保留 ABI v3 的旧帧布局和单进程单会话语义。

板端 USB 网卡初始化配置 `172.32.0.93/16`，重新枚举后沿用该地址。控制和媒体复用相机 USB 网卡上的 TCP 8943 端口。

## CX101 客户流程（开发预览）

`DepthSdk.cpp` 枚举已配置的物理端点。CX3 通过 `sdk/windows/ProductIdentity.h` 在 Windows 与 Linux 上验证 TLS 1.3、设备证书及设备声明。扫描和启动之间复查身份、配置与启动代次。每次会话只使用临时凭证，断开后清除临时选机结果，旧登记库和 USB 序号字段保持原义。多条记录冲突时不自动选择。只有明确的执行前忙状态允许有限重试。

正式构建要在编译时指定已审核的设备公有 CA 头文件。CMake 参数为 `CX101_DEVICE_ROOT_HEADER`，MSBuild 属性为 `Cx101DeviceRootHeader`。其中只能放一个表示公有 CA PEM 的 C++ 字符串字面量。普通构建缺失信任根时拒绝 CX3。测试用 `CX101_TRANSPORT_TEST` 构建仅允许回环地址，禁止与正式根混用，禁止交付。产品号和 USB 号均不能单独证明授权。

双绿操作由 `CustomerCalibration.h` 与配套固件协作完成。板端从传感器采集、试载、校验并切换本机参数。SDK 不向客户开放任意文件写入。按整机号接入的流程与示例见 [USB 接入](sdk/usb.md)。

## CX2 历史设备

每次连接先收到板端序号、启动 ID、设备实例标识及一次性随机数。SDK 核对物理网卡与这些标识，使用当前主机的 P-256 密钥为握手前导和完整请求签名。`PAIR` 请求发送主机公钥并证明持有私钥。后续请求引用该公钥的 SHA-256，服务验签后检查操作权限。媒体需要当前主机持有对应采集代次和授权令牌。TCP 上传输的控制回执和媒体内容使用明文。

preview.4 的工位可以对相机分别开通维护和 RGB 双绿校正。板端按硬件序号和当前实例读取两项开通记录，已完成 USB 登记并通过请求验签的主机可使用对应操作。旧版的按主机授权记录仍用于对应登记身份。

## 可选 IMU 通道

设备服务的 HELLO 能力决定该设备是否支持独立 IMU。默认按既有 START 发起采集。显式开启时使用 START2 并检查 IMU 协议回执，DATA IMU 必须复用同设备、引导 ID、主机登记、采集代次和媒体授权。协议版本 1 每批 432 字节，包含 24 条六轴记录。RGB、深度和板端点云路径保持原样。

RvSessionController 负责代次切换及错误回收。RvImuStream 在独立线程接收和解码，队列容量、单次派发时间和批数均有上限。RvImuDecoder 检查序号、计数器、数据长度及失连续标志。RvImuClock 沿用 RV1103 中间件 1.3.3 的 47 个锚点和相邻时间检查。看见下一批后才派发上一批。停采先终止接收和回调，再等待板端释放回执。

### RGB、ToF 和 IMU 三路同步

同步采集单独检查 HELLO 的 `sync_protocol=1`，沿用 START2、采集归属和停采回执。`CXWL_MOTION_SYNC` 请求 `phase SYN1`。`CXWL_MOTION_SYNC_RGB30` 要求 `sync_rgb_hz` 包含 30，请求 `phase30 SYN1`，并核对回执的 `rgb_hz`。缺少帧率字段的早期 SYN1 服务只接受 15 Hz。旧服务、没有 IMU 的相机或不支持的档位明确返回不可用。原有 START 和 START2 IMU1 保持原时序。

服务在板端控制 ToF 和 RGB 相位，保留完整 FIFO，按板端单调时钟计算积分中心与六轴样本时刻。SYN1 通道传输原始批次、未锁定记录和已匹配组，保留板端距离、有效位、SNR 及 XYZ。H265 通道传输带源时间与帧号的彩色画面。两个通道均使用当前采集凭据。板端构建材料按分发边界单独维护。

`RvSyncProtocol` 检查档位、长度、帧时刻、时间上界及点云。`RvSyncReader` 对照原始批次的代次、样本号、计数和六轴原值，再按视频源时间及序号取图。等待解码和待派发组分别限制容量。锁定后才向应用报告采集中。所有者线程按组回调，限频仅作用于独立 IMU 批次。ROS 2 节点接收完整批次，再按板端时间选样一次，保留发布前后的计数。

同步采集要求保存周期为 66 毫秒。仅在彩色 30 Hz 且测距为 8×8、16×16 时，本次采集改用 67 毫秒周期，避免测距频率超过彩色频率的一半。保留主积分计数及阈值，按驱动实际读回填写元数据。彩色 30 Hz 时以已核验的配对帧为起点，额外交付下一张连续彩色帧。发生拒绝或代次变化时，等待新的有效配对。队列满时优先舍弃中间帧，`host_dropped` 只累计丢弃的整组数。

ROS 2 节点在所有者线程复制 RGB，独立线程和有界队列负责发送彩色图。发布线程只持有自有像素及消息头，不能访问 SDK 句柄或回调视图。SDK 队列、彩色发布队列及 DDS 订阅端分别核对缺失。
