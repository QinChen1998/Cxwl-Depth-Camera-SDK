@page sdk_registration 用内参和外参将 ToF 深度配准到彩色图

独立 C++ 示例 `CxwlDepthRgbdOverlay` 把每个有效 ToF 测距点投到 SDK 原始 RGB8 图像，在对应像素画一个绿点。随包参考参数适用于同一光学及装配规格的 SC3336 与 TMF8829、普通 48×32 深度和 2304×1296 彩色输出。装配角度、镜头或图像裁切发生变化时，应复核配准精度。

随附 `tof_to_rgb.json` 标记为 `tof_mount_degrees = 90`。0° 版本须传入 `--calibration` 和该装配的实测参数文件，文件内标明 `tof_mount_degrees = 0`。标定文件中的角度只声明外参适用范围，不能设置设备方向。单改字段无法把 90° 外参转换成 0° 外参。

## 运行示例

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

## 选择对应的参数

两份 JSON 随源码位于 `Example/cpp/RgbdOverlay/parameters/`。

| 文件或字段 | 坐标系与用途 |
|---|---|
| `rgb_intrinsics.json` | SDK 原生 RGB 像素模型。单独处理原始 RGB、做镜头去畸变时读取其中的 `K` 和 `D`。 |
| `tof_to_rgb.json` 中的 R 和 t_m | 将原生 ToF XYZ 变换到右手 RGB 光学坐标。矩阵按行存储，点为列向量，平移单位为米。 |
| `rgb_optical_model` 中的 K 和 D | 与上述外参配套的右手光学内参和五个畸变系数。投影时两者都从该对象取。 |
| `rgb_optical_model.model_pixels_to_sdk_pixels` | 将光学模型像素变换为 SDK RGB8 原始像素的矩阵 H。 |

本组参数使用 8×11 内角点、格长 40 mm 的棋盘板标定。复测时，在近、远距离和不同画面位置采集多个倾角。用 RGB 角点拟合镜头模型，在同一姿态的 ToF 点云中框选板面内部，通过两坐标系中的板面求解 R 和 t。预留独立姿态检验误差。本次 10 个姿态用于拟合，3 个用于验证，验证中最差的 RGB 重投影 RMS 为 0.319 像素，ToF 点到板面 RMS 为 4.62 mm。这些数值描述本次参考标定。

## 从同帧 XYZ 得到彩色像素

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

## 安装角度、预览方向和时间

这套外参将 ToF 原点变换到 RGB 光学系的约 `(-9.14, 7.22, -1.06) mm` 处，两光心相距约 11.69 mm，两根前向光轴夹角约 2.37°。完整三维旋转由 R 给出。

先用 `CxwlDepthDeviceManagement profile ID` 或 `profile-sn SN` 查询 ToF 相对 RGB 的安装方向。旧服务未声明方向时，在核对实物后显式设置。示例按深度帧元数据选择预览方向。在参考 RGB 水平镜像模型下，0° 保持 48×32，格点 `(u,v)` 显示在 `(47-u,v)`。90° 先顺时针旋转再水平镜像，输出 32×48，格点显示在 `(v,u)`。未知方向保留原生网格。

实时投影要求角度已知、来源为 ToF 0、标定文件的方向与装配相符。条件不足时保留独立预览，禁用叠加，`--save` 返回失败。`--project` 只做离线几何计算，不验证所接相机。直接把同帧原生 XYZ 传入 `projectToRgb`，用完整外参投影一次。方向校验只能发现明显不匹配，最终精度须用实物验证。

RGB 和 ToF 分别采集。示例在同一设备和采集代次中，选择主机接收时刻最接近的 RGB 帧，最大接收时差 120 ms。快速移动的物体可能出现时间错位。检查空间配准时，让有清楚轮廓的目标静止，分别观察近处和远处的有效投影。
