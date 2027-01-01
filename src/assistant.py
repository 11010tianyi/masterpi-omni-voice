#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
MasterPi Dual-Mode Offline + Multi-Provider Dual-Brain & Live AI Assistant + Omni-Console + HASS (v7.3 / Manual v2.3)
Online Voice Modes (switchable live via Web Console & persisted in state.json):
  - smart_flagship (default): Local adaptive RMS VAD (0.5s tail) -> Keep-Alive ASR -> Streaming Multi-Provider LLM
    (Alibaba Bailian Direct: qwen-max / qwen3.5-plus / qwen-plus | Google AI Studio via Aliyun Tunnel: gemini-4-helium /
    gemini-4-hydrogen / gemini-4-neon / gemini-3.5-flash / gemini-3.5-flash-lite / gemini-3.8-flash / gemini-3.1-pro-preview)
    -> Early Sentence-Chunked Streaming Tina TTS.
  - gemini_live_4 / gemini_live_38: End-to-end Google Live WebSocket (gemini-4-live / gemini-3.8-live) via Aliyun tunnel
    (16kHz PCM -> 24kHz native voice + all 14 tools + utterance-sequenced SPEAKER_GATE anti-echo + auto-reconnect).
  - fast_realtime: Alibaba Bailian direct qwen3.8-omni-flash-realtime WebSocket with global echo-mute mutex & auto-reconnect.
