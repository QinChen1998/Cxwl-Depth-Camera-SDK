# RV1103 RGB＋ToF 上位机

本工具在 Windows 上通过 SSH 接入 RV1103，左侧显示 TMF8829 最新深度帧，右侧解码 2304×1296 H.265 视频。

## 启动

使用 64 位 Python 3.10（含 Tk）和 Windows OpenSSH 客户端。在本目录运行以下命令安装显示依赖，然后双击 `start_windows.cmd`。

```powershell
py -3.10-64 -m pip install -r requirements.txt --target app/vendor
```

部署和帧率校验使用授权交付包中的板端资源。从同版本交付目录将 `app/tools/iic_h265_preview/payload/` 和 `app/tools/iic_h265_preview/rate_check_20261121.tar` 放到本工具相同的相对位置，目标板应已授权电脑的 SSH 公钥。填写板端 IP，选择 IIC 或 SPI，然后点击「一键部署并预览」。该按钮直接信任所填地址当次返回的 SSH 主机密钥，成功后将其保存在当前 Windows 用户目录，供后续连接和卸载核对。

## 本版改动

- 支持 IIC 和 SPI 双路预览、ToF 分辨率和精度切换、积分次数与周期等参数读回。IIC 默认关闭光子强度，SPI 默认开启。
- 支持一键部署和删除板端部署。删除前会显示目标地址及目录供确认。
- 断开预览后，在「测试与校正」中可按当前总线依次校验 48×32／15 Hz 和 16×16／30 Hz，每档约 120 秒。
- 顶部三张结果卡分别显示总结果和两档判定，列出 ToF 帧率、RGB 配对帧率、组数、序号跳变和告警。详细过程保留在底部日志。校验同时检查帧率和序号连续性。
