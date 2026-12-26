@page sdk_usb USB 接入与相机登记

使用 USB 数据线接入一台配套的 CXWL Depth Camera。固定地址版镜像在相机 USB 网卡上仅配置 `172.32.0.93/16`，USB 重新枚举后沿用该地址。上位机的相机 USB 网卡使用同网段内另一个地址，例如 `172.32.0.100/16`。Windows 在设备管理器中确认 RNDIS 网卡已启用。首次需要配置网卡时，在 SDK 包根目录的管理员 PowerShell 中运行以下命令。

```powershell
.\Script\configure_cxwl_depth_camera_usb.ps1 -Serial (Read-Host '机身上的 16 位 USB 序号')
```

Linux 使用随包的 `sudo sh Script/cxwl-usb-network configure "$serial"`，其中 `serial` 为机身上的 16 位 USB 序号。网卡就绪后，在 Windows Viewer 的设备管理窗口选择 USB 一键连接，或在 C 程序中调用 `CxwlDepth_Connect`。

## CX101 客户版按整机号连接（开发预览）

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

### 实读正在运行的固件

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

### 采集示例按整机号选机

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

### 客户维护与双绿校正

停采并完成断开后重新扫描。对具有 `maintenance` 能力的条目，使用本轮的 `device_id` 调用 `CxwlDepth_MaintainBoardFiles` 或 `CxwlDepth_RecoverDevice`。客户固件只执行预设的修复与恢复动作。完成后重新扫描并核对状态。故障恢复不包含整板刷机。

双绿写入要求 `dual_green` 为真。确认机身标签、稳定供电及用户选择后，调用 `CxwlDepth_ApplyDualGreen`。测量前将均匀照明的平整白板充满画面。使用 `CXWL_DEPTH_RGB_MEASURE` 执行本机测量，或使用 `CXWL_DEPTH_RGB_RESTORE_FACTORY` 恢复该机出厂版。设备管理示例分别使用 `calibrate-sn <整机号>`、`restore-sn <整机号>`，二者都会更改相机上的生效参数。

C++ 接口使用 `cxwl::attached_devices(manager.get())` 读取快照。应用解析并核对快照后，在原线程调用 `cxwl::apply_dual_green(manager.get(), sn, scan_id, operation)`。C 和 C++ 都需要继续调用 `CxwlDepth_PollDeviceManager`。从 `CxwlDepth_GetDeviceManagerStateAlloc` 或 `cxwl::manager_state(manager.get())` 获取 `maintenance`。核对 `kind=dual_green`、`state=ready`、`rgb_lsc.verified=true`、`rgb_lsc.trial_loaded=true` 以及预期的 `source`。若回执丢失，重新扫描核对摘要后再决定如何处理，禁止自动重发写入。

## CX2 核对相机与登记

SDK 根据 USB 枚举序号、物理网卡和相机首次启动时生成的设备实例标识核对实物。每个上位机系统用户首次登记时自动生成独立密钥，板端登记其公钥。Windows 私钥保存在当前用户的凭据管理器，Linux 私钥保存在当前用户专用的 `usb-host-authorizations` 目录。分发镜像和 SDK 不包含这些私钥。

更换相机时先核对实物，再在设备管理中确认登记。API 客户端使用 `CxwlDepth_ScanUsb` 发起检查，等待管理器空闲，通过 `CxwlDepth_GetManagerStatus` 获取非零 `usb_check_id`，再将它传给 `CxwlDepth_ConnectWithOptions`。检查和连接须使用同一管理器。停止会话或修改登记库后，原检查 ID 失效，状态查询返回 0。设备在两步之间拔插或重启时也须重新扫描。使用旧 ID 收到 `CXWL_DEPTH_DEVICE_NOT_FOUND` 时，重新检查并明确指定新目标。

## 传输安全与迁移