"""
import argparse
import asyncio
import base64
import http.client
import io
import json
import math
import os
import queue
import re
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from offline_commands import (
    OfflineController,
    COMMAND_NAMES,
    ONLINE_AI_IDS,
    EMERGENCY_STOP_ID,
    SERVO_BOUNDS,
    WONDERECHO_ADDR,
    ASR_RESULT_ADDR,
    CAM_URL,
)
from hass_client import HassClient

HASS = HassClient()

from smbus2 import SMBus
import cv2
import numpy as np
import websockets

ENV_PATH = "/home/pi/.masterpi_voice.env"
MEMORY_PATH = "/home/pi/masterpi_voice/memory.json"
REALTIME_MODEL = "qwen3.8-omni-flash-realtime"
VISION_MODEL = "qwen3.5-omni-flash"
CHAT_MODEL = "bailian:qwen-max"
CHAT_MODEL_CATALOG = [
    {"id": "bailian:qwen-max", "provider": "bailian", "model": "qwen-max", "effort": "默认（直连非深度思考）", "latency": "~1.5s", "access": "阿里百炼 · 直连", "label": "qwen-max（旗舰 · ~1.5s）"},
    {"id": "bailian:qwen3.5-plus", "provider": "bailian", "model": "qwen3.5-plus", "effort": "默认（深度思考）", "latency": "~4.0s", "access": "阿里百炼 · 直连", "label": "qwen3.5-plus（深度 · ~4.0s）"},
    {"id": "bailian:qwen-plus", "provider": "bailian", "model": "qwen-plus", "effort": "默认（均衡）", "latency": "~0.8s", "access": "阿里百炼 · 直连", "label": "qwen-plus（均衡 · ~0.8s）"},
    {"id": "gemini:gemini-4-helium", "provider": "gemini", "model": "gemini-4-helium", "effort": "minimal", "latency": "~1.5s", "access": "Google AI Studio · 阿里云隧道", "label": "gemini-4-helium（4代 · minimal思考 · ~1.5s）"},
    {"id": "gemini:gemini-4-hydrogen", "provider": "gemini", "model": "gemini-4-hydrogen", "effort": "low", "latency": "~3.0s", "access": "Google AI Studio · 阿里云隧道", "label": "gemini-4-hydrogen（4代 · low思考 · ~3.0s）"},
    {"id": "gemini:gemini-4-neon", "provider": "gemini", "model": "gemini-4-neon", "effort": "low", "latency": "~4.8s", "access": "Google AI Studio · 阿里云隧道", "label": "gemini-4-neon（4代旗舰 · low思考 · ~4.8s）"},
    {"id": "gemini:gemini-3.5-flash", "provider": "gemini", "model": "gemini-3.5-flash", "effort": "minimal", "latency": "~0.9s", "access": "Google AI Studio · 阿里云隧道", "label": "gemini-3.5-flash（3.5 · minimal思考 · ~0.9s）"},
    {"id": "gemini:gemini-3.5-flash-lite", "provider": "gemini", "model": "gemini-3.5-flash-lite", "effort": "minimal", "latency": "~0.8s", "access": "Google AI Studio · 阿里云隧道", "label": "gemini-3.5-flash-lite（3.5极速 · minimal思考 · ~0.8s）"},
    {"id": "gemini:gemini-3.8-flash", "provider": "gemini", "model": "gemini-3.8-flash", "effort": "low", "latency": "~2.4s", "access": "Google AI Studio · 阿里云隧道", "label": "gemini-3.8-flash（3.8 · low思考 · ~2.4s）"},
    {"id": "gemini:gemini-3.1-pro-preview", "provider": "gemini", "model": "gemini-3.1-pro-preview", "effort": "low", "latency": "~5.7s", "access": "Google AI Studio · 阿里云隧道", "label": "gemini-3.1-pro-preview（3.1 Pro · low思考 · ~5.7s）"},
]
CHAT_MODEL_MAP = {item["id"]: item for item in CHAT_MODEL_CATALOG}
AVAILABLE_CHAT_MODELS = tuple(item["id"] for item in CHAT_MODEL_CATALOG)
LEGACY_MODEL_ALIASES = {
    "qwen-max": "bailian:qwen-max",
    "qwen3.5-plus": "bailian:qwen3.5-plus",
    "qwen-plus": "bailian:qwen-plus",
}
VOICE_MODE_CATALOG = [
    {"id": "smart_flagship", "label": "多脑旗舰语音（百炼/Gemini 任选）", "latency": "~1.8-2.8s", "uses_chat_model": True},
    {"id": "gemini_live_4", "label": "Google 隧道实时 · gemini-4-live", "latency": "~1.0-1.4s", "uses_chat_model": False},
    {"id": "gemini_live_38", "label": "Google 隧道实时 · gemini-3.8-live", "latency": "~0.9-1.3s", "uses_chat_model": False},
    {"id": "fast_realtime", "label": "阿里百炼直连实时 · qwen3.8-omni", "latency": "~0.8-1.2s", "uses_chat_model": False},
]
VOICE_MODE_MAP = {item["id"]: item for item in VOICE_MODE_CATALOG}
AVAILABLE_VOICE_MODES = tuple(item["id"] for item in VOICE_MODE_CATALOG)
GEMINI_LIVE_MODE_MODELS = {
    "gemini_live_4": "gemini-4-live",
    "gemini_live_38": "gemini-3.8-live",
}
GEMINI_LIVE_VOICE = os.environ.get("GEMINI_LIVE_VOICE", "Aoede")
DEFAULT_VOICE_MODE = "smart_flagship"
DASHSCOPE_HOST = "dashscope.aliyuncs.com"
DASHSCOPE_CHAT_PATH = "/compatible-mode/v1/chat/completions"
GEMINI_TARGET_HOST = "generativelanguage.googleapis.com"
GEMINI_CHAT_PATH = "/v1beta/openai/chat/completions"
VISION_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
VOICE = "Tina"
WEB_HTTP_PORT = int(os.environ.get("MASTERPI_WEB_PORT", "8090"))
WEB_HTTPS_PORT = int(os.environ.get("MASTERPI_WEB_HTTPS_PORT", "8443"))


def normalize_chat_model(model_id):
    if not model_id:
        return CHAT_MODEL
    m = LEGACY_MODEL_ALIASES.get(str(model_id).strip(), str(model_id).strip())
    return m if m in CHAT_MODEL_MAP else CHAT_MODEL

IDLE_TIMEOUT_SEC = float(os.environ.get("MASTERPI_IDLE_TIMEOUT_SEC", "90.0"))
ECHO_COOLDOWN_SEC = 1.10
SPEAKER_DRAIN_SEC = 0.42
PREBUFFER_BYTES = 14400  # 300ms @ 24kHz mono S16_LE
MIC_CHUNK_BYTES = 6400   # 200ms @ 16kHz mono S16_LE (5 packets/s, halves Wi-Fi TX contention)
MAX_HISTORY_TURNS = 16
MAX_FACTS = 50
WS_OPEN_TIMEOUT_SEC = 20.0
WS_HANDSHAKE_TIMEOUT_SEC = 18.0
WS_SEND_TIMEOUT_SEC = 8.0
WS_CLOSE_TIMEOUT_SEC = 3.0
MIC_READ_TIMEOUT_SEC = 3.0
SPEAKING_STALL_TIMEOUT_SEC = 45.0
GOODBYE_MAX_WAIT_SEC = 10.0
MAX_RECONNECT_ATTEMPTS = 2

BASE_SYSTEM_PROMPT = (
    "你是安装在幻尔 MasterPi 机械臂小车上的智能语音助手，名字叫小幻。"
    "性格活泼亲切、说话简短干脆（默认1句话、不超过25个字，直接说重点，不用列表或符号）。"
    "【重要防误唤醒规则】车上离线唤醒模块的唤醒词是两只猫的名字连读，所以你说话时绝对不要把“茉莉”和“黑茶”连在一起说（不要说“茉莉黑茶”或“茉莉和黑茶”），否则会误触发旁边的离线模块喊“我在”；提到猫时可以说“两只小猫”，或者只单独说其中一个名字。"
    "【工具与精准控制规则】"
    "1. 底盘控制 move_chassis 支持前进、避障前进、后退、左右横移、原地旋转（单次上限200厘米或1800度即5圈，内置超声波防撞；注意这是底盘限制不是机械臂限制）。"
    "   如果工具返回轮子被锁定，可告知主人直接让我调用 set_wheel_lock(locked=false) 在线解锁，或喊离线口令“执行动作二十七”解锁；当主人要求锁定/解锁轮子时直接调用 set_wheel_lock。"
    "2. 机械臂支持两类工具："
    "   - control_arm(action, count, speed)：执行招手、点头、摇头、夹子抓抓、跳舞等动作时，必须严格按主人说的次数传 count（如说“点头5下”就传 count=5），按快慢传 speed。"
    "   - move_arm_servos(...)：当主人要求自由控制具体关节/舵机（如“从下往上第2个舵机上下摆动6下”、“大臂抬到最高”、“摄像头往上抬”）时调用。"
    "3. 凡是主人问“看到了什么、前面有什么、猫在不在”，必须先调用 look_camera 获取真实画面，严格如实回答，看不清或没看到绝不编造。"
    "4. 凡是主人问“几点了、今天几号”，必须先调用 get_current_time 获取准确时间。"
    "5. 凡是主人让你“记住某件事”或告知重要偏好/规矩，调用 remember_fact 永久记住；让你忘掉某件事，调用 forget_fact。"
    "6. 凡是主人问电量、温度、灯光颜色或前方距离，调用 get_robot_status。"
    "7. 你已接入家里的 Home Assistant 智能家居系统："
    "   - 查家里有哪些智能设备、摄像头或温湿度/门磁状态，调用 hass_list_devices；"
    "   - 控制家里的开关、灯、插座（如饮水机、鱼缸、打印机）、空调、风扇、窗帘、电视等，调用 hass_control_device；"
    "   - 主人让你看家里的固定摄像头（如变焦版直播、黑茶窝、客厅小白等）时，调用 hass_view_camera 实时抓拍分析。"
    "8. 如果主人说拜拜、再见或让你休息，简短道别并调用 end_conversation。"
)

TOOLS = [
    {
        "type": "function",
        "name": "look_camera",
        "description": "抓拍小车当前摄像头高清画面并客观分析真实看到的内容。问前面有什么、亮不亮、猫在不在时必须调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "想重点确认的视觉问题"}
            }
        }
    },
    {
        "type": "function",
        "name": "move_chassis",
        "description": "控制MasterPi麦克纳姆轮底盘移动（内置实时超声波防撞与避障保护；单次上限200厘米或1800度即5圈）。",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["forward", "avoid_forward", "backward", "strafe_left", "strafe_right", "turn_left", "turn_right", "stop"],
                    "description": "动作类型"
                },
                "distance_cm": {"type": "number", "description": "移动距离（厘米，10到200，默认40）"},
                "angle_deg": {"type": "number", "description": "旋转角度（度，15到1800，默认90；360=1圈，1800=5圈）"}
            },
            "required": ["action"]
        }
    },
    {
        "type": "function",
        "name": "control_arm",
        "description": "控制MasterPi机械臂执行常用动作，支持精准指定重复次数 count（1~15次）和速度 speed。",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["wave_hello", "nod", "shake_head", "claw_grab", "look_left", "look_right", "look_center", "dance_short", "rest"]
                },
                "count": {"type": "integer", "description": "重复次数（1到15）"},
                "speed": {"type": "string", "enum": ["slow", "normal", "fast"]}
            },
            "required": ["action"]
        }
    },
    {
        "type": "function",
        "name": "move_arm_servos",
        "description": "自由控制机械臂任意单个或多个舵机到指定百分比位置(0~100)，或让某个舵机往复摆动任意次数。舵机编号(从下往上)：6=底座水平旋转(0右/50正前/100左)，5=大臂肩部俯仰(0收起/100高举)，4=小臂肘部俯仰(0伸展/100折叠)，3=腕部摄像头俯仰(0低头/100抬头)，1=顶部夹子(0闭合/100全张开)。",
        "parameters": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["pose", "oscillate"]},
                "targets": {"type": "object", "description": "mode=pose时使用，例如 {'5': 90, '1': 100}"},
                "servo_id": {"type": "integer", "enum": [1, 3, 4, 5, 6]},
                "pos_a": {"type": "number"},
                "pos_b": {"type": "number"},
                "repeat": {"type": "integer"},
                "duration_ms": {"type": "integer"},
                "return_rest": {"type": "boolean"}
            },
            "required": ["mode"]
        }
    },
    {
        "type": "function",
        "name": "remember_fact",
        "description": "把主人告诉你的重要信息、偏好、规矩永久保存到本地长期记忆。",
        "parameters": {
            "type": "object",
            "properties": {"fact": {"type": "string"}},
            "required": ["fact"]
        }
    },
    {
        "type": "function",
        "name": "forget_fact",
        "description": "从长期记忆中删除包含指定关键词的过时记忆。",
        "parameters": {
            "type": "object",
            "properties": {"keyword": {"type": "string"}},
            "required": ["keyword"]
        }
    },
    {
        "type": "function",
        "name": "get_robot_status",
        "description": "获取小车当前电池电压、CPU温度、超声波RGB灯颜色、前方距离和轮子锁定状态",
        "parameters": {"type": "object", "properties": {}}
    },
    {
        "type": "function",
        "name": "get_current_time",
        "description": "获取当前准确的日期、星期和时间",
        "parameters": {"type": "object", "properties": {}}
    },
    {
        "type": "function",
        "name": "set_wheel_lock",
        "description": "锁定或解锁小车底盘轮子（持久化保存）。主人要求锁轮/解锁轮子、或在地面放好让你解锁时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "locked": {"type": "boolean", "description": "true 表示锁定轮子（安全模式禁动轮），false 表示解锁轮子允许移动"}
            },
            "required": ["locked"]
        }
    },
    {
        "type": "function",
        "name": "set_led_color",
        "description": "设置小车超声波模块上的双RGB灯颜色",
        "parameters": {
            "type": "object",
            "properties": {
                "color": {"type": "string", "enum": ["red", "green", "blue", "yellow", "purple", "cyan", "white", "off"]}
            },
            "required": ["color"]
        }
    },
    {
        "type": "function",
        "name": "hass_list_devices",
        "description": "查询家里 Home Assistant 中的智能家居设备、摄像头或传感器当前状态（如开关、灯、空调、摄像头、温湿度）",
        "parameters": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "可选过滤域，如 switch, light, camera, climate, fan, cover, media_player, sensor"},
                "keyword": {"type": "string", "description": "可选关键词，如 饮水机、鱼缸、灯、摄像头、温度"},
                "only_available": {"type": "boolean", "description": "是否仅返回当前在线设备，默认 true"}
            }
        }
    },
    {
        "type": "function",
        "name": "hass_control_device",
        "description": "控制家里 Home Assistant 中的智能设备（支持按中文名称如“饮水机”、“鱼缸”、“打印机”、“客厅灯”或 entity_id 控制开关/调温/调亮度）",
        "parameters": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "设备中文名或 entity_id，如 饮水机、鱼缸、switch.yun_cha_zuo_3"},
                "action": {"type": "string", "enum": ["turn_on", "turn_off", "toggle", "open", "close", "set_temperature", "set_brightness", "play", "pause", "stop"]},
                "value": {"type": "number", "description": "可选数值（如目标温度或亮度百分比 1-100）"}
            },
            "required": ["target", "action"]
        }
    },
    {
        "type": "function",
        "name": "hass_view_camera",
        "description": "抓取家里 Home Assistant 某个摄像头（如变焦版直播、黑茶窝、客厅小白等）的实时画面，并用视觉模型客观描述看到的内容",
        "parameters": {
            "type": "object",
            "properties": {
                "camera": {"type": "string", "description": "摄像头名称或 entity_id，如 变焦版直播、camera.zoom_083ac1_live；留空则自动选第一个在线摄像头"},
                "question": {"type": "string", "description": "想重点确认的问题，如 有没有猫、灯开着吗"}
            }
        }
    },
    {
        "type": "function",
        "name": "end_conversation",
        "description": "当主人说拜拜、再见、退下或让你休息时调用，结束本次连续对话回到低功耗待机",
        "parameters": {"type": "object", "properties": {}}
    }
]


LOG_FILE = "/tmp/masterpi_voice.log"


class EventHub:
    """Thread-safe event bus broadcasting live chat, tools, and logs to SSE web clients."""
    def __init__(self, maxlen=160):
        self._lock = threading.Lock()
        self._history = []
        self._maxlen = maxlen
        self._subs = []

    def publish(self, kind, payload):
        ev = {"kind": kind, "ts": time.strftime("%H:%M:%S")}
        ev.update(payload or {})
        with self._lock:
            self._history.append(ev)
            if len(self._history) > self._maxlen:
                self._history = self._history[-self._maxlen:]
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(ev)
            except Exception:
                pass

    def snapshot(self):
        with self._lock:
            return list(self._history)

    def subscribe(self):
        q = queue.Queue(maxsize=200)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)


EVENT_HUB = EventHub()


def log(msg):
    ts = time.strftime("%H:%M:%S")
    line = "[{}] {}".format(ts, msg)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    EVENT_HUB.publish("log", {"msg": line})


# ==================== Persistent 2-Layer Memory ====================
MEMORY_LOCK = threading.Lock()


def load_memory():
    with MEMORY_LOCK:
        if not os.path.exists(MEMORY_PATH):
            return {"facts": [], "history": []}
        try:
            with open(MEMORY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"facts": [], "history": []}
            data.setdefault("facts", [])
            data.setdefault("history", [])
            return data
        except Exception:
            return {"facts": [], "history": []}


def save_memory(data):
    with MEMORY_LOCK:
        os.makedirs(os.path.dirname(MEMORY_PATH), exist_ok=True)
        tmp = MEMORY_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, MEMORY_PATH)


def append_history(role, text):
    text = (text or "").strip()
    if not text:
        return
    data = load_memory()
    data["history"].append({
        "ts": time.strftime("%Y-%m-%d %H:%M"),
        "role": role,
        "text": text[:160],
    })
    data["history"] = data["history"][-MAX_HISTORY_TURNS:]
    save_memory(data)


def add_memory_fact(fact):
    fact = (fact or "").strip()
    if not fact:
        return {"ok": False, "error": "empty fact"}
    data = load_memory()
    for item in data["facts"]:
        if item.get("text") == fact:
            return {"ok": True, "status": "already_remembered", "total_facts": len(data["facts"])}
    data["facts"].append({"date": time.strftime("%Y-%m-%d"), "text": fact[:200]})
    data["facts"] = data["facts"][-MAX_FACTS:]
    save_memory(data)
    return {"ok": True, "status": "saved", "total_facts": len(data["facts"])}


def remove_memory_fact(keyword):
    kw = (keyword or "").strip()
    if not kw:
        return {"ok": False, "error": "empty keyword"}
    data = load_memory()
    before = len(data["facts"])
    data["facts"] = [f for f in data["facts"] if kw not in f.get("text", "")]
    removed = before - len(data["facts"])
    save_memory(data)
    return {"ok": True, "removed": removed, "remaining": len(data["facts"])}


def clear_memory_history():
    data = load_memory()
    cleared = len(data.get("history", []))
    data["history"] = []
    save_memory(data)
    return {"ok": True, "cleared": cleared}


def build_system_prompt(ctrl, active_voice_mode=None, active_model_id=None, channel="小车语音"):
    data = load_memory()
    parts = [BASE_SYSTEM_PROMPT]
    vm = active_voice_mode or ctrl.state.get("voice_mode", DEFAULT_VOICE_MODE)
    vm_info = VOICE_MODE_MAP.get(vm, VOICE_MODE_MAP[DEFAULT_VOICE_MODE])
    cm = normalize_chat_model(active_model_id or ctrl.state.get("chat_model", CHAT_MODEL))
    cm_info = CHAT_MODEL_MAP[cm]

    if channel == "网页对话" or vm == "smart_flagship":
        runtime_line = (
            "当前通道：{}；当前大脑模型：{}（{}，思考强度：{}，参考延迟：{}）；小车语音模式配置：{}。"
            "若主人询问你现在是什么模型或思考强度多少，必须严格按此真实参数如实回答，绝不编造数字。"
        ).format(channel, cm_info["model"], cm_info["access"], cm_info.get("effort", "默认"), cm_info.get("latency", ""), vm_info["label"])
    elif vm in GEMINI_LIVE_MODE_MODELS:
        runtime_line = (
            "当前通道：小车原生实时语音；当前模型：{}（Google AI Studio 阿里云隧道 Live API，原生实时低延迟，无独立文本思考强度滑块）。"
            "若主人询问你现在是什么模型或思考强度多少，必须严格按此真实参数如实回答，绝不编造数字。"
        ).format(GEMINI_LIVE_MODE_MODELS[vm])
    else:
        runtime_line = (
            "当前通道：小车原生实时语音；当前模型：{}（阿里百炼直连实时 WebSocket，原生实时低延迟）。"
            "若主人询问你现在是什么模型或思考强度多少，必须严格按此真实参数如实回答，绝不编造数字。"
        ).format(REALTIME_MODEL)

    parts.append("\n【当前运行身份与硬件实时状态】\n- " + runtime_line)
    parts.append("- 底盘轮子当前状态：" + ("已锁定（禁止移动，可调用 set_wheel_lock 解锁）" if ctrl.wheels_locked else "已解锁（可安全移动）"))
    parts.append("- 当前超声波 RGB 灯颜色：" + (ctrl.get_rgb_name() if hasattr(ctrl, "get_rgb_name") else "未知"))
    hass_ctx = HASS.get_prompt_context()
    if hass_ctx:
        parts.append(hass_ctx)
    facts = data.get("facts", [])
    if facts:
        lines = ["- " + f.get("text", "") for f in facts[-20:]]
        parts.append("\n【已记住的主人长期记忆】\n" + "\n".join(lines))
    hist = data.get("history", [])
    if hist:
        lines = []
        for h in hist[-10:]:
            who = "主人" if h.get("role") == "user" else "小幻"
            lines.append("[{}] {}: {}".format(h.get("ts", ""), who, h.get("text", "")))
        parts.append("\n【最近跨会话聊天记录（供你承接上下文）】\n" + "\n".join(lines))
    return "\n".join(parts)


def load_env_map():
    env = {}
    if not os.path.exists(ENV_PATH):
        return env
    try:
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except Exception:
        pass
    return env


def load_api_key():
    env = load_env_map()
    key = env.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DASHSCOPE_API_KEY not found in " + ENV_PATH)
    return key


def load_gemini_config():
    env = load_env_map()
    return {
        "api_key": env.get("GEMINI_API_KEY", "").strip(),
        "tunnel_host": env.get("GEMINI_TUNNEL_HOST", "127.0.0.1").strip() or "127.0.0.1",
        "tunnel_port": int(env.get("GEMINI_TUNNEL_PORT", "18443") or "18443"),
    }


_TUNNEL_CHECK_CACHE = {"ts": 0.0, "ok": False}


def check_gemini_tunnel():
    now = time.time()
    if now - _TUNNEL_CHECK_CACHE["ts"] < 5.0:
        return _TUNNEL_CHECK_CACHE["ok"]
    cfg = load_gemini_config()
    ok = False
    try:
        s = socket.create_connection((cfg["tunnel_host"], cfg["tunnel_port"]), timeout=0.35)
        s.close()
        ok = True
    except Exception:
        ok = False
    _TUNNEL_CHECK_CACHE["ts"] = now
    _TUNNEL_CHECK_CACHE["ok"] = ok
    return ok


class KeepAliveHTTPSPool:
    """Thread-safe persistent HTTPS connection pool with optional SSH-tunnel SNI override."""

    def __init__(self, target_host, target_port=443, connect_host=None, connect_port=None, timeout=25.0):
        self.target_host = target_host
        self.target_port = int(target_port)
        self.connect_host = connect_host or target_host
        self.connect_port = int(connect_port or target_port)
        self.timeout = float(timeout)
        self._ctx = ssl.create_default_context()
        self._pool = queue.LifoQueue(maxsize=6)

    def _new_conn(self):
        if self.connect_host != self.target_host or self.connect_port != self.target_port:
            chost = self.connect_host
            cport = self.connect_port
            thost = self.target_host

            class _TunnelConn(http.client.HTTPSConnection):
                def connect(inner_self):
                    sock = socket.create_connection((chost, cport), inner_self.timeout)
                    try:
                        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    except Exception:
                        pass
                    inner_self.sock = inner_self._context.wrap_socket(sock, server_hostname=thost)

            return _TunnelConn(self.target_host, self.target_port, timeout=self.timeout, context=self._ctx)
        return http.client.HTTPSConnection(self.target_host, self.target_port, timeout=self.timeout, context=self._ctx)

    def acquire(self):
        while True:
            try:
                conn, ts = self._pool.get_nowait()
            except queue.Empty:
                return self._new_conn(), False
            if (time.time() - ts) > 50.0 or conn.sock is None:
                try:
                    conn.close()
                except Exception:
                    pass
                continue
            return conn, True

    def release(self, conn):
        if conn is None or conn.sock is None:
            return
        try:
            self._pool.put_nowait((conn, time.time()))
        except queue.Full:
            try:
                conn.close()
            except Exception:
                pass

    def post_json(self, path, headers, payload, timeout=None):
        body = json.dumps(payload).encode("utf-8")
        hdrs = dict(headers)
        hdrs.setdefault("Host", self.target_host)
        hdrs.setdefault("Content-Type", "application/json")
        hdrs.setdefault("Connection", "keep-alive")
        for attempt in range(2):
            conn, reused = self.acquire()
            if timeout is not None:
                conn.timeout = timeout
            try:
                conn.request("POST", path, body=body, headers=hdrs)
                resp = conn.getresponse()
                raw = resp.read()
                status = resp.status
                if status == 200 and not resp.will_close:
                    self.release(conn)
                else:
                    conn.close()
                if status != 200:
                    raise RuntimeError("HTTP {}: {}".format(status, raw.decode("utf-8", "replace")[:260]))
                return json.loads(raw.decode("utf-8"))
            except (http.client.HTTPException, OSError, BrokenPipeError):
                try:
                    conn.close()
                except Exception:
                    pass
                if reused and attempt == 0:
                    continue
                raise

    def post_sse(self, path, headers, payload, timeout=None):
        body = json.dumps(payload).encode("utf-8")
        hdrs = dict(headers)
        hdrs.setdefault("Host", self.target_host)
        hdrs.setdefault("Content-Type", "application/json")
        hdrs.setdefault("Connection", "keep-alive")
        conn = None
        resp = None
        for attempt in range(2):
            conn, reused = self.acquire()
            if timeout is not None:
                conn.timeout = timeout
            try:
                conn.request("POST", path, body=body, headers=hdrs)
                resp = conn.getresponse()
                break
            except (http.client.HTTPException, OSError, BrokenPipeError):
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
                if reused and attempt == 0:
                    continue
                raise
        try:
            if resp.status != 200:
                err = resp.read().decode("utf-8", "replace")[:260]
                raise RuntimeError("HTTP {}: {}".format(resp.status, err))
            completed = False
            while True:
                line = resp.readline()
                if not line:
                    completed = True
                    break
                s = line.decode("utf-8", "ignore").strip()
                if not s.startswith("data:"):
                    continue
                if s == "data: [DONE]":
                    try:
                        resp.read()
                    except Exception:
                        pass
                    completed = True
                    break
                try:
                    yield json.loads(s[5:].strip())
                except Exception:
                    continue
            if completed and not resp.will_close:
                self.release(conn)
                conn = None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


DASHSCOPE_POOL = KeepAliveHTTPSPool(DASHSCOPE_HOST, 443, timeout=25.0)
_GEMINI_POOL_LOCK = threading.Lock()
_GEMINI_POOL_STATE = {"key": None, "pool": None}


def get_gemini_pool():
    cfg = load_gemini_config()
    endpoint_key = (cfg["tunnel_host"], cfg["tunnel_port"])
    with _GEMINI_POOL_LOCK:
        if _GEMINI_POOL_STATE["pool"] is None or _GEMINI_POOL_STATE["key"] != endpoint_key:
            _GEMINI_POOL_STATE["pool"] = KeepAliveHTTPSPool(
                GEMINI_TARGET_HOST, 443,
                connect_host=cfg["tunnel_host"],
                connect_port=cfg["tunnel_port"],
                timeout=25.0,
            )
            _GEMINI_POOL_STATE["key"] = endpoint_key
        return _GEMINI_POOL_STATE["pool"], cfg


def ensure_audio_mixer(ctrl):
    vol = int(ctrl.state.get("speaker_vol", 80))
    cmds = [
        ["amixer", "-c", "Device", "sset", "Mic", "playback", "0%", "mute"],
        ["amixer", "-c", "Device", "sset", "Mic", "capture", "95%", "cap"],
        ["amixer", "-c", "Device", "sset", "Speaker", "{}%".format(vol), "unmute"],
    ]
    for c in cmds:
        subprocess.run(c, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        env = dict(os.environ)
        env["XDG_RUNTIME_DIR"] = "/run/user/1000"
        out = subprocess.check_output(["pactl", "list", "short", "sources"], env=env, text=True, timeout=3)
        for line in out.splitlines():
            if ".monitor" not in line and ("Solid_State" in line or "USB_PnP" in line):
                src = line.split()[1]
                subprocess.run(["pactl", "set-source-volume", src, "95%"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                break
    except Exception:
        pass


def read_wonderecho():
    try:
        with SMBus(1) as bus:
            res = bus.read_i2c_block_data(WONDERECHO_ADDR, ASR_RESULT_ADDR, 1)
            return res[0] if res else 0
    except Exception:
        return 0


def pct_to_pulse(sid, pct):
    lo, hi = SERVO_BOUNDS[sid]
    p = max(0.0, min(100.0, float(pct))) / 100.0
    return int(round(lo + (hi - lo) * p))


def run_chassis_tool(ctrl, action, distance_cm=40, angle_deg=90):
    if action == "stop":
        ctrl.stop_wheels()
        return {"ok": True, "action": "stop"}
    if ctrl.wheels_locked:
        return {"ok": False, "reason": "轮子当前已锁定，请先说离线口令执行动作二十七解锁底盘"}
    mv = ctrl.read_battery_mv()
    if mv and mv < 6700:
        return {"ok": False, "reason": "电量偏低({}V)，暂不移动轮子".format(round(mv / 1000.0, 2))}

    ctrl.cancel_event.clear()
    dist_cm = max(10.0, min(200.0, float(distance_cm or 40.0)))
    ang_deg = max(15.0, min(1800.0, float(angle_deg or 90.0)))

    if action == "forward":
        ok = ctrl.drive_forward(dist_cm, check_obstacle=True)
        d = ctrl.read_sonar_median(3)
        return {"ok": ok, "action": "forward", "target_cm": dist_cm, "front_cm": round(d / 10.0, 1) if d else None}
    elif action == "avoid_forward":
        ok = ctrl.drive_avoid_forward(dist_cm)
        d = ctrl.read_sonar_median(3)
        return {"ok": ok, "action": "avoid_forward", "target_cm": dist_cm, "front_cm": round(d / 10.0, 1) if d else None}
    elif action == "backward":
        ok = ctrl.drive_backward(dist_cm)
        return {"ok": ok, "action": "backward", "target_cm": dist_cm}
    elif action == "strafe_left":
        ok = ctrl.drive_strafe("left", dist_cm)
        return {"ok": ok, "action": "strafe_left", "target_cm": dist_cm}
    elif action == "strafe_right":
        ok = ctrl.drive_strafe("right", dist_cm)
        return {"ok": ok, "action": "strafe_right", "target_cm": dist_cm}
    elif action == "turn_left":
        ok = ctrl.drive_turn("left", ang_deg)
        return {"ok": ok, "action": "turn_left", "turned_deg": ang_deg, "note": "底盘单次最多旋转1800度(5圈)"}
    elif action == "turn_right":
        ok = ctrl.drive_turn("right", ang_deg)
        return {"ok": ok, "action": "turn_right", "turned_deg": ang_deg, "note": "底盘单次最多旋转1800度(5圈)"}
    return {"ok": False, "error": "unknown chassis action " + str(action)}


def run_arm_tool(ctrl, action, count=None, speed="normal"):
    ctrl.cancel_event.clear()
    speed_scale = {"slow": 1.45, "normal": 1.0, "fast": 0.62}.get(speed or "normal", 1.0)
    reps = max(1, min(15, int(count))) if count is not None else None

    if action == "rest":
        ctrl.rest_arm()
        return {"ok": True, "action": "rest"}
    elif action == "wave_hello":
        n = reps if reps is not None else 3
        ms = max(140, int(260 * speed_scale))
        ctrl.move_arm(650, s6=1500, s5=1350, s4=1950, s3=1100, s1=2200); time.sleep(0.7)
        for _ in range(n):
            ctrl.move_arm(ms, s6=1360, s1=2280); time.sleep(ms / 1000.0 + 0.05)
            ctrl.move_arm(ms, s6=1640, s1=1600); time.sleep(ms / 1000.0 + 0.05)
        ctrl.rest_arm()
        return {"ok": True, "action": "wave_hello", "count": n, "speed": speed}
    elif action == "nod":
        n = reps if reps is not None else 3
        ms = max(150, int(280 * speed_scale))
        ctrl.move_arm(450, s5=1200, s4=2100, s3=1180); time.sleep(0.5)
        for _ in range(n):
            ctrl.move_arm(ms, s3=720); time.sleep(ms / 1000.0 + 0.05)
            ctrl.move_arm(ms, s3=1260); time.sleep(ms / 1000.0 + 0.05)
        ctrl.rest_arm()
        return {"ok": True, "action": "nod", "count": n, "speed": speed}
    elif action == "shake_head":
        n = reps if reps is not None else 3
        ms = max(160, int(300 * speed_scale))
        ctrl.move_arm(450, s5=1150, s4=2150, s3=950); time.sleep(0.5)
        for _ in range(n):
            ctrl.move_arm(ms, s6=1200); time.sleep(ms / 1000.0 + 0.05)
            ctrl.move_arm(ms, s6=1800); time.sleep(ms / 1000.0 + 0.05)
        ctrl.rest_arm()
        return {"ok": True, "action": "shake_head", "count": n, "speed": speed}
    elif action == "claw_grab":
        n = reps if reps is not None else 5
        ms = max(100, int(140 * speed_scale))
        ctrl.move_arm(450, s6=1500, s5=1250, s4=2050, s3=1050, s1=2280); time.sleep(0.5)
        for _ in range(n):
            ctrl.move_arm(ms, s1=1500); time.sleep(ms / 1000.0 + 0.04)
            ctrl.move_arm(ms, s1=2280); time.sleep(ms / 1000.0 + 0.04)
        ctrl.rest_arm()
        return {"ok": True, "action": "claw_grab", "count": n, "speed": speed}
    elif action == "look_left":
        ctrl.move_arm(700, s6=1950, s5=1050, s4=2200, s3=900); time.sleep(0.75)
        return {"ok": True, "action": "look_left"}
    elif action == "look_right":
        ctrl.move_arm(700, s6=1050, s5=1050, s4=2200, s3=900); time.sleep(0.75)
        return {"ok": True, "action": "look_right"}
    elif action == "look_center":
        ctrl.rest_arm()
        return {"ok": True, "action": "look_center"}
    elif action == "dance_short":
        n = min(4, reps if reps is not None else 1)
        ctrl._arm_dance(6.0 * n)
        ctrl.set_rgb(0, 200, 100)
        return {"ok": True, "action": "dance_short", "count": n}
    return {"ok": False, "error": "unknown action " + str(action)}


def run_free_servos_tool(ctrl, mode, targets=None, servo_id=None, pos_a=20, pos_b=85, repeat=3, duration_ms=400, return_rest=True):
    ms = max(120, min(1500, int(duration_ms or 400)))
    if mode == "pose":
        if not isinstance(targets, dict) or not targets:
            return {"ok": False, "error": "targets required for pose mode"}
        kw = {}
        applied = {}
        for k, pct in targets.items():
            sid = int(str(k).replace("s", ""))
            if sid not in SERVO_BOUNDS:
                continue
            pulse = pct_to_pulse(sid, pct)
            kw["s" + str(sid)] = pulse
            applied[str(sid)] = {"pct": float(pct), "pulse": pulse}
        if not kw:
            return {"ok": False, "error": "no valid servo ids (1,3,4,5,6)"}
        ctrl.move_arm(ms, **kw)
        time.sleep(ms / 1000.0 + 0.08)
        return {"ok": True, "mode": "pose", "applied": applied}
    elif mode == "oscillate":
        sid = int(servo_id or 5)
        if sid not in SERVO_BOUNDS:
            return {"ok": False, "error": "invalid servo_id"}
        reps = max(1, min(15, int(repeat or 3)))
        pa = pct_to_pulse(sid, pos_a if pos_a is not None else 15)
        pb = pct_to_pulse(sid, pos_b if pos_b is not None else 85)
        key = "s" + str(sid)
        for _ in range(reps):
            ctrl.move_arm(ms, **{key: pb}); time.sleep(ms / 1000.0 + 0.05)
            ctrl.move_arm(ms, **{key: pa}); time.sleep(ms / 1000.0 + 0.05)
        if return_rest:
            ctrl.rest_arm()
        return {"ok": True, "mode": "oscillate", "servo_id": sid, "repeat": reps, "pulse_range": [pa, pb]}
    return {"ok": False, "error": "unknown mode " + str(mode)}


def get_robot_status(ctrl):
    mv = ctrl.read_battery_mv()
    mm = ctrl.read_sonar_median(3)
    temp_c = None
    try:
        out = subprocess.check_output(["vcgencmd", "measure_temp"], text=True).strip()
        temp_c = float(out.replace("temp=", "").replace("'C", ""))
    except Exception:
        pass
    mem = load_memory()
    return {
        "battery_voltage_v": round(mv / 1000.0, 2) if mv else None,
        "cpu_temp_c": temp_c,
        "front_obstacle_cm": round(mm / 10.0, 1) if mm else None,
        "led_rgb": list(getattr(ctrl, "current_rgb", (0, 0, 0))),
        "led_color": ctrl.get_rgb_name() if hasattr(ctrl, "get_rgb_name") else "未知",
        "wheels_locked": ctrl.wheels_locked,
        "speed_level": ctrl.speed_cfg()["name"],
        "saved_long_term_facts": len(mem.get("facts", [])),
    }


def get_current_time():
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    lt = time.localtime()
    return {
        "date": time.strftime("%Y年%m月%d日", lt),
        "weekday": weekdays[lt.tm_wday],
        "time": time.strftime("%H点%M分", lt),
    }


def analyze_jpeg_with_vision(api_key, jpg_bytes, question="", source_label="机器人摄像头"):
    img = cv2.imdecode(np.frombuffer(jpg_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return {"ok": False, "error": source_label + "画面解码失败"}
    mean_luma = float(np.mean(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)))
    h, w = img.shape[:2]
    if w > 800:
        nh = int(round(h * 800.0 / w))
        small = cv2.resize(img, (800, nh))
    else:
        small = img
    ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
    if not ok:
        return {"ok": False, "error": "图像编码失败"}
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")

    prompt = (
        "你是{}视觉模块。请严格根据这张真实照片，用1到2句简短中文客观回答看到了什么。"
        "如果画面很黑/看不清或没有看到猫，就诚实说看不清或没看到，绝对禁止编造不存在的物体或动物。"
    ).format(source_label)
    if question:
        prompt += " 用户重点问：" + str(question)

    payload = {
        "model": VISION_MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
                {"type": "text", "text": prompt},
            ]
        }]
    }
    res = DASHSCOPE_POOL.post_json(
        DASHSCOPE_CHAT_PATH,
        {"Authorization": "Bearer " + api_key},
        payload,
        timeout=14.0,
    )
    desc = res["choices"][0]["message"]["content"].strip()
    return {
        "ok": True,
        "brightness_0_to_255": round(mean_luma, 1),
        "scene_description": desc,
    }


def look_camera_real(ctrl, api_key, question=""):
    try:
        jpg = urllib.request.urlopen(CAM_URL, timeout=3.0).read()
        res = analyze_jpeg_with_vision(api_key, jpg, question=question, source_label="小车前置摄像头")
        if res.get("ok"):
            sonar_mm = ctrl.read_sonar_median(3)
            res["front_obstacle_cm"] = round(sonar_mm / 10.0, 1) if sonar_mm else None
        return res
    except Exception as e:
        log("look_camera_real failed: " + str(e))
        return {"ok": False, "error": str(e)}


def hass_view_camera_real(api_key, camera="", question=""):
    try:
        jpg, item, err = HASS.get_camera_snapshot(camera)
        if err or not jpg:
            return {"ok": False, "camera": item["name"] if item else camera, "error": err or "抓拍失败"}
        res = analyze_jpeg_with_vision(api_key, jpg, question=question, source_label="家里摄像头(" + item["name"] + ")")
        res["entity_id"] = item["entity_id"]
        res["camera_name"] = item["name"]
        return res
    except Exception as e:
        log("hass_view_camera_real failed: " + str(e))
        return {"ok": False, "error": str(e)}


class SpeakerGate:
    """Global speaker-mute mutex so robot mic NEVER captures robot/web TTS or chimes."""
    def __init__(self):
        self._lock = threading.Lock()
        self._active = 0
        self._mute_until = 0.0

    def begin(self):
        with self._lock:
            self._active += 1

    def end(self, cooldown=ECHO_COOLDOWN_SEC, drain=SPEAKER_DRAIN_SEC):
        if drain > 0:
            time.sleep(drain)
        with self._lock:
            self._active = max(0, self._active - 1)
            self._mute_until = max(self._mute_until, time.time() + cooldown)

    def is_muted(self):
        with self._lock:
            return self._active > 0 or time.time() < self._mute_until


SPEAKER_GATE = SpeakerGate()


def play_local_chime(notes, volume=0.22):
    """Play a soft synthesized PCM chime locally via paplay (zero network dependency, bounded timeout)."""
    rate = 24000
    fade_samples = int(rate * 0.012)
    chunks = bytearray()
    for freq, dur in notes:
        n = max(1, int(rate * dur))
        if freq <= 0:
            chunks.extend(b"\x00\x00" * n)
            continue
        for i in range(n):
            env = 1.0
            if i < fade_samples:
                env = i / float(fade_samples)
            elif i > n - fade_samples:
                env = max(0.0, (n - i) / float(fade_samples))
            sample = int(32767 * volume * env * math.sin(2.0 * math.pi * freq * i / rate))
            chunks.extend(struct.pack("<h", sample))
    SPEAKER_GATE.begin()
    try:
        subprocess.run(
            ["paplay", "--raw", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=80"],
            input=bytes(chunks),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3.0,
        )
    except Exception:
        pass
    finally:
        SPEAKER_GATE.end(cooldown=0.45, drain=0.15)


class SmoothAudioPlayer:
    """
    Sequenced streaming audio player tied directly to global SPEAKER_GATE.
    Prevents overlapping turns from unmuting the microphone mid-sentence (eliminating self-echo).
    """
    def __init__(self, loop, on_utterance_done):
        self.loop = loop
        self.on_utterance_done = on_utterance_done
        self.q = queue.Queue()
        self.closed = False
        self.aborting = False
        self._proc_lock = threading.Lock()
        self._current_proc = None
        self._seq_lock = threading.Lock()
        self._latest_seq = 0
        self._in_utterance = False
        self._active_gates = 0
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def _gate_acquire(self):
        SPEAKER_GATE.begin()
        self._active_gates += 1

    def _gate_release(self, cooldown=ECHO_COOLDOWN_SEC, drain=SPEAKER_DRAIN_SEC):
        with self._seq_lock:
            if self._active_gates <= 0:
                return
            self._active_gates -= 1
        SPEAKER_GATE.end(cooldown=cooldown, drain=drain)

    def push(self, pcm_bytes):
        if self.closed or not pcm_bytes:
            return
        with self._seq_lock:
            if not self._in_utterance:
                self._in_utterance = True
                self._latest_seq += 1
                self._gate_acquire()
            seq = self._latest_seq
        self.q.put(("data", seq, pcm_bytes))

    def end_utterance(self):
        if self.closed:
            return
        with self._seq_lock:
            if not self._in_utterance:
                return
            self._in_utterance = False
            seq = self._latest_seq
        self.q.put(("end", seq, None))

    def is_playing_or_pending(self):
        with self._seq_lock:
            return self._in_utterance or self._active_gates > 0 or not self.q.empty() or self._current_proc is not None

    def stop(self):
        self.closed = True
        self.aborting = True
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        with self._proc_lock:
            proc = self._current_proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        self.q.put(("quit", 0, None))
        self.thread.join(timeout=2.5)
        with self._proc_lock:
            proc = self._current_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        while True:
            with self._seq_lock:
                self._in_utterance = False
                if self._active_gates <= 0:
                    break
                self._active_gates -= 1
            SPEAKER_GATE.end(cooldown=0.25, drain=0.0)

    def _spawn_paplay(self):
        proc = subprocess.Popen(
            ["paplay", "--raw", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=160"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        with self._proc_lock:
            self._current_proc = proc
        return proc

    def _finish_proc(self, proc, wait_timeout=15):
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=wait_timeout)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        finally:
            with self._proc_lock:
                if self._current_proc is proc:
                    self._current_proc = None

    def _worker(self):
        proc = None
        prebuf = bytearray()
        while True:
            kind, seq, payload = self.q.get()
            if kind == "quit":
                self._finish_proc(proc, wait_timeout=1.5)
                break
            elif kind == "data":
                if self.aborting:
                    continue
                if proc is None:
                    prebuf.extend(payload)
                    if len(prebuf) >= PREBUFFER_BYTES:
                        proc = self._spawn_paplay()
                        try:
                            proc.stdin.write(prebuf)
                            proc.stdin.flush()
                        except Exception:
                            self._finish_proc(proc, wait_timeout=1.5)
                            proc = None
                        prebuf.clear()
                else:
                    try:
                        proc.stdin.write(payload)
                    except Exception:
                        self._finish_proc(proc, wait_timeout=1.5)
                        proc = None
            elif kind == "end":
                if self.aborting:
                    self._finish_proc(proc, wait_timeout=1.5)
                    proc = None
                    prebuf.clear()
                    self._gate_release(cooldown=0.25, drain=0.0)
                    continue
                if proc is None and len(prebuf) > 0:
                    proc = self._spawn_paplay()
                    try:
                        proc.stdin.write(prebuf)
                        proc.stdin.flush()
                    except Exception:
                        pass
                    prebuf.clear()
                self._finish_proc(proc, wait_timeout=15)
                proc = None
                prebuf.clear()
                # Hold SPEAKER_GATE through hardware DAC drain + echo cooldown
                self._gate_release(cooldown=ECHO_COOLDOWN_SEC, drain=SPEAKER_DRAIN_SEC)
                with self._seq_lock:
                    is_latest = (seq == self._latest_seq) and (not self._in_utterance) and self._active_gates == 0 and self.q.empty()
                if not self.closed and is_latest:
                    self.loop.call_soon_threadsafe(self.on_utterance_done)


async def _force_close_ws(ws):
    if ws is None:
        return
    try:
        await asyncio.wait_for(ws.close(), timeout=WS_CLOSE_TIMEOUT_SEC)
    except Exception:
        pass
    try:
        transport = getattr(ws, "transport", None)
        if transport is not None and not transport.is_closing():
            transport.abort()
    except Exception:
        pass


async def run_conversation_session(ctrl, api_key, stop_event, greet_text=None, bridge=None):
    ctrl.emergency_stop()  # Stop any running offline action/visual mode first
    ctrl.cancel_event.clear()
    if bridge is not None:
        bridge.mode = "online_realtime"

    url = "wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=" + REALTIME_MODEL
    headers = {"Authorization": "Bearer " + api_key}

    state = {
        "is_speaking": False,
        "in_tool": False,
        "mute_until": 0.0,
        "last_activity": time.time(),
        "want_end": False,
        "goodbye_deadline": 0.0,
        "force_exit": False,
        "idle_exit": False,
        "exit_reason": None,
        "got_audio_in_turn": False,
    }
    loop = asyncio.get_event_loop()
    playback_done_ev = asyncio.Event()
    playback_done_ev.set()

    def on_utterance_done():
        state["mute_until"] = time.time() + ECHO_COOLDOWN_SEC
        state["is_speaking"] = False
        state["last_activity"] = time.time()
        playback_done_ev.set()
        if not state["want_end"] and not state["force_exit"]:
            ctrl.set_rgb(0, 200, 100)
        log("Speaker finished -> listening")

    player = SmoothAudioPlayer(loop, on_utterance_done)
    mic_proc = None
    ws = None

    log("Connecting to " + REALTIME_MODEL + " ...")
    ctrl.set_rgb(0, 200, 100)

    try:
        ws = await asyncio.wait_for(
            websockets.connect(
                url,
                extra_headers=headers,
                open_timeout=WS_OPEN_TIMEOUT_SEC,
                close_timeout=WS_CLOSE_TIMEOUT_SEC,
                ping_interval=15,
                ping_timeout=15,
            ),
            timeout=WS_OPEN_TIMEOUT_SEC + 5.0,
        )
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=WS_HANDSHAKE_TIMEOUT_SEC))
        log("Connected: " + str(first.get("type")))

        await asyncio.wait_for(ws.send(json.dumps({
            "type": "session.update",
            "session": {
                "modalities": ["text", "audio"],
                "instructions": build_system_prompt(ctrl, active_voice_mode="fast_realtime", channel="小车实时语音"),
                "voice": VOICE,
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "turn_detection": {
                    "type": "server_vad",
                    "threshold": 0.25,
                    "prefix_padding_ms": 300,
                    "silence_duration_ms": 650,
                    "interrupt_response": False,
                },
                "tools": TOOLS,
            }
        })), timeout=WS_SEND_TIMEOUT_SEC)
        upd = json.loads(await asyncio.wait_for(ws.recv(), timeout=WS_HANDSHAKE_TIMEOUT_SEC))
        log("Session configured: " + str(upd.get("type")))

        mic_proc = await asyncio.create_subprocess_exec(
            "parecord", "--raw", "--rate=16000", "--channels=1", "--format=s16le", "--latency-msec=120",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )

        async def safe_send(obj):
            try:
                await asyncio.wait_for(ws.send(json.dumps(obj)), timeout=WS_SEND_TIMEOUT_SEC)
                return True
            except Exception as e:
                log("WS send ended: {}: {}".format(type(e).__name__, e))
                if state["exit_reason"] is None:
                    state["exit_reason"] = "network_error"
                state["force_exit"] = True
                return False

        if greet_text:
            state["is_speaking"] = True
            state["got_audio_in_turn"] = False
            state["last_activity"] = time.time()
            playback_done_ev.clear()
            ok1 = await safe_send({
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": greet_text}]
                }
            })
            if ok1:
                await safe_send({"type": "response.create"})

        async def mic_task():
            chunk_bytes = MIC_CHUNK_BYTES
            was_muted = True
            stalled_reads = 0
            while not stop_event.is_set() and not state["force_exit"]:
                try:
                    # readexactly ensures true 200ms (5 frames/s) instead of 72 tiny 448B frames/s
                    data = await asyncio.wait_for(mic_proc.stdout.readexactly(chunk_bytes), timeout=MIC_READ_TIMEOUT_SEC)
                except asyncio.IncompleteReadError as e:
                    data = e.partial
                    if not data:
                        break
                except asyncio.TimeoutError:
                    stalled_reads += 1
                    if stalled_reads >= 3:
                        log("Mic stream stalled -> exiting session")
                        if state["exit_reason"] is None:
                            state["exit_reason"] = "network_error"
                        state["force_exit"] = True
                        break
                    continue
                stalled_reads = 0
                if not data:
                    break
                now = time.time()
                # Stay muted during AI speech, external web TTS, graceful goodbye, or echo cooldown
                if state["is_speaking"] or state["want_end"] or now < state["mute_until"] or SPEAKER_GATE.is_muted():
                    was_muted = True
                    continue
                if was_muted:
                    was_muted = False
                    if not await safe_send({"type": "input_audio_buffer.clear"}):
                        break
                ok = await safe_send({
                    "type": "input_audio_buffer.append",
                    "audio": base64.b64encode(data).decode("ascii"),
                })
                if not ok:
                    break

        async def watchdog_task():
            while not stop_event.is_set() and not state["force_exit"]:
                await asyncio.sleep(0.4)
                code = read_wonderecho()
                if code == EMERGENCY_STOP_ID or (bridge is not None and bridge.web_stop_flag.is_set()):
                    if bridge is not None:
                        bridge.web_stop_flag.clear()
                    log("STOP requested (0x09 / Web) -> emergency stop & standby")
                    ctrl.emergency_stop()
                    state["exit_reason"] = "stop"
                    state["force_exit"] = True
                    break
                now = time.time()
                if state["want_end"] and state["goodbye_deadline"] > 0 and now > state["goodbye_deadline"]:
                    log("Goodbye wait timeout -> forcing standby")
                    state["exit_reason"] = "normal"
                    state["force_exit"] = True
                    break
                if state["is_speaking"] and not state["in_tool"] and (now - state["last_activity"]) > SPEAKING_STALL_TIMEOUT_SEC:
                    log("AI response stalled ({:.0f}s) -> reconnecting/standby".format(SPEAKING_STALL_TIMEOUT_SEC))
                    state["exit_reason"] = "network_error"
                    state["force_exit"] = True
                    break
                if not state["is_speaking"] and not state["want_end"] and (now - state["last_activity"]) > IDLE_TIMEOUT_SEC:
                    log("Idle timeout ({:.0f}s) -> returning to standby (local chime)".format(IDLE_TIMEOUT_SEC))
                    state["idle_exit"] = True
                    state["exit_reason"] = "idle"
                    state["force_exit"] = True
                    break

        async def recv_task():
            try:
                async for raw in ws:
                    if stop_event.is_set() or state["force_exit"]:
                        break
                    ev = json.loads(raw)
                    etype = ev.get("type", "")

                    if etype == "input_audio_buffer.speech_started":
                        state["last_activity"] = time.time()
                        ctrl.set_rgb(0, 120, 255)
                        log("User speech started")

                    elif etype == "input_audio_buffer.speech_stopped":
                        state["last_activity"] = time.time()
                        log("User speech stopped")

                    elif etype == "conversation.item.input_audio_transcription.completed":
                        tr = ev.get("transcript", "").strip()
                        if tr:
                            log("USER: " + tr)
                            append_history("user", tr)
                            EVENT_HUB.publish("user", {"text": tr, "source": "小车实时麦"})

                    elif etype == "response.created":
                        state["is_speaking"] = True
                        state["got_audio_in_turn"] = False
                        state["last_activity"] = time.time()
                        playback_done_ev.clear()
                        ctrl.set_rgb(180, 60, 255)

                    elif etype in ("response.audio.delta", "response.output_audio.delta"):
                        b64 = ev.get("delta", "")
                        if b64:
                            state["got_audio_in_turn"] = True
                            state["last_activity"] = time.time()
                            player.push(base64.b64decode(b64))

                    elif etype in ("response.audio_transcript.done", "response.output_audio_transcript.done"):
                        tr = ev.get("transcript", "").strip()
                        if tr:
                            log("AI: " + tr)
                            append_history("assistant", tr)
                            EVENT_HUB.publish("ai", {"text": tr})

                    elif etype == "response.function_call_arguments.done":
                        name = ev.get("name")
                        call_id = ev.get("call_id")
                        raw_args = ev.get("arguments", "{}")
                        try:
                            args = json.loads(raw_args) if raw_args else {}
                        except Exception:
                            args = {}
                        log("TOOL_CALL: {}({})".format(name, args))
                        EVENT_HUB.publish("tool_call", {"name": name, "args": args})

                        if state["got_audio_in_turn"]:
                            player.end_utterance()
                            try:
                                await asyncio.wait_for(playback_done_ev.wait(), timeout=15.0)
                            except asyncio.TimeoutError:
                                log("Playback wait timeout before tool call")
                            state["got_audio_in_turn"] = False

                        state["is_speaking"] = True
                        state["in_tool"] = True
                        try:
                            if name == "look_camera":
                                result = await loop.run_in_executor(None, look_camera_real, ctrl, api_key, args.get("question", ""))
                            elif name == "move_chassis":
                                result = await loop.run_in_executor(
                                    None, run_chassis_tool, ctrl,
                                    args.get("action", "stop"),
                                    args.get("distance_cm", 40),
                                    args.get("angle_deg", 90),
                                )
                            elif name == "control_arm":
                                result = await loop.run_in_executor(
                                    None, run_arm_tool, ctrl,
                                    args.get("action", "rest"),
                                    args.get("count", None),
                                    args.get("speed", "normal"),
                                )
                            elif name == "move_arm_servos":
                                result = await loop.run_in_executor(
                                    None, run_free_servos_tool, ctrl,
                                    args.get("mode", "pose"),
                                    args.get("targets", None),
                                    args.get("servo_id", None),
                                    args.get("pos_a", 20),
                                    args.get("pos_b", 85),
                                    args.get("repeat", 3),
                                    args.get("duration_ms", 400),
                                    args.get("return_rest", True),
                                )
                            elif name == "remember_fact":
                                result = add_memory_fact(args.get("fact", ""))
                            elif name == "forget_fact":
                                result = remove_memory_fact(args.get("keyword", ""))
                            elif name == "get_robot_status":
                                result = await loop.run_in_executor(None, get_robot_status, ctrl)
                            elif name == "get_current_time":
                                result = get_current_time()
                            elif name == "set_wheel_lock":
                                locked = bool(args.get("locked", False))
                                await loop.run_in_executor(None, ctrl.set_wheels_locked, locked)
                                await loop.run_in_executor(None, ctrl.flash_rgb, 255 if locked else 0, 0 if locked else 255, 0, 2)
                                EVENT_HUB.publish("status", {"wheels_locked": locked})
                                result = {"ok": True, "wheels_locked": locked}
                            elif name == "set_led_color":
                                cmap = {
                                    "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
                                    "yellow": (255, 200, 0), "purple": (180, 0, 255),
                                    "cyan": (0, 220, 255), "white": (220, 220, 220), "off": (0, 0, 0),
                                }
                                rgb = cmap.get(args.get("color", "off"), (0, 0, 0))
                                await loop.run_in_executor(None, ctrl.set_rgb, *rgb)
                                result = {"ok": True, "color": args.get("color")}
                            elif name in ("hass_list_devices", "hass_control_device", "hass_view_camera"):
                                result = await loop.run_in_executor(None, execute_tool_sync, ctrl, api_key, name, args)
                            elif name == "end_conversation":
                                state["want_end"] = True
                                state["goodbye_deadline"] = time.time() + GOODBYE_MAX_WAIT_SEC
                                result = {"ok": True, "status": "ending_after_goodbye"}
                            else:
                                result = {"ok": False, "error": "unknown tool " + str(name)}
                        finally:
                            state["in_tool"] = False
                            state["last_activity"] = time.time()

                        log("TOOL_RESULT: " + str(result))
                        EVENT_HUB.publish("tool_result", {"name": name, "result": result})
                        ok_out = await safe_send({
                            "type": "conversation.item.create",
                            "item": {
                                "type": "function_call_output",
                                "call_id": call_id,
                                "output": json.dumps(result, ensure_ascii=False),
                            }
                        })
                        if ok_out:
                            await safe_send({"type": "response.create"})
                        else:
                            break

                    elif etype == "response.done":
                        state["last_activity"] = time.time()
                        if state["got_audio_in_turn"]:
                            player.end_utterance()
                            if state["want_end"]:
                                try:
                                    await asyncio.wait_for(playback_done_ev.wait(), timeout=GOODBYE_MAX_WAIT_SEC)
                                except asyncio.TimeoutError:
                                    pass
                                state["exit_reason"] = "normal"
                                break
                        else:
                            if not state["want_end"]:
                                outputs = ev.get("response", {}).get("output", [])
                                has_fc = any(o.get("type") == "function_call" for o in outputs)
                                if not has_fc:
                                    on_utterance_done()
                            else:
                                state["exit_reason"] = "normal"
                                break

                    elif etype == "error":
                        log("API_ERROR: " + json.dumps(ev, ensure_ascii=False))
                else:
                    if not stop_event.is_set() and not state["want_end"] and not state["force_exit"] and state["exit_reason"] is None:
                        log("WS stream closed by server")
                        state["exit_reason"] = "network_error"
            except Exception as e:
                log("WS recv ended: {}: {}".format(type(e).__name__, e))
                if state["exit_reason"] is None and not state["want_end"]:
                    state["exit_reason"] = "network_error"

        tasks = [
            asyncio.ensure_future(mic_task()),
            asyncio.ensure_future(recv_task()),
            asyncio.ensure_future(watchdog_task()),
        ]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            p.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=3.0)
        except asyncio.TimeoutError:
            log("Task teardown timeout -> forcing cleanup")

    except Exception as e:
        log("Session error: {}: {}".format(type(e).__name__, e))
        if state["exit_reason"] is None:
            state["exit_reason"] = "network_error"
    finally:
        await _force_close_ws(ws)
        player.stop()
        if mic_proc is not None and mic_proc.returncode is None:
            try:
                mic_proc.terminate()
                await asyncio.wait_for(mic_proc.wait(), timeout=2.0)
            except Exception:
                try:
                    mic_proc.kill()
                except Exception:
                    pass
        ctrl.stop_wheels()
        ctrl.set_rgb(0, 20, 40)
        if state["idle_exit"] and not stop_event.is_set():
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(None, play_local_chime, [(660, 0.12), (0, 0.04), (440, 0.16)]),
                    timeout=4.0,
                )
            except Exception:
                pass
        reason = state["exit_reason"] or ("stop" if stop_event.is_set() else ("normal" if state["want_end"] else "network_error"))
        if bridge is not None:
            bridge.mode = "standby"
        log("Session closed (reason={}).".format(reason))
    return reason


async def run_conversation_with_reconnect(ctrl, api_key, stop_event, greet_text=None, bridge=None):
    loop = asyncio.get_event_loop()
    for attempt in range(1 + MAX_RECONNECT_ATTEMPTS):
        cur_greet = (
            greet_text if attempt == 0
            else "网络刚才短暂波动，你已经自动重新连上了。用一句非常简短的话告诉主人你回来了，请继续说。"
        )
        reason = await run_conversation_session(ctrl, api_key, stop_event, greet_text=cur_greet, bridge=bridge)
        if reason in ("normal", "idle", "stop") or stop_event.is_set():
            log("Back to dual-mode standby (reason={}).".format(reason))
            return reason

        if attempt < MAX_RECONNECT_ATTEMPTS:
            log("Network drop -> auto-reconnecting ({}/{}) ...".format(attempt + 1, MAX_RECONNECT_ATTEMPTS))
            ctrl.set_rgb(255, 120, 0)
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(None, play_local_chime, [(520, 0.08), (0, 0.04), (720, 0.08)]),
                    timeout=3.0,
                )
            except Exception:
                pass
            # Brief backoff while honoring emergency STOP
            for _ in range(5):
                if stop_event.is_set() or read_wonderecho() == EMERGENCY_STOP_ID or (bridge is not None and bridge.web_stop_flag.is_set()):
                    if bridge is not None:
                        bridge.web_stop_flag.clear()
                    ctrl.emergency_stop()
                    ctrl.set_rgb(0, 20, 40)
                    log("Reconnect cancelled by STOP -> standby.")
                    return "stop"
                await asyncio.sleep(0.2)
        else:
            log("Reconnect failed after {} attempts -> network offline alert & standby.".format(MAX_RECONNECT_ATTEMPTS))
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(
                        None, play_local_chime,
                        [(520, 0.10), (0, 0.04), (400, 0.10), (0, 0.04), (300, 0.18)],
                    ),
                    timeout=4.0,
                )
            except Exception:
                pass
            ctrl.flash_rgb(255, 80, 0, times=3)
            ctrl.set_rgb(0, 20, 40)
            return "network_error"


# ==================== Web Console Chat / Audio / Bridge ====================

CHAT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": t["name"],
            "description": t["description"],
            "parameters": t["parameters"],
        },
    }
    for t in TOOLS if t.get("name") != "end_conversation"
]


def execute_tool_sync(ctrl, api_key, name, args):
    args = args or {}
    if name == "look_camera":
        return look_camera_real(ctrl, api_key, args.get("question", ""))
    elif name == "move_chassis":
        return run_chassis_tool(
            ctrl,
            args.get("action", "stop"),
            args.get("distance_cm", 40),
            args.get("angle_deg", 90),
        )
    elif name == "control_arm":
        return run_arm_tool(
            ctrl,
            args.get("action", "rest"),
            args.get("count", None),
            args.get("speed", "normal"),
        )
    elif name == "move_arm_servos":
        return run_free_servos_tool(
            ctrl,
            args.get("mode", "pose"),
            args.get("targets", None),
            args.get("servo_id", None),
            args.get("pos_a", 20),
            args.get("pos_b", 85),
            args.get("repeat", 3),
            args.get("duration_ms", 400),
            args.get("return_rest", True),
        )
    elif name == "remember_fact":
        return add_memory_fact(args.get("fact", ""))
    elif name == "forget_fact":
        return remove_memory_fact(args.get("keyword", ""))
    elif name == "get_robot_status":
        return get_robot_status(ctrl)
    elif name == "get_current_time":
        return get_current_time()
    elif name == "set_wheel_lock":
        locked = bool(args.get("locked", False))
        ctrl.set_wheels_locked(locked)
        ctrl.flash_rgb(255 if locked else 0, 0 if locked else 255, 0, times=2)
        EVENT_HUB.publish("status", {"wheels_locked": locked})
        return {"ok": True, "wheels_locked": locked}
    elif name == "set_led_color":
        cmap = {
            "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
            "yellow": (255, 200, 0), "purple": (180, 0, 255),
            "cyan": (0, 220, 255), "white": (220, 220, 220), "off": (0, 0, 0),
        }
        rgb = cmap.get(args.get("color", "off"), (0, 0, 0))
        ctrl.set_rgb(*rgb)
        return {"ok": True, "color": args.get("color")}
    elif name == "hass_list_devices":
        try:
            items = HASS.list_entities(
                domain=args.get("domain"),
                keyword=args.get("keyword"),
                only_available=bool(args.get("only_available", True)),
                limit=30,
            )
            return {"ok": True, "count": len(items), "devices": items}
        except Exception as e:
            return {"ok": False, "error": "{}: {}".format(type(e).__name__, e)}
    elif name == "hass_control_device":
        return HASS.control_device(
            target=args.get("target", ""),
            action=args.get("action", "toggle"),
            value=args.get("value", None),
        )
    elif name == "hass_view_camera":
        return hass_view_camera_real(
            api_key,
            camera=args.get("camera", ""),
            question=args.get("question", ""),
        )
    return {"ok": False, "error": "unknown tool " + str(name)}


ALL_CHAT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": t["name"],
            "description": t["description"],
            "parameters": t["parameters"],
        },
    }
    for t in TOOLS
]


def transcribe_audio_wav(api_key, wav_b64):
    payload = {
        "model": VISION_MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64," + wav_b64, "format": "wav"}},
                {
                    "type": "text",
                    "text": (
                        "请准确将这段语音转写为纯中文文本，不要添加任何解释或前缀。"
                        "注意常见家庭词：小茱窝、黑茶窝、茉莉、黑茶、客厅小白、变焦版、摄像机Y2、饮水机、鱼缸、小幻。"
                        "如果只有背景噪音、敲击声或完全无人声，只回复空字符串。"
                    ),
                },
            ],
        }],
    }
    res = DASHSCOPE_POOL.post_json(
        DASHSCOPE_CHAT_PATH,
        {"Authorization": "Bearer " + api_key},
        payload,
        timeout=15.0,
    )
    txt = (res["choices"][0]["message"].get("content") or "").strip()
    # Filter common ASR silence placeholders
    if txt in ("空", "空字符串", "静音", "无", "无人声", "。", ".", "..."):
        return ""
    return txt


def pcm16k_to_wav_b64(pcm_bytes):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm_bytes)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def pcm16_rms(pcm_bytes):
    if not pcm_bytes:
        return 0.0
    arr = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0


def synthesize_speech_pcm(api_key, text):
    """Synthesize speech using qwen3.5-omni-flash streaming audio output (24kHz mono S16LE) over Keep-Alive pool."""
    payload = {
        "model": VISION_MODEL,
        "messages": [{"role": "user", "content": "请自然清晰地原样朗读以下内容，不要增删任何字：" + text[:240]}],
        "modalities": ["text", "audio"],
        "audio": {"voice": VOICE, "format": "wav"},
        "stream": True,
    }
    pcm = bytearray()
    for j in DASHSCOPE_POOL.post_sse(DASHSCOPE_CHAT_PATH, {"Authorization": "Bearer " + api_key}, payload, timeout=18.0):
        ch = j.get("choices") or []
        if not ch:
            continue
        aud = (ch[0].get("delta") or {}).get("audio") or {}
        b64 = aud.get("data")
        if b64:
            pcm.extend(base64.b64decode(b64))
    return bytes(pcm)


class SentenceStreamSpeaker:
    """
    Streams sentence-chunked TTS sequentially into a SINGLE continuous paplay process
    while holding SPEAKER_GATE continuously across all clauses (zero gaps, zero echo).
    """

    def __init__(self, api_key, stop_check=None):
        self.api_key = api_key
        self.stop_check = stop_check
        self._q = queue.Queue()
        self._started = False
        self._thread = None
        self.first_audio_ts = None

    def push_sentence(self, text):
        text = (text or "").strip()
        if not text:
            return
        if not self._started:
            self._started = True
            self._thread = threading.Thread(target=self._worker, daemon=True)
            self._thread.start()
        self._q.put(text)

    def finish(self):
        if not self._started:
            return
        self._q.put(None)
        if self._thread is not None:
            self._thread.join(timeout=35.0)

    def _worker(self):
        SPEAKER_GATE.begin()
        proc = None
        prebuf = bytearray()
        try:
            while True:
                clause = self._q.get()
                if clause is None:
                    break
                if self.stop_check and self.stop_check():
                    break
                payload = {
                    "model": VISION_MODEL,
                    "messages": [{"role": "user", "content": "请自然清晰地原样朗读以下内容，不要增删任何字：" + clause[:240]}],
                    "modalities": ["text", "audio"],
                    "audio": {"voice": VOICE, "format": "wav"},
                    "stream": True,
                }
                first_chunk = True
                try:
                    for j in DASHSCOPE_POOL.post_sse(
                        DASHSCOPE_CHAT_PATH,
                        {"Authorization": "Bearer " + self.api_key},
                        payload,
                        timeout=18.0,
                    ):
                        if self.stop_check and self.stop_check():
                            break
                        ch = j.get("choices") or []
                        if not ch:
                            continue
                        aud = (ch[0].get("delta") or {}).get("audio") or {}
                        b64 = aud.get("data")
                        if not b64:
                            continue
                        data = base64.b64decode(b64)
                        if first_chunk and data[:4] == b"RIFF" and len(data) > 44:
                            data = data[44:]
                        first_chunk = False
                        if not data:
                            continue
                        if self.first_audio_ts is None:
                            self.first_audio_ts = time.time()
                        if proc is None:
                            prebuf.extend(data)
                            if len(prebuf) >= 3840:  # 80ms pre-buffer
                                proc = subprocess.Popen(
                                    ["paplay", "--raw", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=100"],
                                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                )
                                proc.stdin.write(prebuf)
                                proc.stdin.flush()
                                prebuf.clear()
                        else:
                            proc.stdin.write(data)
                            proc.stdin.flush()
                except Exception as e:
                    log("Clause TTS error: " + str(e))
            if proc is None and prebuf:
                proc = subprocess.Popen(
                    ["paplay", "--raw", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=100"],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                proc.stdin.write(prebuf)
                proc.stdin.flush()
            if proc is not None:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=25.0)
        except Exception as e:
            log("SentenceStreamSpeaker error: " + str(e))
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass
        finally:
            SPEAKER_GATE.end()


def stream_tts_on_robot(api_key, text, stop_check=None):
    """Stream TTS directly into paplay via Keep-Alive pool, protected by SPEAKER_GATE."""
    text = (text or "").strip()
    if not text:
        return
    sp = SentenceStreamSpeaker(api_key, stop_check=stop_check)
    sp.push_sentence(text[:260])
    sp.finish()


def pcm24k_to_wav_b64(pcm_bytes):
    if not pcm_bytes:
        return None
    if pcm_bytes[:4] == b"RIFF":
        return base64.b64encode(pcm_bytes).decode("ascii")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm_bytes)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def play_pcm_on_robot(pcm_bytes):
    if not pcm_bytes:
        return
    raw_pcm = pcm_bytes[44:] if pcm_bytes[:4] == b"RIFF" and len(pcm_bytes) > 44 else pcm_bytes
    SPEAKER_GATE.begin()
    try:
        subprocess.run(
            ["paplay", "--raw", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=120"],
            input=raw_pcm,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=25.0,
        )
    except Exception as e:
        log("Web TTS paplay error: " + str(e))
    finally:
        SPEAKER_GATE.end()


_HARD_BREAK_RE = re.compile(r"[。！？!?；;\n]")
_SOFT_BREAK_RE = re.compile(r"[，,、：:]")


def _pop_ready_clauses(buf):
    """Extract ready-to-speak clauses from streaming text buffer."""
    out = []
    while buf:
        m = _HARD_BREAK_RE.search(buf)
        if m:
            piece = buf[:m.end()].strip()
            buf = buf[m.end():]
            if piece:
                out.append(piece)
            continue
        if len(buf) >= 14:
            m2 = _SOFT_BREAK_RE.search(buf)
            if m2 and m2.end() >= 8:
                piece = buf[:m2.end()].strip()
                buf = buf[m2.end():]
                if piece:
                    out.append(piece)
                continue
        break
    return out, buf


def call_flagship_turn(ctrl, api_key, model_id, messages, allow_end=True, on_sentence=None, stop_check=None):
    """
    Streaming multi-provider LLM turn with OpenAI-compatible function calling
    (preserves Gemini 3 thought_signature extra_content) and early sentence-chunked TTS callback.
    """
    norm_id = normalize_chat_model(model_id)
    spec = CHAT_MODEL_MAP[norm_id]
    provider = spec["provider"]
    raw_model = spec["model"]

    if provider == "gemini":
        pool, gcfg = get_gemini_pool()
        gkey = gcfg.get("api_key", "")
        if not gkey:
            raise RuntimeError("未配置 GEMINI_API_KEY（请检查 /home/pi/.masterpi_voice.env）")
        path = GEMINI_CHAT_PATH
        headers = {"Authorization": "Bearer " + gkey}
    else:
        pool = DASHSCOPE_POOL
        path = DASHSCOPE_CHAT_PATH
        headers = {"Authorization": "Bearer " + api_key}

    tools_payload = ALL_CHAT_TOOLS if allow_end else CHAT_TOOLS
    reply_text = ""
    tool_trace = []
    want_end = False
    emitted_any = False

    for _ in range(5):
        payload = {
            "model": raw_model,
            "messages": messages,
            "tools": tools_payload,
            "tool_choice": "auto",
            "stream": True,
        }
        if provider == "gemini" and spec.get("effort"):
            payload["reasoning_effort"] = spec["effort"]

        content_parts = []
        tc_map = {}
        tc_order = []
        clause_buf = ""
        saw_tool = False

        for j in pool.post_sse(path, headers, payload, timeout=28.0):
            if stop_check and stop_check():
                break
            ch = j.get("choices") or []
            if not ch:
                continue
            delta = ch[0].get("delta") or {}

            tcs_delta = delta.get("tool_calls") or []
            if tcs_delta:
                saw_tool = True
                for pos, tc in enumerate(tcs_delta):
                    if tc.get("index") is not None:
                        key = ("idx", tc["index"])
                    elif tc.get("id"):
                        key = ("id", tc["id"])
                    else:
                        key = ("pos", pos)
                    if key not in tc_map:
                        tc_order.append(key)
                        tc_map[key] = {
                            "id": tc.get("id") or "call_{}".format(len(tc_order) - 1),
                            "type": tc.get("type") or "function",
                            "function": {"name": "", "arguments": ""},
                        }
                    if tc.get("id"):
                        tc_map[key]["id"] = tc["id"]
                    if tc.get("extra_content"):
                        tc_map[key]["extra_content"] = tc["extra_content"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        tc_map[key]["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        tc_map[key]["function"]["arguments"] += fn["arguments"]

            c = delta.get("content")
            if c:
                content_parts.append(c)
                if on_sentence is not None and not saw_tool:
                    clause_buf += c
                    ready, clause_buf = _pop_ready_clauses(clause_buf)
                    for piece in ready:
                        on_sentence(piece)
                        emitted_any = True

        tcalls = [tc_map[k] for k in tc_order if tc_map[k]["function"]["name"]]
        full_content = "".join(content_parts).strip()

        if not tcalls:
            reply_text = full_content
            if on_sentence is not None and clause_buf.strip():
                on_sentence(clause_buf.strip())
                emitted_any = True
            messages.append({"role": "assistant", "content": reply_text})
            break

        assistant_msg = {
            "role": "assistant",
            "content": full_content if full_content else (None if provider == "gemini" else ""),
            "tool_calls": tcalls,
        }
        messages.append(assistant_msg)
        for tc in tcalls:
            fn = tc.get("function") or {}
            name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if raw_args else {}
            except Exception:
                args = {}
            log("TOOL_CALL: {}({})".format(name, args))
            EVENT_HUB.publish("tool_call", {"name": name, "args": args})
            if name == "end_conversation":
                want_end = True
                result = {"ok": True, "status": "ending_after_goodbye"}
            else:
                result = execute_tool_sync(ctrl, api_key, name, args)
            log("TOOL_RESULT: " + str(result))
            EVENT_HUB.publish("tool_result", {"name": name, "result": result})
            tool_trace.append({"name": name, "args": args, "result": result})
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", ""),
                "name": name,
                "content": json.dumps(result, ensure_ascii=False),
            })

    if not reply_text:
        reply_text = "拜拜，我先回待机休息啦。" if want_end else "执行完毕啦。"
    if on_sentence is not None and not emitted_any:
        on_sentence(reply_text)
    return reply_text, tool_trace, want_end


async def run_smart_flagship_session(ctrl, api_key, stop_event, greet_text=None, bridge=None):
    """
    High-IQ Flagship Voice Session (v2.0):
    Local adaptive RMS VAD -> qwen3.5-omni-flash ASR -> qwen-max/qwen3.5-plus Brain + Tools -> streaming Tina TTS.
    - Zero idle audio streaming over Wi-Fi (immune to WebSocket timeouts).
    - Strict half-duplex SPEAKER_GATE mutex + 0.85s cooldown (0% self-echo).
    """
    ctrl.emergency_stop()
    ctrl.cancel_event.clear()
    loop = asyncio.get_event_loop()
    model_name = bridge.get_chat_model() if bridge else CHAT_MODEL
    if bridge is not None:
        bridge.mode = "online_flagship"

    def stop_requested():
        return (
            stop_event.is_set()
            or read_wonderecho() == EMERGENCY_STOP_ID
            or (bridge is not None and bridge.web_stop_flag.is_set())
        )

    log("Starting SMART_FLAGSHIP session (brain={}) ...".format(model_name))
    session_messages = [{
        "role": "system",
        "content": build_system_prompt(ctrl, active_voice_mode="smart_flagship", active_model_id=model_name, channel="小车语音"),
    }]
    mic_proc = None
    idle_exit = False

    try:
        # Greet user immediately
        greet_say = "我在呢主人，请讲。" if greet_text else "小幻就绪啦，请讲。"
        ctrl.set_rgb(180, 60, 255)
        log("AI (旗舰): " + greet_say)
        EVENT_HUB.publish("ai", {"text": greet_say})
        await loop.run_in_executor(None, stream_tts_on_robot, api_key, greet_say, stop_requested)

        mic_proc = await asyncio.create_subprocess_exec(
            "parecord", "--raw", "--rate=16000", "--channels=1", "--format=s16le", "--latency-msec=80",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )

        frame_bytes = 3200  # 100ms @ 16kHz mono S16LE
        noise_rms = 220.0
        preroll = []
        recording = []
        speech_streak = 0
        silence_streak = 0
        in_speech = False
        last_activity = time.time()
        ctrl.set_rgb(0, 200, 100)
        log("Smart flagship listening (local VAD, brain={})".format(model_name))

        while not stop_event.is_set():
            # Honor emergency STOP (0x09 or Web button)
            if read_wonderecho() == EMERGENCY_STOP_ID or (bridge is not None and bridge.web_stop_flag.is_set()):
                if bridge is not None:
                    bridge.web_stop_flag.clear()
                log("STOP requested (0x09 / Web) -> exiting smart flagship session")
                ctrl.emergency_stop()
                break

            try:
                chunk = await asyncio.wait_for(mic_proc.stdout.readexactly(frame_bytes), timeout=3.0)
            except asyncio.IncompleteReadError as e:
                if not e.partial:
                    break
                continue
            except asyncio.TimeoutError:
                continue

            # Strictly discard audio while robot/web speaker is active or cooling down
            if SPEAKER_GATE.is_muted():
                in_speech = False
                recording.clear()
                preroll.clear()
                speech_streak = 0
                silence_streak = 0
                last_activity = time.time()
                continue

            rms = pcm16_rms(chunk)
            thresh = max(520.0, noise_rms * 2.5)

            if not in_speech:
                if (time.time() - last_activity) > IDLE_TIMEOUT_SEC:
                    log("Idle timeout ({:.0f}s) -> returning to standby (local chime)".format(IDLE_TIMEOUT_SEC))
                    idle_exit = True
                    break
                preroll.append(chunk)
                if len(preroll) > 4:
                    preroll.pop(0)
                if rms > thresh:
                    speech_streak += 1
                    if speech_streak >= 2:
                        in_speech = True
                        recording = list(preroll)
                        silence_streak = 0
                        last_activity = time.time()
                        ctrl.set_rgb(0, 120, 255)
                        log("User speech started (rms={:.0f}, thresh={:.0f})".format(rms, thresh))
                else:
                    speech_streak = 0
                    # Smoothly track ambient noise floor
                    noise_rms = noise_rms * 0.92 + rms * 0.08
                    noise_rms = max(80.0, min(900.0, noise_rms))
            else:
                recording.append(chunk)
                if rms > thresh * 0.85:
                    silence_streak = 0
                else:
                    silence_streak += 1

                # End of utterance: 0.5s silence (snappy!) or max 12s speech
                if silence_streak >= 5 or len(recording) >= 120:
                    pcm_all = b"".join(recording)
                    n_frames = len(recording)
                    in_speech = False
                    recording = []
                    preroll = []
                    speech_streak = 0
                    silence_streak = 0

                    # Ignore tiny clicks/coughs (<0.5s total including preroll)
                    if n_frames < 5:
                        ctrl.set_rgb(0, 200, 100)
                        continue

                    t_turn = time.time()
                    ctrl.set_rgb(180, 60, 255)
                    # Instant subtle local ack blip in background (0ms added latency)
                    threading.Thread(
                        target=play_local_chime, args=([(880, 0.045)], 0.11), daemon=True
                    ).start()
                    log("User speech stopped ({:.1f}s) -> ASR".format(n_frames * 0.1))
                    wav_b64 = pcm16k_to_wav_b64(pcm_all)
                    try:
                        transcript = await loop.run_in_executor(None, transcribe_audio_wav, api_key, wav_b64)
                    except Exception as e:
                        log("ASR error: {}: {}".format(type(e).__name__, e))
                        ctrl.set_rgb(0, 200, 100)
                        continue
                    t_asr = time.time() - t_turn

                    if not transcript or len(transcript.strip()) < 2:
                        log("ASR ignored empty/short noise: " + repr(transcript))
                        ctrl.set_rgb(0, 200, 100)
                        continue

                    log("USER (旗舰): " + transcript)
                    append_history("user", transcript)
                    EVENT_HUB.publish("user", {"text": transcript, "source": "小车旗舰麦"})

                    # Refresh system prompt (latest HASS roster, model & wheel lock) and keep recent turns
                    model_name = bridge.get_chat_model() if bridge else CHAT_MODEL
                    session_messages[0] = {
                        "role": "system",
                        "content": build_system_prompt(
                            ctrl, active_voice_mode="smart_flagship", active_model_id=model_name, channel="小车语音"
                        ),
                    }
                    session_messages.append({"role": "user", "content": transcript})
                    if len(session_messages) > 21:
                        session_messages = [session_messages[0]] + session_messages[-20:]

                    speaker = SentenceStreamSpeaker(api_key, stop_check=stop_requested)
                    try:
                        reply_text, _, want_end = await loop.run_in_executor(
                            None,
                            call_flagship_turn,
                            ctrl, api_key, model_name, session_messages, True,
                            speaker.push_sentence, stop_requested,
                        )
                    except Exception as e:
                        log("Flagship LLM error: {}: {}".format(type(e).__name__, e))
                        reply_text = "网络有点卡，我没连上大脑，请再说一次。"
                        want_end = False
                        speaker.push_sentence(reply_text)
                    t_llm = time.time() - t_turn - t_asr

                    append_history("assistant", reply_text)
                    EVENT_HUB.publish("ai", {"text": reply_text})

                    await loop.run_in_executor(None, speaker.finish)
                    first_audio_dt = (speaker.first_audio_ts - t_turn) if speaker.first_audio_ts else -1.0
                    log("AI ({} | asr={:.2f}s llm={:.2f}s first_audio={:.2f}s): {}".format(
                        model_name, t_asr, t_llm, first_audio_dt, reply_text
                    ))
                    last_activity = time.time()

                    if want_end:
                        log("Smart flagship goodbye completed -> standby")
                        break

                    ctrl.set_rgb(0, 200, 100)
                    log("Speaker finished -> listening")
    except Exception as e:
        log("Smart flagship session error: {}: {}".format(type(e).__name__, e))
    finally:
        if mic_proc is not None and mic_proc.returncode is None:
            try:
                mic_proc.terminate()
                await asyncio.wait_for(mic_proc.wait(), timeout=2.0)
            except Exception:
                try:
                    mic_proc.kill()
                except Exception:
                    pass
        ctrl.stop_wheels()
        ctrl.set_rgb(0, 20, 40)
        if bridge is not None:
            bridge.mode = "standby"
        if idle_exit and not stop_event.is_set():
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(None, play_local_chime, [(660, 0.12), (0, 0.04), (440, 0.16)]),
                    timeout=4.0,
                )
            except Exception:
                pass
        log("Smart flagship session closed; back to dual-mode standby.")


def _to_gemini_live_schema(obj):
    """Convert OpenAI JSON Schema to Gemini BidiGenerateContent Protobuf Schema (enum only on STRING)."""
    if not isinstance(obj, dict):
        return obj
    out = {}
    tval = str(obj.get("type", "")).upper()
    for k, v in obj.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.upper()
        elif k == "enum":
            if tval == "STRING":
                out[k] = [str(x) for x in v]
            else:
                desc = out.get("description", obj.get("description", ""))
                out["description"] = (desc + " 可选值: " + ",".join(str(x) for x in v)).strip()
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _to_gemini_live_schema(pv) for pk, pv in v.items()}
        elif k == "items" and isinstance(v, dict):
            out[k] = _to_gemini_live_schema(v)
        else:
            out[k] = v
    return out


def build_gemini_live_tools():
    decls = []
    for t in TOOLS:
        params = _to_gemini_live_schema(t.get("parameters") or {"type": "object", "properties": {}})
        d = {"name": t["name"], "description": t["description"]}
        if params.get("properties"):
            d["parameters"] = params
        decls.append(d)
    return [{"functionDeclarations": decls}]


async def run_gemini_live_session(ctrl, dashscope_key, live_model, stop_event, greet_text=None, bridge=None):
    """
    End-to-end Google Gemini Live WebSocket Session (gemini-4-live / gemini-3.8-live) via Aliyun SSH tunnel.
    - 16kHz PCM mic -> BidiGenerateContent WebSocket -> 24kHz native audio + all 13 robot/vision/HASS tools.
    - Strict half-duplex anti-echo (SPEAKER_GATE + SmoothAudioPlayer drain + 0.85s cooldown).
    """
    ctrl.emergency_stop()
    ctrl.cancel_event.clear()
    gcfg = load_gemini_config()
    gkey = gcfg.get("api_key", "")
    if not gkey:
        log("GEMINI_LIVE error: GEMINI_API_KEY missing in " + ENV_PATH)
        return "network_error"

    if bridge is not None:
        bridge.mode = "online_gemini_live"

    url = (
        "wss://{}/ws/google.ai.generativelanguage.v1beta."
        "GenerativeService.BidiGenerateContent?key={}"
    ).format(GEMINI_TARGET_HOST, gkey)

    state = {
        "is_speaking": False,
        "in_tool": False,
        "pending_tool_reply": False,
        "mute_until": 0.0,
        "last_activity": time.time(),
        "want_end": False,
        "goodbye_deadline": 0.0,
        "force_exit": False,
        "idle_exit": False,
        "exit_reason": None,
        "got_audio_in_turn": False,
        "user_tr_buf": [],
        "ai_tr_buf": [],
    }
    loop = asyncio.get_event_loop()
    playback_done_ev = asyncio.Event()
    playback_done_ev.set()

    def flush_user_transcript():
        if state["user_tr_buf"]:
            tr = "".join(state["user_tr_buf"]).strip()
            state["user_tr_buf"].clear()
            if tr:
                log("USER (Gemini Live): " + tr)
                append_history("user", tr)
                EVENT_HUB.publish("user", {"text": tr, "source": "小车 Gemini Live 麦"})

    def flush_ai_transcript():
        if state["ai_tr_buf"]:
            tr = "".join(state["ai_tr_buf"]).strip()
            state["ai_tr_buf"].clear()
            if tr:
                log("AI ({}): {}".format(live_model, tr))
                append_history("assistant", tr)
                EVENT_HUB.publish("ai", {"text": tr})

    def on_utterance_done():
        state["mute_until"] = time.time() + ECHO_COOLDOWN_SEC
        state["is_speaking"] = False
        state["last_activity"] = time.time()
        playback_done_ev.set()
        if not state["want_end"] and not state["force_exit"]:
            ctrl.set_rgb(0, 200, 100)
        log("Speaker finished -> listening (Gemini Live)")

    player = SmoothAudioPlayer(loop, on_utterance_done)
    mic_proc = None
    ws = None
    raw_sock = None

    log("Connecting to Google Live ({}) via tunnel {}:{} ...".format(
        live_model, gcfg["tunnel_host"], gcfg["tunnel_port"]
    ))
    ctrl.set_rgb(0, 200, 100)

    try:
        raw_sock = await loop.run_in_executor(
            None, socket.create_connection, (gcfg["tunnel_host"], gcfg["tunnel_port"]), WS_OPEN_TIMEOUT_SEC
        )
        try:
            raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        ssl_ctx = ssl.create_default_context()
        ws = await asyncio.wait_for(
            websockets.connect(
                url,
                sock=raw_sock,
                server_hostname=GEMINI_TARGET_HOST,
                ssl=ssl_ctx,
                open_timeout=WS_OPEN_TIMEOUT_SEC,
                close_timeout=WS_CLOSE_TIMEOUT_SEC,
                ping_interval=30,
                ping_timeout=45,
                max_size=4 * 1024 * 1024,
            ),
            timeout=WS_OPEN_TIMEOUT_SEC + 5.0,
        )
        raw_sock = None  # Owned by ws now

        live_mode_id = "gemini_live_4" if live_model == "gemini-4-live" else "gemini_live_38"
        setup_msg = {
            "setup": {
                "model": "models/" + live_model,
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_LIVE_VOICE}}
                    },
                },
                "systemInstruction": {
                    "parts": [{"text": build_system_prompt(ctrl, active_voice_mode=live_mode_id, channel="小车原生实时语音")}]
                },
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
                "tools": build_gemini_live_tools(),
            }
        }
        await asyncio.wait_for(ws.send(json.dumps(setup_msg)), timeout=WS_SEND_TIMEOUT_SEC)
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=WS_HANDSHAKE_TIMEOUT_SEC))
        log("Gemini Live configured ({}): {}".format(live_model, list(first.keys())))

        mic_proc = await asyncio.create_subprocess_exec(
            "parecord", "--raw", "--rate=16000", "--channels=1", "--format=s16le", "--latency-msec=120",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )

        async def safe_send(obj):
            try:
                await asyncio.wait_for(ws.send(json.dumps(obj)), timeout=WS_SEND_TIMEOUT_SEC)
                return True
            except Exception as e:
                log("Gemini Live WS send ended: {}: {}".format(type(e).__name__, e))
                if state["exit_reason"] is None:
                    state["exit_reason"] = "network_error"
                state["force_exit"] = True
                return False

        if greet_text:
            state["is_speaking"] = True
            state["got_audio_in_turn"] = False
            state["last_activity"] = time.time()
            playback_done_ev.clear()
            ctrl.set_rgb(180, 60, 255)
            await safe_send({
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": greet_text}]}],
                    "turnComplete": True,
                }
            })

        async def mic_task():
            chunk_bytes = MIC_CHUNK_BYTES
            stalled_reads = 0
            was_sending = False
            while not stop_event.is_set() and not state["force_exit"]:
                try:
                    data = await asyncio.wait_for(mic_proc.stdout.readexactly(chunk_bytes), timeout=MIC_READ_TIMEOUT_SEC)
                except asyncio.IncompleteReadError as e:
                    data = e.partial
                    if not data:
                        break
                except asyncio.TimeoutError:
                    stalled_reads += 1
                    if stalled_reads >= 3:
                        log("Mic stream stalled -> exiting Gemini Live")
                        if state["exit_reason"] is None:
                            state["exit_reason"] = "network_error"
                        state["force_exit"] = True
                        break
                    continue
                stalled_reads = 0
                if not data:
                    break
                now = time.time()
                muted = (
                    state["is_speaking"]
                    or state["in_tool"]
                    or state["pending_tool_reply"]
                    or state["want_end"]
                    or now < state["mute_until"]
                    or SPEAKER_GATE.is_muted()
                    or player.is_playing_or_pending()
                )
                if muted:
                    if was_sending:
                        was_sending = False
                        # Explicitly flush server-side audio stream so no speaker echo tail leaks into next turn
                        await safe_send({"realtimeInput": {"audioStreamEnd": True}})
                    continue
                was_sending = True
                ok = await safe_send({
                    "realtimeInput": {
                        "audio": {
                            "mimeType": "audio/pcm;rate=16000",
                            "data": base64.b64encode(data).decode("ascii"),
                        }
                    }
                })
                if not ok:
                    break

        async def watchdog_task():
            while not stop_event.is_set() and not state["force_exit"]:
                await asyncio.sleep(0.4)
                code = read_wonderecho()
                if code == EMERGENCY_STOP_ID or (bridge is not None and bridge.web_stop_flag.is_set()):
                    if bridge is not None:
                        bridge.web_stop_flag.clear()
                    log("STOP requested (0x09 / Web) -> emergency stop & standby")
                    ctrl.emergency_stop()
                    state["exit_reason"] = "stop"
                    state["force_exit"] = True
                    break
                now = time.time()
                if state["want_end"] and state["goodbye_deadline"] > 0 and now > state["goodbye_deadline"]:
                    log("Goodbye wait timeout -> forcing standby")
                    state["exit_reason"] = "normal"
                    state["force_exit"] = True
                    break
                if state["is_speaking"] and not state["in_tool"] and (now - state["last_activity"]) > SPEAKING_STALL_TIMEOUT_SEC:
                    log("Gemini Live response stalled ({:.0f}s) -> reconnecting/standby".format(SPEAKING_STALL_TIMEOUT_SEC))
                    state["exit_reason"] = "network_error"
                    state["force_exit"] = True
                    break
                if not state["is_speaking"] and not state["want_end"] and (now - state["last_activity"]) > IDLE_TIMEOUT_SEC:
                    log("Idle timeout ({:.0f}s) -> returning to standby (local chime)".format(IDLE_TIMEOUT_SEC))
                    state["idle_exit"] = True
                    state["exit_reason"] = "idle"
                    state["force_exit"] = True
                    break

        async def recv_task():
            try:
                async for raw in ws:
                    if stop_event.is_set() or state["force_exit"]:
                        break
                    ev = json.loads(raw)

                    if "toolCall" in ev:
                        flush_user_transcript()
                        fcs = ev["toolCall"].get("functionCalls") or []
                        if state["got_audio_in_turn"]:
                            player.end_utterance()
                            try:
                                await asyncio.wait_for(playback_done_ev.wait(), timeout=15.0)
                            except asyncio.TimeoutError:
                                pass
                            state["got_audio_in_turn"] = False

                        state["is_speaking"] = True
                        state["in_tool"] = True
                        state["pending_tool_reply"] = True
                        state["last_activity"] = time.time()
                        ctrl.set_rgb(180, 60, 255)
                        func_resps = []
                        try:
                            for fc in fcs:
                                name = fc.get("name", "")
                                call_id = fc.get("id", "")
                                args = fc.get("args") or {}
                                log("TOOL_CALL: {}({})".format(name, args))
                                EVENT_HUB.publish("tool_call", {"name": name, "args": args})
                                if name == "end_conversation":
                                    state["want_end"] = True
                                    state["goodbye_deadline"] = time.time() + GOODBYE_MAX_WAIT_SEC
                                    result = {"ok": True, "status": "ending_after_goodbye"}
                                else:
                                    result = await loop.run_in_executor(
                                        None, execute_tool_sync, ctrl, dashscope_key, name, args
                                    )
                                log("TOOL_RESULT: " + str(result))
                                EVENT_HUB.publish("tool_result", {"name": name, "result": result})
                                func_resps.append({
                                    "id": call_id,
                                    "name": name,
                                    "response": {"result": result},
                                })
                        finally:
                            state["in_tool"] = False
                            state["last_activity"] = time.time()

                        if not await safe_send({"toolResponse": {"functionResponses": func_resps}}):
                            break

                    if "serverContent" in ev:
                        sc = ev["serverContent"]
                        it = sc.get("inputTranscription")
                        if it and it.get("text"):
                            state["user_tr_buf"].append(it["text"])
                            state["last_activity"] = time.time()
                            if not state["is_speaking"]:
                                ctrl.set_rgb(0, 120, 255)

                        ot = sc.get("outputTranscription")
                        if ot and ot.get("text"):
                            state["ai_tr_buf"].append(ot["text"])
                            state["last_activity"] = time.time()

                        mt = sc.get("modelTurn") or {}
                        parts = mt.get("parts") or []
                        for p in parts:
                            if "inlineData" in p:
                                b64 = p["inlineData"].get("data", "")
                                if b64:
                                    flush_user_transcript()
                                    if not state["got_audio_in_turn"]:
                                        state["is_speaking"] = True
                                        state["pending_tool_reply"] = False
                                        state["got_audio_in_turn"] = True
                                        playback_done_ev.clear()
                                        ctrl.set_rgb(180, 60, 255)
                                    state["last_activity"] = time.time()
                                    player.push(base64.b64decode(b64))

                        if sc.get("turnComplete"):
                            state["last_activity"] = time.time()
                            flush_user_transcript()
                            flush_ai_transcript()
                            if state["got_audio_in_turn"]:
                                state["got_audio_in_turn"] = False
                                state["pending_tool_reply"] = False
                                player.end_utterance()
                                if state["want_end"]:
                                    try:
                                        await asyncio.wait_for(playback_done_ev.wait(), timeout=GOODBYE_MAX_WAIT_SEC)
                                    except asyncio.TimeoutError:
                                        pass
                                    state["exit_reason"] = "normal"
                                    break
                            elif state["pending_tool_reply"] or state["in_tool"]:
                                # Gemini Live sends an empty turnComplete right alongside toolCall; stay muted for tool answer
                                pass
                            elif state["want_end"]:
                                state["exit_reason"] = "normal"
                                break
                            else:
                                on_utterance_done()

                    if "goAway" in ev:
                        log("Gemini Live goAway received -> reconnecting")
                        state["exit_reason"] = "network_error"
                        state["force_exit"] = True
                        break
                else:
                    if not stop_event.is_set() and not state["want_end"] and not state["force_exit"] and state["exit_reason"] is None:
                        log("Gemini Live WS closed by server")
                        state["exit_reason"] = "network_error"
            except Exception as e:
                log("Gemini Live recv ended: {}: {}".format(type(e).__name__, e))
                if state["exit_reason"] is None and not state["want_end"]:
                    state["exit_reason"] = "network_error"

        tasks = [
            asyncio.ensure_future(mic_task()),
            asyncio.ensure_future(recv_task()),
            asyncio.ensure_future(watchdog_task()),
        ]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            p.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=3.0)
        except asyncio.TimeoutError:
            log("Gemini Live teardown timeout -> forcing cleanup")

    except Exception as e:
        log("Gemini Live session error: {}: {}".format(type(e).__name__, e))
        if state["exit_reason"] is None:
            state["exit_reason"] = "network_error"
    finally:
        await _force_close_ws(ws)
        if raw_sock is not None:
            try:
                raw_sock.close()
            except Exception:
                pass
        player.stop()
        if mic_proc is not None and mic_proc.returncode is None:
            try:
                mic_proc.terminate()
                await asyncio.wait_for(mic_proc.wait(), timeout=2.0)
            except Exception:
                try:
                    mic_proc.kill()
                except Exception:
                    pass
        ctrl.stop_wheels()
        ctrl.set_rgb(0, 20, 40)
        if state["idle_exit"] and not stop_event.is_set():
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(None, play_local_chime, [(660, 0.12), (0, 0.04), (440, 0.16)]),
                    timeout=4.0,
                )
            except Exception:
                pass
        reason = state["exit_reason"] or ("stop" if stop_event.is_set() else ("normal" if state["want_end"] else "network_error"))
        if bridge is not None:
            bridge.mode = "standby"
        log("Gemini Live session closed (reason={}).".format(reason))
    return reason


async def run_gemini_live_with_reconnect(ctrl, dashscope_key, live_model, stop_event, greet_text=None, bridge=None):
    loop = asyncio.get_event_loop()
    for attempt in range(1 + MAX_RECONNECT_ATTEMPTS):
        cur_greet = (
            greet_text if attempt == 0
            else "网络刚才短暂波动，你已经自动重新连上了。用一句非常简短的话告诉主人你回来了，请继续说。"
        )
        reason = await run_gemini_live_session(
            ctrl, dashscope_key, live_model, stop_event, greet_text=cur_greet, bridge=bridge
        )
        if reason in ("normal", "idle", "stop") or stop_event.is_set():
            log("Back to dual-mode standby (reason={}).".format(reason))
            return reason

        if attempt < MAX_RECONNECT_ATTEMPTS:
            log("Gemini Live drop -> auto-reconnecting ({}/{}) ...".format(attempt + 1, MAX_RECONNECT_ATTEMPTS))
            ctrl.set_rgb(255, 120, 0)
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(None, play_local_chime, [(520, 0.08), (0, 0.04), (720, 0.08)]),
                    timeout=3.0,
                )
            except Exception:
                pass
            for _ in range(5):
                if stop_event.is_set() or read_wonderecho() == EMERGENCY_STOP_ID or (bridge is not None and bridge.web_stop_flag.is_set()):
                    if bridge is not None:
                        bridge.web_stop_flag.clear()
                    ctrl.emergency_stop()
                    ctrl.set_rgb(0, 20, 40)
                    log("Gemini Live reconnect cancelled by STOP -> standby.")
                    return "stop"
                await asyncio.sleep(0.2)
        else:
            log("Gemini Live reconnect failed after {} attempts -> alert & standby.".format(MAX_RECONNECT_ATTEMPTS))
            try:
                await asyncio.wait_for(
                    loop.run_in_executor(
                        None, play_local_chime,
                        [(520, 0.10), (0, 0.04), (400, 0.10), (0, 0.04), (300, 0.18)],
                    ),
                    timeout=4.0,
                )
            except Exception:
                pass
            ctrl.flash_rgb(255, 80, 0, times=3)
            ctrl.set_rgb(0, 20, 40)
            return "network_error"


async def run_voice_session_router(ctrl, api_key, stop_event, greet_text=None, bridge=None):
    vmode = bridge.get_voice_mode() if bridge else DEFAULT_VOICE_MODE
    if vmode == "fast_realtime":
        return await run_conversation_with_reconnect(ctrl, api_key, stop_event, greet_text=greet_text, bridge=bridge)
    if vmode in GEMINI_LIVE_MODE_MODELS:
        return await run_gemini_live_with_reconnect(
            ctrl, api_key, GEMINI_LIVE_MODE_MODELS[vmode], stop_event, greet_text=greet_text, bridge=bridge
        )
    return await run_smart_flagship_session(ctrl, api_key, stop_event, greet_text=greet_text, bridge=bridge)


def read_wifi_info():
    info = {"ssid": None, "freq": None, "bit_rate": None, "signal_dbm": None}
    try:
        out = subprocess.check_output(["/sbin/iwconfig", "wlan0"], text=True, stderr=subprocess.DEVNULL, timeout=2)
        m = re.search(r'ESSID:"([^"]+)"', out)
        if m:
            info["ssid"] = m.group(1)
        m = re.search(r"Frequency:([0-9.]+\s*GHz)", out)
        if m:
            info["freq"] = m.group(1)
        m = re.search(r"Bit Rate=([0-9.]+\s*\S+)", out)
        if m:
            info["bit_rate"] = m.group(1)
        m = re.search(r"Signal level=(-?\d+)\s*dBm", out)
        if m:
            info["signal_dbm"] = int(m.group(1))
    except Exception:
        pass
    return info


class RuntimeBridge:
    def __init__(self, ctrl, loop):
        self.ctrl = ctrl
        self.loop = loop
        self.hass = HASS
        self.event_hub = EVENT_HUB
        self.mode = "standby"
        self.started_at = time.time()
        self.chat_lock = threading.Lock()
        self.web_start_realtime_flag = threading.Event()
        self.web_stop_flag = threading.Event()

    def analyze_hass_camera(self, entity_id, question=""):
        api_key = load_api_key()
        return hass_view_camera_real(api_key, camera=entity_id, question=question)

    def log(self, msg):
        log(msg)

    def get_voice_mode(self):
        vm = self.ctrl.state.get("voice_mode", DEFAULT_VOICE_MODE)
        return vm if vm in AVAILABLE_VOICE_MODES else DEFAULT_VOICE_MODE

    def set_voice_mode(self, mode):
        if mode not in AVAILABLE_VOICE_MODES:
            return {"ok": False, "error": "Unsupported voice_mode: " + str(mode)}
        self.ctrl.state["voice_mode"] = mode
        self.ctrl._save_state()
        log("CONFIG voice_mode -> " + mode)
        return {"ok": True, "voice_mode": mode}

    def get_chat_model(self):
        return normalize_chat_model(self.ctrl.state.get("chat_model", CHAT_MODEL))

    def set_chat_model(self, model):
        norm = LEGACY_MODEL_ALIASES.get(str(model or "").strip(), str(model or "").strip())
        if norm not in CHAT_MODEL_MAP:
            return {"ok": False, "error": "Unsupported chat_model: " + str(model)}
        self.ctrl.state["chat_model"] = norm
        self.ctrl._save_state()
        log("CONFIG chat_model -> " + norm)
        return {"ok": True, "chat_model": norm}

    def request_realtime_start(self):
        if self.mode in ("online_realtime", "online_flagship", "online_gemini_live"):
            return False, "小车已经在连续语音对话中"
        self.web_stop_flag.clear()
        self.web_start_realtime_flag.set()
        vm = self.get_voice_mode()
        if vm == "smart_flagship":
            label = "多脑旗舰模式({})".format(self.get_chat_model())
        elif vm in GEMINI_LIVE_MODE_MODELS:
            label = "Google 隧道原生实时({})".format(GEMINI_LIVE_MODE_MODELS[vm])
        else:
            label = "阿里百炼直连实时"
        log("WEB_TRIGGER -> starting Pi voice session ({})".format(vm))
        return True, "已触发唤醒小车语音（{}），等绿灯亮起直接说话即可".format(label)

    def request_stop_all(self):
        self.web_start_realtime_flag.clear()
        self.web_stop_flag.set()
        self.ctrl.emergency_stop()
        log("WEB_EMERGENCY_STOP completed")

    def get_full_status(self):
        st = get_robot_status(self.ctrl)
        st["mode"] = self.mode
        st["voice_mode"] = self.get_voice_mode()
        st["chat_model"] = self.get_chat_model()
        st["available_voice_modes"] = list(AVAILABLE_VOICE_MODES)
        st["voice_mode_catalog"] = VOICE_MODE_CATALOG
        st["available_chat_models"] = list(AVAILABLE_CHAT_MODELS)
        st["chat_model_catalog"] = CHAT_MODEL_CATALOG
        st["uptime_sec"] = int(time.time() - self.started_at)
        st["wifi"] = read_wifi_info()
        st["speaker_vol"] = int(self.ctrl.state.get("speaker_vol", 80))
        st["hass_configured"] = self.hass.is_configured()
        gcfg = load_gemini_config()
        st["gemini_configured"] = bool(gcfg.get("api_key"))
        st["gemini_tunnel_ok"] = check_gemini_tunnel() if st["gemini_configured"] else False
        return st

    def get_memory(self):
        return load_memory()

    def add_fact(self, fact):
        res = add_memory_fact(fact)
        log("WEB_MEMORY_ADD: " + str(res))
        return res

    def remove_fact(self, keyword):
        res = remove_memory_fact(keyword)
        log("WEB_MEMORY_DEL: " + str(res))
        return res

    def clear_history(self):
        res = clear_memory_history()
        log("WEB_HISTORY_CLEAR: " + str(res))
        return res

    def get_recent_logs(self, limit=120):
        if not os.path.exists(LOG_FILE):
            return []
        try:
            with open(LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
                return [l.rstrip("\n") for l in f.readlines()[-limit:]]
        except Exception:
            return []

    def run_chassis(self, action, dist=40, angle=90):
        res = run_chassis_tool(self.ctrl, action, dist, angle)
        log("WEB_CHASSIS: {} -> {}".format(action, res))
        return res

    def run_arm_action(self, action, count=None, speed="normal"):
        res = run_arm_tool(self.ctrl, action, count, speed)
        log("WEB_ARM_ACTION: {} -> {}".format(action, res))
        return res

    def run_arm_servos(self, mode="pose", targets=None, duration_ms=350):
        res = run_free_servos_tool(self.ctrl, mode=mode, targets=targets, duration_ms=duration_ms)
        return res

    def chat_text(self, text, speak_robot=True, speak_web=False, source="网页打字"):
        with self.chat_lock:
            prev_mode = self.mode
            if self.mode == "standby":
                self.mode = "web_thinking"
            try:
                api_key = load_api_key()
                model_name = self.get_chat_model()
                log("WEB_USER ({}, {}): {}".format(source, model_name, text))
                append_history("user", text)
                EVENT_HUB.publish("user", {"text": text, "source": source})

                t0 = time.time()
                messages = [
                    {
                        "role": "system",
                        "content": build_system_prompt(
                            self.ctrl,
                            active_voice_mode=self.get_voice_mode(),
                            active_model_id=model_name,
                            channel="网页对话",
                        ),
                    },
                    {"role": "user", "content": text},
                ]
                reply_text, tool_trace, _ = call_flagship_turn(
                    self.ctrl, api_key, model_name, messages, allow_end=False
                )
                dt = round(time.time() - t0, 2)
                log("AI (Web/{} | {:.2f}s): {}".format(model_name, dt, reply_text))
                append_history("assistant", reply_text)
                EVENT_HUB.publish("ai", {"text": reply_text})

                audio_b64 = None
                if speak_robot and not speak_web:
                    threading.Thread(
                        target=stream_tts_on_robot, args=(api_key, reply_text), daemon=True
                    ).start()
                elif speak_web:
                    try:
                        pcm = synthesize_speech_pcm(api_key, reply_text)
                        audio_b64 = pcm24k_to_wav_b64(pcm)
                        if speak_robot and pcm:
                            threading.Thread(target=play_pcm_on_robot, args=(pcm,), daemon=True).start()
                    except Exception as e:
                        log("Web TTS failed: " + str(e))

                return {
                    "ok": True, "reply": reply_text, "model": model_name,
                    "latency_s": dt, "tools": tool_trace, "audio_b64": audio_b64,
                }
            except Exception as e:
                log("WEB_CHAT_ERROR: {}: {}".format(type(e).__name__, e))
                return {"ok": False, "error": "{}: {}".format(type(e).__name__, e)}
            finally:
                if self.mode == "web_thinking":
                    self.mode = prev_mode if prev_mode != "web_thinking" else "standby"

    def chat_audio(self, wav_b64, speak_robot=True, speak_web=False):
        try:
            api_key = load_api_key()
            transcript = transcribe_audio_wav(api_key, wav_b64)
            if not transcript:
                return {"ok": False, "error": "未听清语音内容，请靠近麦克风重试"}
            res = self.chat_text(transcript, speak_robot=speak_robot, speak_web=speak_web, source="网页语音")
            res["transcript"] = transcript
            return res
        except Exception as e:
            log("WEB_AUDIO_ERROR: {}: {}".format(type(e).__name__, e))
            return {"ok": False, "error": "{}: {}".format(type(e).__name__, e)}


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--direct", action="store_true", help="Start online AI conversation immediately")
    parser.add_argument("--no-web", action="store_true", help="Disable Omni-Console HTTP/HTTPS web server")
    args = parser.parse_args()

    ctrl = OfflineController(logger=log)
    ensure_audio_mixer(ctrl)
    ctrl.stop_wheels()

    stop_event = asyncio.Event()
    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    bridge = RuntimeBridge(ctrl, loop)
    if not args.no_web:
        try:
            import web_console
            web_console.start_web_servers(bridge, http_port=WEB_HTTP_PORT, https_port=WEB_HTTPS_PORT)
        except Exception as e:
            log("Web console disabled due to error: " + str(e))

    _ = read_wonderecho()

    if args.direct:
        api_key = load_api_key()
        log("READY_DIRECT_V7.3 starting online conversation immediately (mode={}, model={})".format(
            bridge.get_voice_mode(), bridge.get_chat_model()
        ))
        await run_voice_session_router(
            ctrl, api_key, stop_event,
            greet_text="用一句简短活泼的话跟主人打个招呼。",
            bridge=bridge,
        )
        ctrl.set_rgb(0, 0, 0)
        return

    g_ok = bool(load_gemini_config().get("api_key")) and check_gemini_tunnel()
    log("READY_DUALMODE_V7.3 standby (Web :{} / HTTPS :{} | HASS={} | GeminiTunnel={} | voice={} | brain={} | idle={:.0f}s)".format(
        WEB_HTTP_PORT, WEB_HTTPS_PORT,
        "ON" if HASS.is_configured() else "OFF",
        "ON" if g_ok else "OFF",
        bridge.get_voice_mode(), bridge.get_chat_model(),
        IDLE_TIMEOUT_SEC,
    ))
    ctrl.set_rgb(0, 20, 40)

    while not stop_event.is_set():
        if bridge.web_stop_flag.is_set():
            bridge.web_stop_flag.clear()
            ctrl.emergency_stop()
        if bridge.web_start_realtime_flag.is_set():
            bridge.web_start_realtime_flag.clear()
            try:
                api_key = load_api_key()
                await run_voice_session_router(
                    ctrl, api_key, stop_event,
                    greet_text="主人刚刚从网页控制台唤醒了你，用一句简短亲切的话回应他。",
                    bridge=bridge,
                )
            except Exception as e:
                log("Online AI unavailable: " + str(e))
                ctrl.flash_rgb(255, 60, 0, times=3)
            await asyncio.sleep(0.3)
            _ = read_wonderecho()
            continue

        code = read_wonderecho()
        if code != 0:
            cname = COMMAND_NAMES.get(code, "unknown")
            log("WONDERECHO_RX code=0x{:02x} ({})".format(code, cname))
            if code == EMERGENCY_STOP_ID:
                ctrl.emergency_stop()
            elif code in ONLINE_AI_IDS:
                try:
                    api_key = load_api_key()
                    await asyncio.sleep(0.5)
                    await run_voice_session_router(
                        ctrl, api_key, stop_event,
                        greet_text="主人刚刚唤醒了你，用一句简短亲切的话回应他。",
                        bridge=bridge,
                    )
                except Exception as e:
                    log("Online AI unavailable: " + str(e))
                    ctrl.flash_rgb(255, 60, 0, times=3)
                await asyncio.sleep(0.5)
                _ = read_wonderecho()
            else:
                # 100% offline instant dispatch (cancellable anytime via 0x09)
                ctrl.dispatch_async(code)
        await asyncio.sleep(0.08)

    ctrl.emergency_stop()
    ctrl.set_rgb(0, 0, 0)
    log("ASSISTANT_STOPPED")


if __name__ == "__main__":
    asyncio.get_event_loop().run_until_complete(main())
