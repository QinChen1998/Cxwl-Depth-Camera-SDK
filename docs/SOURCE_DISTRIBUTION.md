# 构建与分发

统一维护一套核心库和 ABI v3，按 Windows x64、Linux x86-64、Linux ARM64 分别构建，同平台的基础版和 IMU 适配版共享核心文件。基础版默认采集 RGB 与 ToF，IMU 适配版另带 C、C++ 和 Python 六轴示例及 ROS 2 六轴配置。仅构建材料包含离线程序。成品从空目录按清单拷贝。设备登记、测试程序、测试文案、现场记录、主机信息和内部构建报告不得进入客户目录。文档使用 Doxygen 1.9.7、PowerShell 7 和安装 ReportLab 的 Python。

两版的 `Example` 均包含 Python 封装源码、离线 wheel、ROS 2 节点和 C# 工程。自有封装与示例遵循 `Example/LICENSE`，原生运行库的使用条件见包根目录 `LICENSE`。NumPy、OpenCV、Open3D、ROS 2 和 .NET 由使用方按需安装。组装脚本核对工程清单、版本与 wheel 源码，汇总时校验三平台的公共头文件、接入源码、wheel 与手册。构建目录、虚拟环境和录制数据均不入包。

`private_build/windows-device-service` 留在本地开发环境。板端签名包构建使用 `make_board_package.py`，生成于 `x64/factory`。原始固定输入通过已有签名验证。更换板端服务后应在授权签发工位完成签名。私钥保存在项目外的签发库，设备登记档案与实测场景数据独立于源码。工位人员可在本地私有目录打开 `工位操作说明.md`。

当前固定地址 USB 直连镜像、签名载荷、制镜像源码和验收记录由本机工厂项目保存。固件完整性签名与客户首次 USB 登记分别处理。以下命令仅用于归档的 `1.0.0-preview.1` 工厂程序，使用装有 cryptography、Tk 和 PyInstaller 6.16 的 Python。

```powershell
$factoryPython = (Get-Command python).Source
& $factoryPython -B private_build/windows-device-service/make_board_package.py
./private_build/windows-device-service/build_factory.ps1 -Python $factoryPython
$p = Start-Process ./x64/factory/CXWLFactory.exe -ArgumentList '--verify-packages --report x64/validation/factory.json' -Wait -PassThru -WindowStyle Hidden
if ($p.ExitCode) { throw '工装签名自检失败' }
```

## Windows SDK 本地交付

