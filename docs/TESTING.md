# 本地验证

## GitHub Actions

目标为 main 的 PR 和合并后的 main 提交运行 SDK 构建与离线验证。检查使用 GitHub 托管的 Windows Server 2022 x64、Ubuntu 22.04 x64 和 Ubuntu 22.04 ARM64 runner。PR 测试以与 main 合并后的代码为准，任务日志和保留七天的验证摘要可用于定位失败。

Windows 使用 VS 2022 和固定的 Qt/MSBuild 归档，构建解决方案并运行 ABI、桌面回归和从暂存目录构建的随包样例。Linux 在两个架构上分别从已校验的源码构建 Qt 和 FFmpeg，运行 CTest、SDK ABI、JSON 和样例验证。CI 暂存目录用于离线消费端测试。发布所需的 RV1103 实机验收仍按下文在对应架构执行。

## 统一 SDK 配置回归

- Windows 验证版运行 Viewer 离线测试，检查同一设备重开、换机、角度变更、清除和原生像素。Linux 的 `ctest` 中，`device_profiles` 覆盖六档位图、可选传感器、损坏或错绑的设置、设备声明优先、保留平台拒绝以及预览与标定方向。`imu_decoder` 覆盖原始六轴、时间预热、计数器异常和样本缺口。
- Windows、Linux 都运行 `tests/test_depth_sdk_abi.py`。检查停采选机、控制权、错误参数、离线保护、旧档案、IMU 结构、会话释放与同帧 XYZ。使用 `tests/test_sdk_json_contract.py` 核对旧 JSON 契约。
- `tests/test_device_profiles_loopback.py` 只接受独立的 `CX101_TRANSPORT_TEST` 库。测试使用 127.0.0.1、临时设备身份和临时档案，拒绝普通运行库。模拟 CX2 与 CX3 查询、六档开流、IMU 正常和错误回执、同代次及停采。测试数据与临时库放在验证目录，不能进入交付目录。

例如在 Linux x86-64 的独立测试构建中，向 CMake 传 `-DCMAKE_CXX_FLAGS=-DCX101_TRANSPORT_TEST`，不指定设备公有根，将测试运行库与示例暂存到独立目录。`tools` 目录中提供指向测试库和示例程序的符号链接。需要 Python 3.10 及以上和 `cryptography`。第二个参数可选，传入带 libx265 的 FFmpeg 可执行文件后，额外用纯色测试流验证 RGB 解码、C/C++ IMU 示例及配准图保存。合成的 0° 矩阵只用于回归。

```sh
mkdir "$tools"
ln -s "$stage/SDK/lib/libCxwlDepthSdk.so" "$stage"/Example/bin/* "$tools/"
LD_LIBRARY_PATH="$stage/SDK/lib:$stage/SDK/lib/cxwl" QT_PLUGIN_PATH="$stage/SDK/lib" \
  python3 -B tests/test_device_profiles_loopback.py "$tools" "$ffmpeg"
```

在此命令末尾加 `--validators` 可复用实机验收脚本处理合成数据，运行环境还需安装 NumPy 与 Pillow。测试使用临时身份和测试专用库，核对未知方向、错号和错误装配不会误开流，再分别运行 0° 双流和 90° 三流的六档采集、切档、重连、再启动和 PLY 导出。合成样本时钟仅验证脚本与协议，不代表实测采样率。

实机验收应记录主机架构、实际装配、固件、SDK 版本及采集代次。以下工作需要对应的相机。回环和模拟处理器的测试结果不能证明物理精度或实机可用性。

`tools/validate_sdk_live_outputs.py` 和 `tools/validate_sdk_motion.py` 可加 `--expected-tof-mount 0`、`--expected-tof-mount 90` 或 `--expected-tof-mount -1`。参数只核对现有方向，不写相机或本机设置。使用隔离档案路径时，须在同一路径下显式配置，或连同该档案专用的 `.mounts` 目录一起复制。脚本检查深度元数据和代次能力，并在每个档位和切换步骤记录结果。

两种脚本默认使用档案里的已选设备。使用支持按整机号核验的 SDK 和相机时，可以加 `--sn SN`，将 `SN` 替换为标签上的完整整机号。仍需通过 `--registry` 指定本机档案路径，允许指定未创建的文件。每次新建会话均重新扫描，设备不唯一、正在使用、身份未通过或方向不符时停止本次验收，不会切换到档案里的其他设备。`validate_sdk_motion.py` 的 `--legacy` 用于核验未声明 IMU 的服务，带 IMU 的服务使用 `--modes` 指定设备支持的 IMU 档位。

