# MasterPi-OmniVoice

**幻尔 MasterPi 树莓派机械臂小车的多供应商双模式 AI 语音视觉控制框架（v2.3）**——融合 **WonderEcho 100 条纯离线语音直控**、**多供应商旗舰大脑（阿里百炼直连 Qwen + Google AI Studio 经加密 SSH 隧道接入 Gemini 4 / 3）**、**Google Live 原生端到端实时语音（`gemini-4-live` / `gemini-3.8-live`）**、**Home Assistant 全屋智能家居与多摄像头联动** 及 **Omni-Console 网页聚合控制台**，专为无硬件 AEC 的低成本 USB 声卡（如微雪 `USB TO AUDIO`）与 32 位 Raspbian 树莓派 4B 深度优化。

---

## 核心亮点

- **在线 + 离线双模式智能路由**
  - **0 费用纯离线模式（96 个指令码 / 97 条口令）**：断网可用、毫秒级响应，完整覆盖底盘走位/避障、5 自由度机械臂特技、逗猫专场、灯光控制、原厂 OpenCV 视觉玩法、本地拍照存盘、离线数字语音报电量，以及 10 条智能家居预留口令创意映射与 30 个主题万能槽位。
  - **在线多供应商语音引擎（`0x1A` 你好 / `0xB2` 动作二十八）**：支持四档热切换——多脑旗舰流式模式（`qwen-max` / `gemini-4-helium` / `gemini-4-neon` / `gemini-3.5-flash` 等 10 款模型 + `0.5s` 本地 VAD + 首句抢跑流式 `Tina` TTS）、**Google 隧道原生实时语音（`gemini-4-live` / `gemini-3.8-live`，`BidiGenerateContent` WebSocket 24kHz 原生语音 + 13 项工具）**，以及阿里百炼直连实时 WebSocket（`qwen3.8-omni-flash-realtime`）。
  - **全局最高优先级离线急停（`0x09` 停下 / 停止）**：任何长动作或在线对话中随时毫秒级刹停四轮并退回待机。
- **无硬件 AEC 也能 0 自打断、丝滑不卡顿**
  - 采用独立后台音频播放线程 + PulseAudio 原生 `paplay`（300 ms 预缓冲）+ `parecord`，彻底解决树莓派 ALSA↔PulseAudio 桥接卡音问题；
  - 服务端 `interrupt_response=False` + 本地半双工静音门控 + `0.30s` 余音冷却，彻底杜绝喇叭声音灌回麦克风导致自打断；
  - 启动自动静音微雪板载 `Mic Playback` 硬件监听回环，根治啸叫。
- **真实摄像头视觉（无幻觉）**
  - `look_camera` 工具实时抓拍 `640×480` 画面，交由 `qwen3.5-omni-flash` 客观分析（实测 ~0.8s）并返回画面亮度与超声波测距，看不清或没看到目标时如实回答，绝不编造。
- **双层本地持久化记忆**
  - 跨会话自动保留最近 16 轮对话摘要，休眠重连后无缝接着聊；
  - 支持语音 `remember_fact` / `forget_fact` 永久记录或删除主人偏好与规矩（重启不丢失）。
- **机械臂底层 I2C `0x7A` 直控 + 自由舵机控制**
  - 绕开幻尔 `RPCServer.py` 官方 `SetPWMServo` 全局列表污染 Bug，直接按 `Board.py` 协议与出厂 `Deviation.yaml` 偏移驱动 5 个 PWM 舵机；
  - 支持参数化动作（精准次数 `1–15` 次 & 快/中/慢三档速度）与全自由度单/多舵机直控（`move_arm_servos`）。
- **多层物理安全护栏**
  - 语音一键锁轮 / 解锁轮（动作二十六 / 二十七，离线与在线共享持久化状态，适配书桌调试 vs 地面运行）；
  - 前进/避障模式 `50 ms` 高频超声波防撞（`≤ 36 cm` 急停或自动麦轮横移绕障）；
  - `< 6.70 V` 低电压自动禁动底盘保护 2S 锂电池。

---

## 系统架构

```mermaid
flowchart TB
    U["主人语音（小车本体）"] --> WE["WonderEcho 离线模块<br/>I2C 0x34 · 0 CPU 待机"]
    WEB["Omni-Console 网页控制台<br/>HTTP :8090 / HTTPS :8443"] --> CTRL
    WE -->|"0x09 停下/停止"| STOP["全局离线硬急停<br/>刹停四轮 + 停动作 + 退待机"]
    WE -->|"其余 96 个指令码"| OFF["纯离线本地秒执行<br/>offline_commands.py"]
    WE -->|"0x1A 你好 / 0xB2 动作二十八"| AI["四档在线语音引擎<br/>多脑旗舰 / Google Live / 百炼实时<br/>+ 轮次化 SPEAKER_GATE 防回声"]
    MIC["微雪 USB TO AUDIO<br/>16kHz 麦 + 24kHz 喇叭"] <--> AI
    AI -->|"直连"| BAILIAN["阿里百炼 (Qwen Max/Plus + Omni 视觉/TTS)"]
    AI -->|"阿里云加密隧道 :18443"| GOOGLE["Google AI Studio (Gemini 4/3 + Live)"]
    AI --> CTRL["统一工具调度 · 双层记忆 · 安全护栏"]
    OFF --> CTRL
    CTRL --> ARM["5 自由度机械臂 (I2C 0x7A) & 摄像头 (:8080)"]
    CTRL --> CAR["麦克纳姆轮底盘 (:9030 RPC) & 超声波 RGB (0x77)"]
    CTRL --> HASS["Home Assistant 全屋智能家居与多摄像头"]
```