从项目根目录使用 PowerShell 7，先按 [测试说明](TESTING.md) 完成离线回归。`$qt` 指向本机 Qt 6.11.1 MSVC x64 套件，`$py` 指向安装 NumPy、Pillow 和 ReportLab 的 Python。每轮使用新目录，不覆盖旧交付。`$profilePath` 指向隔离登记副本，`$env:CXWL_DEPTH_USB_SERIAL` 指定这台相机的小写 USB 序号。`$angle` 仅在确认后填 0 或 90。方向未知时原生采集可用 -1，配准须等方向和标定确认。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$version = (Get-Content sdk/product.json -Raw | ConvertFrom-Json).sdk_version
$run = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$work = Join-Path $PWD "x64/validation/sdk-$run"
$stage = "$work/production"
$trial = "$work/stage"
$manual = "$work/public-docs"
./tools/installer/build.ps1 -BuildDirectory $stage -QtRoot $qt -Version $version -StageOnly
./tools/build_depth_sdk_docs.ps1 -OutputDirectory "$work/doxygen" -PdfPython $py
& $py -B tools/build_customer_docs.py --source "$work/doxygen/API_REFERENCE.md" --output $manual
$build = @{ BinaryDirectory = "$stage/desktop"; RuntimePayload = "$stage/payload"; QtRoot = $qt; Python = $py }
./tools/package_depth_sdk.ps1 @build -StageApplications -OutputDirectory $trial -ExampleBuildDirectory "$work/examples"
```

`-StageApplications` 构建并检查示例、Viewer、配准示例、启动器和运行依赖，执行离线及 ABI 检查。`-ValidateExamplesOnly` 供 CI 检查编译。两者均不产生客户包。接下来用已登记的同一台相机验收，保持 `SDK/bin` 原样。示例中的 `$includeImu` 只在目标机具备六档三流能力、且需要两版时设为 `$true`。普通机只生成基础版。

```powershell
$runtime = "$trial/SDK/bin"
$live = @('--runtime',$runtime,'--registry',$profilePath)
$common = @('--transitions','--seconds','8','--expected-tof-mount',$angle)
& $py -B tools/validate_sdk_live_outputs.py @live @common --all-modes --output "$work/camera"
$editions = @('Base')
$appArgs = @()
if ($includeImu) {
    & $py -B tools/validate_sdk_motion.py @live @common --modes 1 2 3 4 5 6 --queue-batches 256 --output "$work/motion"
    $editions += 'IMU'
    $appArgs += '--imu'
}
& $py -B tools/validate_sdk_apps.py @live @appArgs --output "$work/apps"
$inputs = @{
    CustomerStage = $trial; DocumentationDirectory = $manual; Python = $py
    CameraReport = "$work/camera/summary.json"; SamplesReport = "$work/apps/samples.json"
}
foreach ($edition in $editions) {
    if ($edition -eq 'IMU') { $inputs.MotionReport = "$work/motion/motion.json" }
    $final = "$work/delivery/$edition/Windows-x64"
    ./tools/package_depth_sdk.ps1 @inputs -Edition $edition -OutputDirectory $final
    & $py -B tools/validate_sdk_package.py --root $final --output "$work/check-$edition.json"
}
```

`-CustomerStage` 使用外部回执核对运行库、档位、代次、同帧 XYZ、示例及停采。两版各从独立空目录生成。每份成品的 `Doc` 只放客户用 Markdown、HTML 和 PDF。仅压缩 `Windows-x64`，将 ZIP 解压至全新目录后执行 `./Script/verify-sdk.ps1 -Strict` 和上述内容检查。压缩包的 SHA-256 存在同名 `.sha256` 侧文件。归档和可直接打开的 Windows 目录可按版别放到 `output/SDK基础版` 与 `output/SDK IMU适配版`。发布或推送须另行授权。

## Linux SDK 本地交付

按 [Linux SDK 接入说明](DEPTH_SDK_LINUX.md) 分别构建 x64、ARM64。每个平台分别完成 [离线与实机验收](TESTING.md#linux-x86-64-与-arm64)。开发暂存目录包含十个程序，客户基础版提供七个，IMU 适配版提供九个。以下参数指向该架构同一份构建的回执、同版 Windows 目录、公共手册和 Qt 材料。Linux 上组装，保留共享库符号链接和执行位。

```bash
set -euo pipefail
for edition in Base IMU; do
  motion=()
  if [[ $edition == IMU ]]; then motion=(--motion "$work/motion/motion.json"); fi
  python3 -B tools/linux/package.py --arch "$arch" --stage "$stage" --edition "$edition" \
    --offline "$work/offline/summary.json" --live "$work/live/camera/summary.json" \
    --samples "$work/live/samples.json" "${motion[@]}" --manual "$manual" \
    --qt-licenses "$qtbase/LICENSES" --qt-sbom "$qt/sbom/qtbase-6.11.1.spdx" \
    --windows-reference "$windows/$edition/Windows-x64" --output "$output/$edition"
done
```

`arch` 取 `x64` 或 `arm64`。不具备三流验收条件时只运行 `Base`。脚本核对本架构运行时、示例摘要、公开头文件、导出和手册，重新解压检查文件、链接和 `SHA256SUMS`。仅分发新的 `.tar.gz` 与对应 `.sha256`。不得将开发暂存目录、验证目录或工厂固件作为交付包。

## 汇总三平台客户目录

SDK 3.3.0 的主线交付矩阵如下。版本号来自 [产品配置](../sdk/product.json)，压缩包另附同名 `.sha256`。构建脚本中的 Linux `x64` 对应客户文件名中的 `x86-64`。

| 主机 | 基础版 | IMU 适配版 |
|---|---|---|
| Windows x64 | `CXWL-Depth-SDK-3.3.0-Base-Windows-x64.zip` | `CXWL-Depth-SDK-3.3.0-IMU-Windows-x64.zip` |
| Linux x86-64 | `CXWL-Depth-SDK-3.3.0-Base-Linux-x86-64.tar.gz` | `CXWL-Depth-SDK-3.3.0-IMU-Linux-x86-64.tar.gz` |
| Linux ARM64 | `CXWL-Depth-SDK-3.3.0-Base-Linux-ARM64.tar.gz` | `CXWL-Depth-SDK-3.3.0-IMU-Linux-ARM64.tar.gz` |

对单个客户按主机及所需数据流选择一个压缩包和对应校验文件。`00-SDK选型指南.md` 用于在本地汇总目录内选包。历史归档、开发暂存目录和本机验证目录均独立保存。GitHub 整版发布另按[发布规则](../CONTRIBUTING.md#github-releases)审批。

`tools/collect_customer_sdk.py` 接收三个根目录，每个目录下有 `Base` 和 `IMU`。Windows 子目录内为 `Windows-x64`，Linux 子目录内为对应的压缩包和校验文件。汇总时复核同版手册、同平台核心库、跨平台头文件及归档内容，生成 ZIP、两版目录和 `00-SDK选型指南.md`。使用新的输出目录，已有同名交付时停止。选择单独的本地目录即可比较历史版本。

```powershell
& $py -B tools/collect_customer_sdk.py --windows "$work/delivery" --x64 $linuxX64 --arm64 $linuxArm64 --output $newOutput
```