| 装配 | 验收要点 |
|---|---|
| RV1103 0°、90° | 各接一台核对实物，先确认未知，再单台配置并重开。六档分别查验深度、有效位、SNR 和同帧 XYZ，核对预览、悬停和落盘方向。两台交替接入，检查配置互不影响。 |
| RV1103 带 IMU | 同样核对实际角度。先按默认双流采集，再逐个启用声明可用的 IMU 档位，检查时钟、缺口、恢复、重新选机和停采。无 IMU 的机型应拒绝三流请求。 |
| 配准 | 使用各自实测的内外参、静止靶标、多个距离与视场位置，记录重投影误差。错误角度或未知装配下不得写出配准图。 |
| 预留平台 | RV1126、RV1103B 或第二个 ToF 在实现前必须明确拒绝，不得冒充已有单源。 |

## 深度取值与多语言接入

保留原回调和 ABI v3。用旧头文件、导入库及已发布的程序加载当前运行库，核对实际加载路径和版本、选机、RGB、径向距离、同帧点云与停采。旧程序只认默认档案时，核对档案是否指向接入的相机。不得为了运行示例改写用户的默认设备。

`tests/test_sdk_cpp_helpers.cpp` 检查缺测、行跨度、缓冲区容量、非法类型及无点云返回值。Viewer 离线用例检查同帧切换、保存和清空。按 [接入文档](sdk/integrations.md) 准备可选环境。下列离线检查在仓库根目录执行，不访问设备。

```sh
python3 -B tests/test_sdk_extensions.py
python3 -B tests/test_sdk_python.py
dotnet build sdk/bindings/csharp/Capture/Capture.csproj -c Release --artifacts-path "$work/managed"
dotnet build tests/managed/ManagedChecks.csproj -c Release --artifacts-path "$work/managed"
dotnet "$work/managed/bin/ManagedChecks/release/ManagedChecks.dll"
```

Windows 使用 `python` 及包内 `SDK/bin`，Linux 使用 `python3` 及 `SDK/lib`。在独立环境安装本包 wheel 和 NumPy。`registry` 使用隔离的登记档案，`id` 使用其中已选设备的公开 ID，`runtime` 指向对应架构的运行目录。实机按双流和三流分别执行，双流省略 `--imu`。切换六档时检查采集代次、质量图、R 与有序 XYZ 的长度、Z 与第三分量、样本时间、丢弃数和停采。数值一致性不能代替已知距离的平面标定。

```sh
python3 -B tools/validate_python_camera.py --runtime "$runtime" --registry "$registry" \
  --output "$work/python-imu" --imu
dotnet "$work/managed/bin/ManagedChecks/release/ManagedChecks.dll" "$runtime" "$registry" "$id" --imu
```

成品还要按用户手册中的默认命令验证登记路径。在已登记目标相机的测试用户环境中运行，先对照 C、Python、C# 的设备列表，再用同一 ID 采集。Python 验证命令省略 `--registry` 及其参数，C# 验证命令将 `"$registry"` 换成 `-`，ROS 2 验证命令同时省略 `--runtime` 和 `--registry` 及其参数。保留现有用户的默认登记。

加载 ROS 2 环境后，可单独运行消息转换检查。输入带行填充的深度、XYZ、有效位和六轴数据，检查输出布局、缺测、未标定相机信息及时间戳。

```sh
cmake -S tests/ros2 -B "$work/ros-checks" -DCMAKE_BUILD_TYPE=Release
cmake --build "$work/ros-checks" --config Release
ctest --test-dir "$work/ros-checks" -C Release --output-on-failure
```

实机加载节点工程环境，使用独立的 `ROS_DOMAIN_ID`。`node` 指向安装目录下的 `lib/cxwl_depth_camera/camera_node`，Windows 可执行文件带 `.exe` 后缀。订阅检查需要 `rclpy`、NumPy 和 `rosbag2_py`。分别指定 `z`、`radial` 与 `both`，复查话题名、缺测值、时钟、点云与深度同帧关系。`--bag` 对消息序列化后录制并读回比较。再按手册实际启动 launch、应用 YAML、录制并回放。

```sh
python3 -B tools/validate_ros2_camera.py --node "$node" --runtime "$runtime" --registry "$registry" \
  --id "$id" --output "$work/ros-imu" --mode 1 --depth-output both --imu --bag
```

`--imu-depth` 控制订阅端六轴样本队列长度，默认 512。高频 IMU 要分别统计已收到的时序消息中记录的原始样本数和发布数、批首序号是否连续，以及订阅端实际收到的 `imu/data_raw` 消息数。订阅端未收到某批时序消息时，不能从两者差值推断底层丢样数。短时队列积压与持续处理能力应分别评估。

开启 `--imu --require-continuous-imu` 后，依次省略 `--imu-max-hz`、设为 0、1000 和 333。分别核对默认 500 Hz、全部时间有效样本及指定的平均输出频率。每次单独指定输出目录，检查 `observed_imu_hz`、批首序号、主机队列缺口、发布数和实际接收数。不要用最短样本间隔或回调到达间隔推算平均频率。

