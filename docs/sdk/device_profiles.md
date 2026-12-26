@page sdk_device_profiles 设备能力与 ToF 安装角度

同一套 SDK 可连接不同装配的相机。先按设备身份选机，再按设备支持的流组合启动。安装方向、是否启用 IMU 和显示角度分别设置。

## 选择配置

| 相机 | 安装角度 | 开流选择 |
|---|---|---|
| RV1103，RGB 与单 ToF，同向安装 | 0° | `tof_index = 0`，`CXWL_MOTION_OFF` |
| RV1103，RGB 与单 ToF，旋转安装 | 90° | `tof_index = 0`，`CXWL_MOTION_OFF` |
| RV1103，RGB、单 ToF 与 IMU | 依该台实际装配确定 | 默认双流。需要六轴数据时，检查所选档位的 `imu_modes`，再请求 `CXWL_MOTION_IMU` |
| 方向尚未确认 | 未知（-1） | 可采集原生深度、质量图和 XYZ。暂不使用带方向假设的投影 |

角度描述 **ToF 相对 RGB 的物理安装方向**。按原生 ToF 网格到右手 RGB 光学平面的方向约定，0° 时 ToF 的 +X 轴大致指向 RGB 的 +X，90° 时指向 RGB 的 +Y（图像平面向下，顺时针）。输出 RGB 的镜像、整机安装旋转和 Viewer 的用户显示设置均单独处理。若装配实际是反方向的 90°，请保持未知并核对外参。

## 首次设置及读回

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

## 开发接入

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

## 数据和配准

深度帧元数据中的 `tof_index`、`tof_mount_degrees` 和 `tof_mount_source` 记录本次采集的来源和方向。SDK 保留原生行列、径向距离、SNR、有效位和板端同帧 XYZ。拼接或投影必须使用对应装配、镜头和工作分辨率的实测标定。不要将显示旋转重复施加到 XYZ，也不要把 ToF 角度用于旋转 IMU 轴。

当前只提供 ToF 索引 0。RV1126、RV1103B 及第二路 ToF 为扩展预留，当前版本没有这些平台的采集支持。请求未实现的来源会返回 `CXWL_DEPTH_UNAVAILABLE`。
