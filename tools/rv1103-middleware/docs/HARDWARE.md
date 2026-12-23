# 自研 RV1103 接线与部署前检查

适用本次验证的 Luckfox RV1103 固件。接板先核对板号和实际复用状态。不同固件的设备名可能变化。

| 模块 | 接口 | 检查项 |
|---|---|---|
| SC3336 | MIPI CSI，控制口 I²C4 | 4-0030 驱动已绑定。RGB 采集 2304×1296，TRI1 预览 384×216 |
| TMF8829 | SPI0_M0，硬件 CS0，Mode 0，8 bit，10 MHz | EN 为 GPIO54，INT 接 GPIO57，结果就绪用下降沿。GPIO54 用于使能 |
| LSM6DS3TR-C | I²C3_M1，400 kHz | GPIO58/59，INT1 接 GPIO42。先释放 UART2 调试复用，确认没有其他消费者 |
| Windows 主机 | USB ADB | TRI1 转发 18862，选用全分辨率 H.265 时另转发 8840 |

- 先运行 `adb devices -l`，核对板端 `/proc/cpuinfo` 的 Serial。多台板用各自的 `adb -s SERIAL` 和独立本机端口。
- 当前脚本在匹配的 BSP 上临时启用所需端口，空闲时设备节点可能不存在。检测到冲突先核实占用。禁止强删运行锁。
- 相机只允许一个采集端。显式允许临时接管已识别的原厂 rkipc 时使用 `--take-camera`。断电后清空旧缓存，重新核对 [GPIO42 与相机状态](H265.md#cold-start)。
- 结束检查 RUN_RESTORED、启用 IMU 时的 IMU RESTORED 以及 TRI_STOPPED。Phase 为基于相机帧事件和 ToF 积分模型的闭环，INT 表示结果就绪。物理曝光时间差未验收。
