# 上位机接入协议 TRI1

适用于 RV1103 中间件 V1.3.3。TRI1 是数据协议标识。V1.3.2 的 RSP1 解析器不能直接解码，迁移步骤见 [CHANGELOG.md](../CHANGELOG.md)。

板端 TCP 回环端口 18862，单客户端，ARM 小端，结构按 1 字节对齐。每条消息先读满 16 字节 `Header`，再读满 `bytes` 个字节。请按 [tri.h](../src/tri.h) 的固定宽度字段解码，不能假设一次 recv 收到一整条记录。

## 接收方法

如果要使用 2304×1296 的原图，在启动时加 `--h265`，单独读取 [TCP 8840 上的 H.265](H265.md)。两路按 `HevcHeader.rgb_ns == Meta.rgb` 精确匹配。18862 的 `Image` 长度、384×216 NV12 预览、全速六轴和所有同步标记保持不变。

现有 C++ 工程可以直接引用 [reader.hpp](../example/reader.hpp) 、[tri.h](../src/tri.h) 和 [tri_config.hpp](../include/tri_config.hpp)，链接 `ws2_32.lib`，无需集成测试窗口。下列 on... 函数由你的上位机实现。

```cpp
Reader input(18862);
while (input.next()) {
    switch (input.h.kind) {
    case IMU:
        onBatch(input.batch);          // 每批 24 条，按顺序全部消费
        break;
    case FRAME:
        if (input.config.imu == tri::Imu::I2C)
            onSyncedImage(input.image); // 三路
        else
            onDualImage(input.image);   // 双路
        break;
    case PREVIEW:
        onPreview(input.image);         // 未同步，不能用于同步推理
        break;
    case DIAG:
        onSyncStatus(input.image.m);   // 只有元数据，禁止取上一帧像素
        break;
    }
}
```

接收线程与显示线程分开。下一次 `next()` 前拷贝需保留的内容。不要在接收线程执行图像推理或磁盘慢操作。优先为全速 IMU 分配连续缓冲区，UI 可以只刷最新同步帧。TCP 断连或读取异常应清空本地配对缓存并重新检查序号。板端发送积压超过 3,500,000 字节或 128 个包时断开慢客户端，避免反压采集。重新连接从当前进度开始，不补发旧帧。

| kind | 长度（字节） | 载荷 |
|---|---:|---|
| 1，IMU | 432 | Batch，全速 FIFO |
| 2，FRAME | 132408 | Image，已锁定的三路或双路帧 |
| 3，DIAG | 120 | Meta，未通过放行判定的诊断，无像素 |
| 4，END | 0 | 正常流结束，另核对板端进程是否成功恢复 |
| 5，PREVIEW | 132408 | Image，int/off 模式下的未同步预览 |

`Header` 是 4 个 uint32，依次为 `magic=0x31495254`、`kind`、`bytes`、`index`。线上 `kind & 0xff` 为表中消息类型，`p = kind >> 8` 为本次流的配置。p 的 bit0 为 30 Hz，bit1 为高精度，bit2 为关闭 IMU，bit3～4 为 0/1/2 对应 phase/int/off。bit5 为 1 表示 30 Hz 请求的 34 ms 对照。bit6～9 表示扩展预设，0 表示按 bit0、bit1 选原四档，1～14 对应模式号 0～13。bit10 为 1 时光子信号关闭。更高位必须为 0。高精度仍设置 bit1。原四档且光子开启的 p 保持不变。请用本版 `tri::Config::decode(p)` 校验，非法或重复编码会被拒绝。默认 p=0。Reader 已分离 h.kind 和 config。启动 IQ、接管相机、视频开关和总帧数不随包传输。index 是同一连接的包序号，重连后另起记录。

## IMU 批次

