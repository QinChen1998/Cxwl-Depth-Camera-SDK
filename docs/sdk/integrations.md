@page sdk_integrations Python、ROS 2 和 C#

基础版和 IMU 适配版均提供下列工程。选择与主机架构对应的 SDK，先在包根目录按 `README.md` 连接相机，再用 `CxwlDepthDeviceManagement list` 查看已登记设备。以下命令中的 `ID` 取自该相机的 `id` 字段。每台相机同时只运行一个采集程序。

| 接入方式 | 目录 | 运行条件 |
|---|---|---|
| Python | `Example/python` | 64 位 Python 3.9 及以上、NumPy 1.21 及以上 |
| ROS 2 | `Example/ros2/cxwl_depth_camera` | C++17、ROS 2、colcon、CMake 和对应平台的 SDK |
| C# | `Example/csharp` | .NET 8 SDK 和对应架构的运行时 |

Windows 的运行目录为 `SDK/bin`，Linux 为 `SDK/lib`。保留目录内的动态库和插件，Linux 还需保留符号链接。原 C/C++ 应用可单独使用，无需安装上述依赖。以下示例默认关闭 IMU，启用前确认当前档位支持六轴数据。

## Python 采集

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

### 彩色图、点云与六轴数据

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

## ROS 2 节点

Windows x64 使用 ROS 2 Jazzy 和 VS 2022 x64 开发环境。Ubuntu 22.04 x86-64 和 ARM64 使用 ROS 2 Humble。准备 `rclcpp`、`sensor_msgs`、`std_msgs`、`rcl_interfaces`、`launch_ros` 与 `ament_cmake`。下列命令在包根目录执行，使用独立的构建目录。

### Windows x64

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

### Linux x86-64 和 ARM64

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

### 选机与输出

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

### 订阅、录制与回放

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

### 同机订阅与录制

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

## C# 采集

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
