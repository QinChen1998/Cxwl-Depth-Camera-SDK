# V1.3.3 工作台接口

## 设备识别与部署

ADB 换板由 `panel.py` 管理。空闲时约每 2 秒异步读取一次设备列表。手动启动时放弃旧的刷新结果，重新读取在线状态，并短暂等待 USB 枚举。每次扫描独立传递结果，取消或关闭窗口后不会启动未完成的请求。多台在线时需要明确选择。Session 创建后绑定对应板号，重新检查 ADB 列表、CPU 序列号、板型和启动标识，再处理该板的部署记录。断线恢复仅针对原板，原板离线且发现新上线的其他设备时结束等待，不向新设备发送旧会话的指令。

`deployment.py` 管理 ADB 部署目录和清理记录。Session.prepare() 在上传前核对设备身份、独占本机记录并重查上轮残留。新目录的随机标记和本机 .pending 记录在上传前建立，标记纳入部署摘要。Session.cleanup() 在确认退出后只删除该目录内已知的部署文件，再用独立 ADB 请求核对目录。不会递归清空未知目录，也不删除锁或 IQ 标定。异常断线保留记录，等下次部署核对。

`result.json` 中的 `deployment_cleanup` 包含本轮 status、path、detail 和历史处理列表 previous。verified_absent 表示已回读确认目录不存在，residual 表示仍存在，unconfirmed 表示无法确认，not_deployed 表示本轮未分配目录。previous 中的 preserved 表示无法核实归属，已跳过。部署记录保存在本轮输出目录的上级目录下的 .deployments/板号/。

勾选 IMU 的 ADB 部署在接管相机前执行 Session.prepare_int1()。它将工作台内的 tools/iic_h265_preview/imu_uart.sh 放入本轮临时目录，纳入 SHA-256 校验，在 ADB 父进程下持锁复查板号、启动标识和 GPIO42。仅识别到调试专用 UART2_M1 且引脚检查通过时才释放复用。板端 imu.sh 仍独立核验输入状态。未确认锁清理和引脚检查结果时不启动 run.sh。

result.json 的 uart2 字段记录本次部署结果。skipped 表示未选 IMU，not_checked 表示未执行检查，ready 表示 GPIO42 已是输入，released 表示已切换且读回通过，unconfirmed 表示未确认。停止采集不重新接通调试串口。此操作不修改启动镜像。

## 光强辅助对齐

[`photon_preview.py`](../photon_preview.py) 从当前会话的 `Stream.matched` 取最近 5 帧，检查序号、同步周期、时间上界和告警。[`photon_alignment.py`](../photon_alignment.py) 在后台估算二维显示变换。预览和应用时复核会话、方向与同步周期，避免使用上一次采集的候选。保留手动调整，原始测距数据和板端时间戳不变。

## 接收器与采集接口

主界面沿用 Tk。Windows 正式接收进程由 VS2022 x64 的 C++17 编译器构建。运行 build.cmd 生成 bridge.exe、audit.exe、h265_check.exe 和 imu_windows.exe。构建时请先关闭本目录中的接收器。工作台直接调用生成的可执行文件，无须启动 PowerShell 示例或中间件测试窗口。

接入来源为 [Technology / codex/rv1103-reference-sync / 789d44a](https://github.com/Alert123456/Technology/commit/789d44a20e934a85be1f6d59a997cac59f1c66e2)，上游 101 项摘要核对通过。工作台部署副本的 run.sh、capture.sh 和 bin/tri_consumer 增加持续运行功能。其余板端文件及 C++ 接口头文件沿用原包。板端同步算法与视频编码器未改动。

Settings(preset=9, hz=15, signal=False, h265=True) 选择 32×32 高精度、关闭光子、启用全分辨率。preset 取 0～13，显式 ID 优先于旧的 high 布尔量；留空时由频率和 high 自动选择原四档。桥接器通过 Config::set_mode、signal、arguments() 和 decode(profile()) 构造并复核配置。Reader 校验每包配置。输出行包含 profile、模式 ID、行、列、周期、帧号步长、光强标志以及启动参数。8×8 与 16×16 的步长为 1，32×32 与 48×32 为 2。启动及退出日志核对预设命令、双模式、结果格式、周期及资源恢复。

默认 Settings.frames 为 None。bridge.exe 生成 --continuous，板端将驱动超时与采集循环目标设为 0，由本轮 TERM 触发退出和资源恢复。build_live.sh 在临时目录中仅改变循环退出条件，使用 WSL 交叉工具链编译工作台副本。从源码构建前请将 MW_DIR 设为 789d44a 的中间件源码根目录绝对路径。脚本会比对 include/tri_config.hpp，版本不符时停止。不要在工作台运行中替换程序。

频率测试在有效数据到达后按主机单调时钟截取 120 秒，采集频率仍用板端时间戳计算。独立测试结束后自动停止，在预览内测试则保持连接。下述原始批次写盘、整轮索引与长测复核仅用于开发时显式传入正整数 frames 的工程模式。日常预览不持续积累原始数据。

- Settings.bridge() 将档位传给 bridge.cpp。端口参数为 0 时只调用 tri::Config 生成配置、预设及 arguments()。非零时运行 Reader，在标准输出管道发送去掉 profile 位的本地 TRI1 包。按会话核对 profile、包序号、类型、跨度和保守上界。
- Session 负责 ADB 设备识别、临时目录、摘要、动态端口、进程及恢复。工作线程先启动两个独立接收器，再启动板端命令。H.265 关闭时仅创建 TRI1 接收器。开关不在 profile 中，需核对启动日志和 H265_STATS。
- bridge.exe --video 本机端口 使用 tri::HevcReader 独立校验帧头和 Annex B。video.py 在解码线程中用 PyAV/FFmpeg 连续解码，按 nanosecond PTS 双向等待，缓存各最多 10 帧，缺失不补。包含诊断期在内的全程视频另由 h265_check.exe --audit 核对。
- Stream.matched 是最近 8 个已核对的 FRAME 的有界缓存。持有 Stream.lock 时只复制引用，释放锁后再消费。小图版元素为 (Meta, Image二进制)，全分辨率另附已匹配的图像字典。此缓存用于实时读取，慢消费者应监测帧号并自行统计跳帧。DIAG、断档、END 清空旧状态。PREVIEW 不进入同步缓存。仅工程定帧模式会将 IMU 批次与帧元数据写入磁盘。
- imu_windows.cpp 复用原包 fit/project 和 24 位标签处理，按 47 批锚点投影六轴样本。统计稳态内完整的一秒滑窗，窗口结束点为整批读完时刻且不晚于最后一帧 RGB，只有映射上下界都落入窗口的样本才计入。整批读出和电脑收包的最低值在 result.json 中另列为 minimum 和 host_min。原始记录可用 audit.exe 独立核对。
- 开发测试从工作台的 `app` 目录执行 `python -m unittest discover -s tests -p "test_tri133*.py"`。实板检查需确认板号、接线、相机和 GPIO42 状态。不要在同一开发板上并行启动第二个采集程序。
