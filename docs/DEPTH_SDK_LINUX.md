# Linux 深度相机 SDK 3.3.0

3.3.0 支持 RV1103 的 0°、90° 和可选 IMU 装配。按[设备能力与 ToF 安装角度](sdk/device_profiles.md)选机配置。[六轴 IMU](sdk/motion.md) 默认关闭，原有双流应用可继续使用。

适用于 Ubuntu 22.04 x86-64 和小端 ARM64，公开 C ABI v3 和 C++17 封装。应用从 ABI v1 或 v2 迁移时，按 `SDK/include/DepthSdk.h` 重新编译。RV1103 相机需要兼容的预装 USB 服务。三流还需与设备匹配的 IMU 固件和有效的档位能力。本机须有 RNDIS 驱动，主机请求签名使用系统 OpenSSL 3（Ubuntu 的 `libssl3`）。

## 选择深度和接入方式

深度回调保持径向距离 R，光轴深度 Z 取自同帧板端 XYZ。六档均可选取。[图像、测量质量与坐标](sdk/data.md)

两种架构均提供 `Example/python`、`Example/ros2` 和 `Example/csharp`。Python 源码和 wheel 使用 NumPy，ROS 2 节点直接链接原生 SDK，C# 使用 .NET 8。主机需安装对应架构的运行时，SDK 运行目录为 `SDK/lib`。[Python、ROS 2 和 C# 接入步骤](sdk/integrations.md)

## 接入相机

在主机运行 `uname -m`。`x86_64` 选择 `Linux-x86-64.tar.gz` 后缀的包，`aarch64` 选择 `Linux-ARM64.tar.gz` 后缀的包。按数据需求选择 `Base` 或 `IMU`，用 `tar -xzf 文件名.tar.gz` 解压到独立目录，保留共享库符号链接和程序执行权限。登记后从包根目录运行 `./StartCapture.sh ID`，其中 `ID` 为本机登记的 SDK 设备 ID。基础版开启 RGB 和 ToF，IMU 适配版开启三流。

停采后在 `Example/bin` 运行 `./CxwlDepthDeviceManagement profile ID` 查看已登记设备的能力和装配角度。在命令末尾追加 `0`、`90` 或 `clear` 设置或清除本机配置。按整机号选机的构建可用 `profile-sn SN`。旧服务未声明方向时保持未知，直到按实物确认。配有 IMU 且应用需要六轴数据时，运行 `./CxwlDepthImu --id ID` 或 `./CxwlDepthCppImu --id ID`，按整机号选机时用 `--sn SN`。

使用 USB 数据线连接一台相机，确认 Linux 枚举出了它的 USB 网卡。使用机身序列号核对该接口。SDK 将 CX2 TCP 8943 连接绑定到该 USB 网卡，并核对相机回执中的序列号和设备实例标识。

```bash
read -r serial
sh Script/cxwl-usb-network presence "$serial"
sh Script/cxwl-usb-network check "$serial"
sudo sh Script/cxwl-usb-network configure "$serial"
```

`read` 后输入机身序列号的 16 位小写十六进制字符。相机固定使用 `172.32.0.93/16`。`configure` 为指定相机的 USB 网卡配置同网段内未占用的主机地址，已有有效地址时沿用。USB 网卡重新枚举后，可用 `check` 核对地址并按需重新配置。只有配置网卡需要管理员权限。采集应用以普通用户运行。

```bash
Example/bin/CxwlDepthDeviceManagement scan
Example/bin/CxwlDepthDeviceManagement connect-usb
Example/bin/CxwlDepthDeviceManagement list
```

Linux 设备档案与本机主机授权位于 `${XDG_DATA_HOME:-$HOME/.local/share}/DepthCameraAndTactileSensor/config`。每个 Linux 用户分别登记相机。主机授权文件保存在仅当前用户可访问的目录内，档案备份与授权文件应分开管理。连接已登记相机时，使用 `CXWL_DEPTH_TARGET_SAVED`、`CXWL_DEPTH_CONNECT_SAVED_ONLY` 和列表中的设备 ID。

普通登记主机可以使用 `CxwlDepth_Reconnect` 恢复采集。设备管理器的 `CxwlDepth_RecoverDevice` 用于清理故障锁、恢复板端运行文件，需要维护授权。

若已收到深度帧但距离全为 0 或可用点很少，先将镜头对准 1 米内、能覆盖画面中心的静止物体，再运行 `Example/bin/CxwlDepthQuality`。有同帧有效位图时，只有 `valid_mask` 为 1 且径向距离为有限正数的点可用。

### 传输安全与迁移

请在受控的物理 USB 直连环境中使用相机。控制请求采用一次性挑战签名，板端核验主机公钥、操作权限和采集所有权。控制回执、RGB 和深度数据通过明文 TCP 传输。

服务 `1.0.0-preview.2-usb-direct` 与 `1.0.0-preview.3-usb-direct` 使用同一 CX2 协议。历史 `1.0.0-preview.1` 证书版使用原配 SDK。迁移到直连版或整板擦写后，请核对机身序号，重新运行 `scan` 和 `connect-usb`，再用 `list` 取得当前设备 ID。停止会话或修改登记库后，原 USB 检查 ID 失效。维护和校正权限按新主机登记标识重新授予。