- `first` 为本批第一条样本的编号，样本 k 的编号为 first+k，k 从 0 到 23。相邻批 first 增量应为 24。每个 Raw 含 6 个 int16 和一个 uint32，顺序为 gx、gy、gz、ax、ay、az、tick。
- 角速度单位 °/s，原码乘 0.00875。加速度单位 g，原码乘 0.000061。未做零偏和安装朝向校准。tick 低 24 位有效，按模 2²⁴ 计算差值。保留原始标签，不能按固定 1704 Hz 倒推绝对时间。
- `lo,hi` 为读 IMU 计时寄存器前后时刻，`timer` 是寄存器值，`done` 为 FIFO 读完时间。均使用板端 CLOCK_MONOTONIC，时间单位 ns。传感器计数 tick 和 timer 自身没有换算为 ns。
- `words` 为本次读取前 FIFO 中的字数。epoch 变化必须视为断档。flags 位 0 表示硬件 FIFO 异常后重启，位 1 表示读取程序向内部管道输出时已满。不得跨 epoch 继续积分，不能用前一批补齐。单次会话最多尝试 3 次硬件 FIFO 重启，第 4 次异常、寄存器校验失败或总线错误会退出。
- `imu.bin` 仅连续写入收到的 Batch，不含 Header。帧自带的 `m.axes` 取自全速流，处理时不能作为额外的第 25 个样本重复积分。逐样本的完整时间轴可使用 `clock.c`，同一 epoch 下以最近 47 批的 lo、hi、timer 作为 Anchor，先 fit 再 project。标签异常或拟合无效时保留原码并标记不可用。

## RGB＋ToF＋IMU

Image 按顺序包含 Meta、384×216 NV12（Y 后交错 UV，124416 字节）、48×32 距离 uint16（除 4 得 mm）、SNR uint8、光子信号原码 uint16、192 字节有效位图。数组容量固定。前 N = config.rows() × config.columns() 个点及前 N/8 字节位图有效，其余补零。N 分别为 64、256、1024、1536。关闭光子强度时 signal 全零，数据包长度不变。深度按行优先，像素 i 的有效位为 `(mask[i/8] >> (i%8)) & 1`。每路独立原点，未做空间配准。RGB 在板端以 2304×1296 采集，TRI1 按 6 倍线性尺寸抽取预览。

- `m.rgb_id, seq, frame` 分别为 RGB 序号、ToF 交付序号和硬件帧号（分帧时取 B）。同步时前两者都逐组加 1，第三项按 `config.frame_step()` 检查。当前固件 1.2.194.0 关闭直方图时，8×8、16×16 加 1，32×32、48×32 加 2，双模式也按对应尺寸检查。INT 表示结果就绪。
- `m.rgb, center, imu` 为 RGB 帧 PTS、ToF 模型中心和同组 IMU 估算时刻。三者取最大值减最小值为 `span`。bound 纳入 IMU 时钟换算区间。publish 为 ToF 结果发布时间，sof0 为该次相机首个 SOF，sof 为控制器目标 SOF。所有时间均为板端单调时钟 ns，不可直接减电脑时钟。
- `imu_seq, epoch, axes` 关联真实 IMU 数据。同步帧逐组使用不同的真实样本。warning 保留 ToF 告警，告警不直接停止采集。drops 统计服务端发送队列溢出次数，采集过程中的断连另查网络状态。
- `reason` 是位掩码。1 表示尚无闭环控制依据，2 表示帧号或 SOF 不匹配，4 表示缺少有效 IMU，8 表示保守跨度达到 5 ms，16 表示序号或 epoch 变化，32 表示正在取得连续 15 组，64 表示图像或信号字段异常。只有 FRAME 且 reason 为 0 才能使用同步图像。关闭 IMU 后没有 Batch，相关字段为零，span 与 bound 只计算 RGB 和 ToF。PREVIEW 无有效模型中心，零跨度不表示零误差。DIAG 中不可用的时间和轴字段可为零。
- 任何无效组重新开始计数。30 秒用于验收的分窗，与实时放行门槛分开。已同步流中出现断档时必须保留 DIAG 和缺失数量，不能只统计已放行的帧。