相机直接接入受控上位机的 USB 数据口。SDK 将 CX2 控制和媒体连接绑定到该 USB 网卡，访问 `172.32.0.93:8943`。控制请求使用一次性挑战签名，板端核验已登记的主机公钥、操作权限和采集所有权。控制回执、RGB 和深度数据以明文 TCP 传输。设备识别依赖 USB 直连和标识核对，适用范围为受控的物理链路。工厂包签名使用独立的固件签名密钥。

部分整板镜像预装 `1.0.0-preview.3-usb-direct`。它与 `1.0.0-preview.2-usb-direct` 使用同一个 CX2 协议，已有 USB 直连 SDK 可连接这两版服务。历史 `1.0.0-preview.1` 证书版使用原配 SDK。

换用直连版或给同一台相机全擦后，在 Viewer 选择 USB 连接，或使用 SDK 的 `CXWL_DEPTH_CONNECT_PREPARE`。SDK 核对 USB 网卡和机身序号，再按新实例登记。相机名称和本地配置会沿用，重新登记完成后按列表返回的设备 ID 连接。`CXWL_DEPTH_CONNECT_SAVED_ONLY` 适用于已完成登记的实例。维护和校正权限按新主机登记标识重新授予。

## 可选的多机选机

两台相机可同时保持 USB 连接，每台仍使用 `172.32.0.93`。按各自的 USB 序号配置对应主机网卡，主机地址分别使用同网段内未占用的地址。首次登记时，在当前 PowerShell 窗口用 `$env:CXWL_DEPTH_USB_SERIAL = Read-Host '目标相机的 16 位机身序号'` 指定实物，用 DeviceManagement 的 `scan` 核对目标，再运行 `connect-usb`。依次登记两台，记录每台双流就绪时输出的 SDK 设备 ID。登记结束后在该窗口运行 `Remove-Item Env:CXWL_DEPTH_USB_SERIAL`。

已登记设备可从 `CxwlDepth_ListSavedDevicesAlloc` 的 `id` 字段选取，每个采集进程将自己的 ID 传给 `CxwlDepthConnectOptions.device_id_utf8`，同时选择 `CXWL_DEPTH_TARGET_SAVED` 和 `CXWL_DEPTH_CONNECT_SAVED_ONLY`。单进程每次采集一台，同时采集两台需要两个进程，各自使用不同的 ID。包内设备管理示例的 `connect-saved ID` 演示了这一流程。

## 检查连接

1. 确认相机 USB 网卡已启用，并配置了可访问 `172.32.0.93` 的同网段 IPv4 地址。
2. 确认该网卡允许连接相机的 TCP 8943。在设备管理中再次扫描。
3. 出现固件不匹配提示时，核对 SDK 与相机服务的配套版本。
4. 若报告设备实例变化，核对机身序号及刷机记录，通过 USB 连接完成重新登记。

使用 Windows 设备管理器查看 USB 接口和 RNDIS 驱动状态。可在 PowerShell 运行 `Get-NetIPAddress -AddressFamily IPv4` 核对相机网卡的 IP 地址。

## 维护与标定

普通登记主机可以使用 `CxwlDepth_Reconnect` 恢复采集。设备管理器的 `CxwlDepth_RecoverDevice` 用于清理故障锁、恢复板端运行文件，需要维护授权。

设备登记完成后，从 `CxwlDepth_GetDeviceManagerStateAlloc` 返回的 `usb.host_authorization_id` 读取主机授权标识。每台相机与每个上位机系统用户分别登记。

停止并释放采集会话，再使用设备管理中的维护功能，或启动独立工具 CxwlRgbCalibration.exe 进行 RGB 校正。preview.3 及更早的 USB 直连服务按主机身份核对操作权限。权限不足时联系设备管理员，并提供设备序号及主机授权标识。

preview.4 设备级工位可以在相机上分别开通维护权和 RGB 双绿校正权。开通记录绑定硬件序号和当前相机实例。换电脑后完成正常的 USB 登记即可使用已开通项。早先授予具体主机的权限仍按原登记身份识别，整板全擦后由工位重新开通设备级权限。

成功的 RGB 标定可从校正状态、实际 ISP 试载回执及 IQ 摘要复核。