## 构建客户应用与样例

解压后保留 `SDK/lib` 内的 SONAME 符号链接、`cxwl` 和 `tls` 目录。保持 `SDK/include`、`SDK/lib/cmake` 和 `SDK/lib/pkgconfig` 的相对布局。Qt 与 FFmpeg 来自包内共享库，主机请求签名使用系统 `libcrypto.so.3`。应用只需包含 SDK 自带接口头文件。

```bash
cmake -S Example -B ../cxwl-linux-examples -DCMAKE_BUILD_TYPE=Release
cmake --build ../cxwl-linux-examples --parallel
../cxwl-linux-examples/CxwlDepthQuickStart board
```

基础版提供 `CxwlDepthQuickStart`、`CxwlDepthCppQuickStart`、`CxwlDepthThreadedCapture`、`CxwlDepthQuality`、`CxwlDepthPointCloud`、`CxwlDepthDeviceManagement` 和 `CxwlDepthRgbdOverlay` 的源码与二进制。点云示例生成 `cloud.ply` 与 `depth.pgm`。IMU 适配版还提供 `CxwlDepthImu` 与 `CxwlDepthCppImu`，执行时传入 `--id ID`，用登记列表中的 SDK 设备 ID 替换 `ID`。两版也可在包根运行 `./StartCapture.sh ID`。

配准示例 `CxwlDepthRgbdOverlay` 在 x86-64 和 ARM64 均可无桌面运行。以下命令使用随包光学参数，在原始彩色图上叠加有效 ToF 点。第一条可离线验算，第二条使用已选中的相机。标定 JSON 与源码位于 `Example/cpp/RgbdOverlay/`。 [内外参与投影步骤](sdk/registration.md)

```bash
Example/bin/CxwlDepthRgbdOverlay --project 0,0,1
Example/bin/CxwlDepthRgbdOverlay --save overlay.png
```

运行预编译示例直接使用包内的共享库。只重建配准示例时使用 Qt 6.11.1 Core、Gui 开发文件，配置 `-DCXWL_BUILD_RGBD_OVERLAY=ON -DCMAKE_PREFIX_PATH=/path/to/qt-6.11.1`，然后执行 `cmake --build ../cxwl-linux-examples --target CxwlDepthRgbdOverlay`。

```bash
mkdir -p ./capture
Example/bin/CxwlDepthPointCloud -Out ./capture
Example/bin/CxwlDepthCppQuickStart
```

项目集成使用 `find_package(CxwlDepthSdk 3 CONFIG REQUIRED)` 和 `target_link_libraries(app PRIVATE CXWL::DepthSdk)`，向 CMake 传入绝对目录 `-DCMAKE_PREFIX_PATH=/path/to/SDK`。纯 C 消费者也可使用下列方法。

```bash
export PKG_CONFIG_PATH="$PWD/SDK/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
cc -std=c11 client.c $(pkg-config --cflags --libs cxwl-depth-sdk) \
  -Wl,-rpath,"$PWD/SDK/lib" -o client
```

## 采集契约

单进程内保持一个采集会话。连接、派发、状态查询及停采由创建句柄的线程处理。SDK 的回调内帧数据是借用视图，跨线程或跨回调使用前先复制。六个档位提供 RGB、径向米制深度和同帧质量图。从深度回调取得板端 XYZ，按返回的宽、高、行跨度和像素格式读取。C++ 封装提供独立帧副本。停采后等设备回执，再释放会话。

## 从源码构建 SDK

准备 Qt 6.11.1（Core、Gui、Network、Concurrent 和 OpenSSL TLS 插件）、OpenSSL 3 开发库（Ubuntu 的 `libssl-dev`）、FFmpeg 7.1.3 LGPL 运行库、CMake 3.22、Ninja、C/C++ 编译器和 patchelf。Linux 依赖目录包含 `qt-6.11.1` 和 `ffmpeg-7.1.3` 两个安装前缀。以下命令从源码根目录发起。

```bash
cmake -S . -B "$build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_PREFIX_PATH="$deps/qt-6.11.1"
cmake --build "$build" --parallel
python3 -B tools/linux/stage.py --arch x64 --build "$build" --deps "$deps" \
  --output "$stage" --examples-build "$work/examples"
```

ARM64 可原生构建。若使用 x86-64 主机交叉构建，设置 `CXWL_ARM64_SYSROOT` 和同版本的 `CXWL_QT_HOST_PATH`，使用 `tools/linux/aarch64-toolchain.cmake`，并给首次配置和 `stage.py --toolchain` 传入该工具链文件。`--deps` 指向 ARM64 的运行库安装前缀。对两种架构各自运行离线和实机测试，再生成各自的本地发布包。

## 校验交付

同一目录内放置 `.tar.gz` 与 `.sha256` 文件。运行 `sha256sum -c <归档名>.sha256`，解压后在包根目录运行 `sha256sum --strict -c SHA256SUMS`。产品版本、架构、入口、数据流与逐文件摘要见 `sdk-manifest.json`。产品和第三方材料位于 `LICENSE` 与 `Licenses`。