---

## 硬件要求

| 组件 | 说明 |
|---|---|
| 机器人本体 | 幻尔科技 Hiwonder MasterPi（树莓派 4B，含 5 自由度机械臂、麦克纳姆轮底盘、MJPG 摄像头、I2C 超声波） |
| 离线语音模块 | 幻尔 WonderEcho（CI1302，接扩展板 4-pin `IIC` 口，地址 `0x34`） |
| USB 声卡 | 微雪 Waveshare `USB TO AUDIO`（免驱 UAC，`0c76:1203`）+ 8Ω 5W 腔体喇叭 |

---

## 快速开始

### 1. 在树莓派上配置百炼 API Key
在树莓派创建权限为 `0600` 的环境文件 `/home/pi/.masterpi_voice.env`（参考 [`.env.example`](.env.example)）：

```bash
umask 077
cat << 'EOF' > /home/pi/.masterpi_voice.env
DASHSCOPE_API_KEY=your_dashscope_api_key_here
EOF
chmod 600 /home/pi/.masterpi_voice.env
```

### 2. 本地校验、一键部署并安装开机自启
在开发机（已配置树莓派 SSH 免密）执行：

```bash
# 运行语法与 99 个离线指令码覆盖自检
python3 scripts/verify_coverage.py

# 推送代码与文档至树莓派
MASTERPI_HOST=pi@192.168.31.210 ./scripts/deploy.sh

# 安装开机自启 systemd 服务（含开机自动关闭 wlan0 省电模式）
MASTERPI_HOST=pi@192.168.31.210 ./scripts/install_service.sh
```

### 3. 开始使用
- 待机时超声波 RGB 灯呈 **暗蓝色**；
- 喊 **“茉莉黑茶”**（或你固件里的唤醒词）→ 等回 **“我在”** →
  - 说 **“你好”**：进入阿里百炼实时全模态连续对话；
  - 说任意离线口令（如 **“前进”**、**“招招手”**、**“执行动作一”**、**“执行动作二十六”**）：0 费用离线秒执行；
  - 任何时候喊 **“停下”**：离线急停并退回待机。

---

## 项目目录与文档

```text
masterpi-omni-voice/
├── src/
│   ├── assistant.py           # v7.3 双模式主程序（Keep-Alive + Gemini 4/3 多脑流式 + Google Live + 轮次防回声 + 在线锁轮 + 自知身份）
│   ├── hass_client.py         # v2.1 Home Assistant 客户端（优先可控家居过滤 + 同音/多实体容错匹配 + 摄像头抓拍/流代理）
│   ├── web_console.py         # MasterPi Omni-Console 后端（HTTP :8090 / HTTPS :8443、模式/模型切换、HASS API、SSE）
│   ├── web_ui.html            # 零外部依赖深色控制台前端（多摄像头 HUD + 分组多供应商切换 + 隧道/灯色徽章 + HASS + 离线口令）
│   └── offline_commands.py    # 全部 100 条 WonderEcho 离线命令词引擎（含完整 6 幕 2 分钟独舞与 RGB 灯色状态追踪）
├── scripts/
│   ├── deploy.sh              # 一键同步部署与重启脚本
│   ├── install_service.sh     # 一键安装 systemd 开机自启（语音助手 + 关 Wi-Fi 省电 + Gemini 隧道）
│   ├── run_service.sh         # systemd 启动包装脚本（等待 RPC/PulseAudio 就绪与声卡防啸叫）
│   └── verify_coverage.py     # 指令码覆盖率与语法自检脚本
├── systemd/
│   ├── masterpi-omnivoice.service
│   ├── masterpi-wifi-nopowersave.service
│   └── masterpi-gemini-tunnel.service
└── docs/
    ├── USER_MANUAL.md         # 完整用户手册（含 100 条口令速查表与 systemd 运维指南）
    ├── HARDWARE_NOTES.md      # 硬件踩坑记录（I2C 0x7A、微雪防啸叫、WonderEcho 协议、Wi-Fi 调优）
    └── WONDERECHO_DESIGN.md   # 100 条离线命令词完整设计说明
```

- 完整使用说明与口令速查：[docs/USER_MANUAL.md](docs/USER_MANUAL.md)
- 硬件调试与避坑指南：[docs/HARDWARE_NOTES.md](docs/HARDWARE_NOTES.md)

## License

MIT License — 详见 [LICENSE](LICENSE)。
