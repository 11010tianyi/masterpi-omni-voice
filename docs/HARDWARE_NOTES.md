# MasterPi 硬件调试与避坑笔记

本文档记录在 **Hiwonder MasterPi（树莓派 4B 8GB，Raspbian 10 Buster `armv7l`）+ 微雪 `USB TO AUDIO` + 幻尔 WonderEcho（I2C）** 上实测验证过的底层协议与常见坑。

---

## 1. 机械臂 PWM 舵机控制（避开官方 9030 RPC Bug）

- **踩坑现象**：MasterPi 自带的 `/home/pi/MasterPi/RPCServer.py` 中 `SetPWMServo(use_times, servos_num, id1, angle1, ...)` 存在两个易错点：
  1. 第 2 个参数为舵机个数，后续值为 `+90..-90` 角度（映射到 `500..2500` 脉宽），而非直接传脉宽；
  2. 函数使用了模块级全局变量 `data = []`，若某次调用抛出异常，不会执行 `data.clear()`，导致后续全部 `SetPWMServo` 调用永久返回 `E03 - Operation failed!`。
- **推荐方案（本仓库已采用）**：直接通过 `smbus2` 向扩展板 I2C 总线 `1` 地址 **`0x7A`** 发送命令字节 **`40`**：
  ```text
  buf = [40, servo_count] + use_time_ms(2B little-endian) + [servo_id, pulse(2B little-endian)] * N
  ```
  发送前叠加 `/home/pi/MasterPi/Deviation.yaml` 中的出厂舵机校准偏移，并钳位至 `500..2500`。全程无需 `root` 权限，且绕开 `Board.py` 导入 `rpi_ws281x` 访问 `/dev/mem` 权限报错问题。
- **舵机编号（从下往上）与实测安全区间**：
  - `6`：底座水平旋转（中位 `1500`，安全 `980..2020`）
  - `5`：大臂肩部俯仰（初始 `782`，安全 `780..1480`）
  - `4`：小臂肘部俯仰（初始 `2413`，安全 `1800..2430`）
  - `3`：腕部/摄像头俯仰（初始 `695`，安全 `620..1400`）
  - `1`：夹子开合（闭合 `1500`，全张开 `2300`）

---

## 2. 微雪 `USB TO AUDIO`（`0c76:1203`）防啸叫与无卡顿配置

- **硬件回环啸叫坑**：微雪 USB 声卡默认开启了 **`Mic Playback` 硬件监听回环（+26 dB）**，必须显式关闭，否则麦克风收音会直接从喇叭放出来产生啸叫与回声：
  ```bash
  amixer -c Device sset Mic playback 0% mute
  amixer -c Device sset Mic capture 95% cap
  amixer -c Device sset Speaker 80% unmute
  sudo alsactl store
  ```
- **播放卡顿坑**：在 Raspbian 10（PulseAudio 默认运行）环境下，在 WebSocket 接收协程里同步调用 `aplay` 会引发 ALSA↔PulseAudio 桥接断流卡音并阻塞心跳。本仓库使用**独立后台播放线程 + PulseAudio 原生 `paplay`（300 ms 预缓冲）+ `parecord`**，实测声音丝滑无卡顿。
- **无硬件 AEC 防自打断**：百炼 Realtime 会话中设 `turn_detection.interrupt_response = False`，同时本地在播放期间丢弃麦克风帧，并在 `paplay` 硬件播完后等待 `0.30 s` 余音冷却再恢复上传音频。

---

## 3. WonderEcho（I2C `0x34`）接线与协议要点

- **接口位置**：必须插在 MasterPi 扩展板丝印明确标有 **`IIC` / `I2C`** 的 4-pin 接口（与超声波 `0x77`、扩展板 `0x7A` 共用总线无冲突），**不要同时插 USB 线与 4-pin 排线**。
- **寄存器规范**：
  - `0x64`（读 1 字节）：读取最近一次识别到的命令词 ID（空闲返回 `0x00`，读取后自动清零）。
  - `0x6E`（写 2 字节 `[type, id]`）：触发内置离线语音播报（`type = 0x00` 命令词播报，`type = 0xFF` 普通播报语）。
- **唤醒词机制**：唤醒词协议为 `AA 55 03 00 FB`（第 4 字节为 `00`），单独喊唤醒词不会往 `0x64` 写非 0 值；唤醒后紧跟说出任意命令词（`AA 55 00 xx FB`）才会输出非 0 的 `xx`。

---

## 4. 树莓派 Wi-Fi 稳定性与电池规范

- **Wi-Fi 省电卡顿**：树莓派 `wlan0` 默认开启 `Power Management:on`，弱信号下易出现 1~2 秒高抖动或 SSH/WebSocket 超时。部署脚本自动执行 `sudo iwconfig wlan0 power off` 关闭省电。
- **2S 锂电池保护**：满电约 `8.0–8.4 V`，低于 `6.9 V` 建议充电，低于 `6.70 V` 本程序自动禁动底盘，约 `6.6 V` 附近硬件会欠压自动关机。