在支持 SYN1 的相机上加 `--synchronized`，检查 `sync/timing` 中的源序号、三路时间跨度和时间上界。需要每组收齐时加 `--require-complete-sync`，并关闭彩色图限频。按同一 ROS 时间戳统计图像、点云与 `sync/imu` 的完整组数。分别记录锁定耗时、稳定期拒绝组数及接收端缺失。大幅面彩色图同时订阅时，可按接入说明用同机共享内存配置复测。对六档分别检查 XYZ 模长、原始序号、切档后的代次和停采回执。使用旧采集服务时，同步请求应返回不可用，原双流和 IMU 批次仍可采集。

分别测试默认同步、`--rgb-hz 15` 和 `--rgb-hz 30`。确认 15 Hz 的彩色帧均有配对。30 Hz 时验证连续配对的 RGB 序号相差 2，中间彩色图的 `color/timing` 第七项为 0，不计入同步组数。验收时同时核对彩色图总数、配对数、完整组数和中间帧数。普通和高精度模式各验证一次。30 Hz 同步下 8×8、16×16 应读回 67 毫秒，其余组合为 66 毫秒。重新开始 15 Hz 采集，检查周期恢复，确认没有沿用上次采集的配对序号。

在同一环境下分别按默认参数、`--color-max-fps 0` 和 `--no-color` 订阅，记录彩色话题频率、主机队列缺口与已知缺失数。加 `--imu --require-continuous-imu` 可检查观察窗口内批次标志、批首序号和消息总数。此项要求接收端的处理能力与发布速率匹配，未通过时保留 `summary.json` 和节点日志。

## CX101 客户设备联调（开发预览）

- 为 Windows x64、Linux x86-64 和 ARM64 分别核对 59 个导出、ABI v3、本地档案兼容与离线禁用检查。旧版已发布包的导出数量按各自版本验证。
- `tests/test_cx101_loopback.py` 是工位隔离夹具的 ABI 客户端。只能使用专门编译的回环库和一次性测试信任根。分别测试空档案、256 条旧档案、换机、过期扫描、重复使用、六档停采、受限维护与校正。测试材料留在受控工位，不随 SDK 分发。
- 正式联调需在已配置网卡、无旧档案的系统上使用已签发客户相机。先运行 `CxwlDepthDeviceManagement attached` 核对标签和能力，再按号连接并验收六档。实测多机、陌生系统、断电重连、维护和经明确授权的白场校正。另行检查工程版和历史 CX2 设备不能冒充已签发客户机。
- 严格区分合成输入或仿真、实机回执与物理精度。回环验证无法替代相机断电、恢复入口、实际帧或成像质量验收。

## 单机接入验收

每个平台接入一台 RV1103。相机 `usb0` 的 IPv4 地址应为 `172.32.0.93/16`，USB 重枚举后复核该地址。按机身序号配置主机 USB 网卡，在空档案下扫描、登记，取得 RGB 和深度，再停止采集并释放。发布验收继续用同一台相机执行下文的六档、切档和重连检查。两台相机的选机与并发采集为可选验证。

## Windows x64

构建环境见 [项目首页](../README.md)。每次验收选用新的输出目录。正常构建后，使用下列命令验证 ABI 并构建带测试入口的桌面程序。

```powershell
python -B tests/test_depth_sdk_abi.py --dll x64/Release/CxwlDepthSdk.dll --output x64/validation/abi
./tools/build_desktop.ps1 -Configuration Release -Validation
python -B tools/run_offline_tests.py --configuration Release --qt-root $env:CXWL_QT_ROOT --local-runtime --output x64/validation/desktop
```

实机使用独立的相机档案。验证首次接入时，从空档案用设备管理示例扫描并登记，再将 `$profilePath` 指向登记后的档案。依赖 Python、NumPy 和 Pillow。从当前目录运行以下命令。

```powershell
python -B tools/validate_sdk_live_outputs.py --development-runtime --runtime x64/Release --registry $profilePath --output x64/validation/camera --all-modes --transitions --seconds 2
```

实测检查视频、深度、同帧质量图、板端 XYZ、PLY 字节、六档切换和释放。校正工具可用 `--check --serial <序列号> --device-store <档案>` 只读查询。可选双机检查在两个独立进程中分别选择各自登记的相机。

配准示例的离线基准为原生 ToF 点 `(0, 0, 1) m` 投到 RGB 像素 `(1256.623857, 687.355004)`。Windows、Linux x64 和 ARM64 分别运行其随包二进制，用 `--save` 实测 2304×1296 PNG、有效投影点数和退出码。Linux 的 `validate_live.sh` 将点数及样例二进制 SHA-256 写入 `samples.json`。

## Linux x86-64 与 ARM64

按 [Linux 接入说明](DEPTH_SDK_LINUX.md) 为两架构分别构建并安装一份待验运行目录。`ctest` 检查 C++ 封装与 Linux 主机授权文件的重开、权限和符号链接拒绝。`board_stream_freshness` 使用本地 TCP 回包验证深度迟到后的取帧顺序，检查重复帧不会再次触发回调、倒退的序号或时间戳会触发错误。使用对应架构的 Ubuntu 22.04 用户空间运行以下命令。离线入口需要 Python 3、支持 Draft 2020-12 的 jsonschema、C/C++ 编译器、CMake、pkg-config 和 binutils。CI 在独立 Python 环境中使用 jsonschema 4.26.0。

```bash
ctest --test-dir "$build" --output-on-failure
python3 -B tools/linux/validate_offline.py --arch x64 --stage "$stage" --output "$work/offline"
```

ARM64 将 `--arch` 改为 `arm64`。离线验收校验 ELF 架构、依赖与导出，重建随包样例，并实际运行 SDK 自检、ABI v3、JSON、C99/C11 pkg-config 客户端及离线禁用 USB 扫描检查。

在对应架构的 Linux 系统接入已授权 RV1103，按确认的 16 位小写 USB 序号导出 `CXWL_DEPTH_USB_SERIAL`，配置相机网卡。实机使用隔离登记与授权目录，需要 Python 3、NumPy 和 Pillow。

```bash
export CXWL_VALIDATION_DATA_HOME="$work/registration"
# 仅在核实目标序号并确认顺时针 90° 安装后设为 90，同向取 0。未知时不设。
# export CXWL_VALIDATION_MOUNT=90
bash tools/linux/validate_live.sh "$stage" "$work/live" 12
export XDG_DATA_HOME="$CXWL_VALIDATION_DATA_HOME"
registry="$XDG_DATA_HOME/DepthCameraAndTactileSensor/config/devices.json"
# 以下仅用于具有六档 IMU 支持的目标机。
python3 -B tools/validate_sdk_motion.py --runtime "$stage/SDK/lib" --registry "$registry" \
  --output "$work/motion" --seconds 8 --queue-batches 256 --expected-tof-mount "${CXWL_VALIDATION_MOUNT:--1}" \
  --modes 1 2 3 4 5 6 --transitions
```

验收覆盖六档 RGB、径向深度、同帧质量图、板端 XYZ 和二进制 PLY，复核切换、重连、停采后重启及每次释放。另运行随包 PointCloud 和 CppQuickStart，核对 PGM、PLY 和 48×32 点位。各架构各自记录动态库与完整运行时 SHA-256。

## IMU 回归

在配套的独立运行库中运行原 ABI 测试。Linux CTest 包含 imu_decoder，Windows 可用 C++17 编译运行 tests/ImuDecoderTests.cpp。覆盖跨 24 位回绕、预热、时间边界、SI 换算、坏计数、断续和乱序拒绝。

实机使用 tools/validate_sdk_motion.py，指定 --runtime、--registry 和空的新 --output 路径。--registry 指向只供测试的档案副本，活动设备必须是本次验收目标。旧服务使用 --legacy 核对零掩码及拒绝显式开启。新服务使用 --modes 1 2 3 4 5 6 --transitions 检查六档、F6、SNR、有效图、板端同帧 XYZ、PLY、代次、停采和重连。另用 --slow 验证短队列压力，用 --seconds 120 验证连续采样。默认双流对照使用 tools/validate_sdk_live_outputs.py。场景数据和档案仅保留在本机验收目录，禁止提交。

`--queue-batches` 显式指定当前会话的 IMU 批次队列。IMU 适配版示例使用 256，库的默认值仍为 64。保持每轮的接收、派发、丢弃、停采尾批、源端缺样、管道中断和队列高水位。`--slow` 用于独立的压力场景。三流须在每一代分别收到三路有效数据，不能用累计值掩盖中间一档缺流。没有方向信息时不设置安装角，按设备实际情况使用 `--expected-tof-mount -1`，需要已知方向的配准另行核对。

主动 `Reconnect`、链路故障后自动恢复、释放旧会话后的显式重连、物理断电重启是四项不同的观察。记录中断起止、相机身份和启动代次、旧会话占用、恢复调用、各流首帧、IMU 首个有效时间和最终停采。不能在占用期间强抢会话。主机为虚拟系统时标注 CPU 和 USB 接入方式。

Windows 客户包使用 `tools/validate_sdk_apps.py` 核对快速采集、点云、C++ 帧副本、投影 PNG 和可选的两种 IMU 示例。制包回执、样例日志与图像保存在 `x64/validation`。按[构建与分发](SOURCE_DISTRIBUTION.md)将实测记录仅作为制包输入。
