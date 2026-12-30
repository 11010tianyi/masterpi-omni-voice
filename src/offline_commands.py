#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
MasterPi WonderEcho Complete 100-Command Offline Engine (v5 / Manual v1.2)
Covers all 99 unique command IDs (100 command words) from WonderEcho I2C 0x34 (reg 0x64).
- 0x09 (停止/停下): global highest-priority emergency stop & cancel
- 0x1A (你好) & 0xB2 (执行动作二十八): routed by assistant.py to online Bailian Realtime AI
- All remaining 96 IDs: 100% offline local execution with real-time cancel_event,
  ultrasonic collision guard, low-battery guard, and shared wheel-lock toggle.
"""
import json
import math
import os
import statistics
import subprocess
import threading
import time
import urllib.request
import yaml

try:
    from smbus2 import SMBus, i2c_msg
except ImportError:
    SMBus = None
    i2c_msg = None

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
    np = None

RPC_URL = "http://127.0.0.1:9030/"
CAM_URL = "http://127.0.0.1:8080/?action=snapshot"
DEVIATION_PATH = "/home/pi/MasterPi/Deviation.yaml"
PHOTOS_DIR = "/home/pi/masterpi_voice/photos"
STATE_PATH = "/home/pi/masterpi_voice/state.json"
RUNNING_PY_PATH = "/home/pi/MasterPi/Functions/Running.py"

WONDERECHO_ADDR = 0x34
ASR_RESULT_ADDR = 0x64
ASR_SPEAK_ADDR = 0x6E
ASR_ANNOUNCER = 0xFF

BOARD_I2C_ADDR = 0x7A
SERVO_ADDR_CMD = 40

SAFE_STOP_MM = 360
CLEAR_MM = 520
MIN_DRIVE_BATTERY_MV = 6700

# Speed presets for 0x0D (加速) / 0x0E (减速)
SPEED_LEVELS = [
    {"name": "slow", "fwd_pwm": 34, "cm_s": 16.0, "strafe_pwm": 44, "strafe_cm_s": 14.0, "turn_pwm": 45, "deg_s": 95.0},
    {"name": "normal", "fwd_pwm": 42, "cm_s": 20.5, "strafe_pwm": 50, "strafe_cm_s": 17.0, "turn_pwm": 54, "deg_s": 120.0},
    {"name": "fast", "fwd_pwm": 54, "cm_s": 27.0, "strafe_pwm": 58, "strafe_cm_s": 21.0, "turn_pwm": 62, "deg_s": 145.0},
]

# Safe servo pulse bounds (before Deviation.yaml offset)
SERVO_BOUNDS = {
    1: (1450, 2320),  # 夹子 (1500闭合 ~ 2300全张开)
    3: (620, 1400),   # 腕部/摄像头俯仰
    4: (1800, 2430),  # 小臂肘部俯仰
    5: (780, 1480),   # 大臂肩部俯仰 (从下往上第2个)
    6: (980, 2020),   # 底座水平旋转 (从下往上第1个)
}

# WonderEcho passive announcer IDs (0xFF xx)
ANN_OBSTACLE = 0x05       # 前方有障碍物
ANN_WELCOME = 0x0F        # 你好，欢迎光临
ANN_GRAB_START = 0x10     # 发现前方物品，正在抓取
ANN_GRAB_DONE = 0x12      # 抓取结束
ANN_DIGIT_BASE = 0x20     # 0x20='零' .. 0x29='九'
ANN_RED = 0x2A
ANN_GREEN = 0x2B
ANN_BLUE = 0x2C
ANN_YELLOW = 0x2D

# Complete map of all 99 unique command IDs (100 command words)
COMMAND_NAMES = {
    0x01: "前进", 0x02: "后退", 0x03: "左转", 0x04: "右转",
    0x05: "前倾", 0x06: "后仰", 0x07: "左倾", 0x08: "右倾",
    0x09: "停止/停下", 0x0A: "立正", 0x0B: "趴下", 0x0C: "坐下",
    0x0D: "加速", 0x0E: "减速", 0x0F: "抬高身体", 0x10: "降低身体",
    0x11: "叫一声", 0x12: "开灯", 0x13: "关灯", 0x14: "打开门",
    0x15: "关闭门", 0x16: "打开水泵", 0x17: "关闭水泵", 0x18: "伸出晾衣架",
    0x19: "收回晾衣架", 0x1A: "你好", 0x1B: "介绍自己", 0x1C: "露一手",
    0x1D: "走两步", 0x1E: "摇头", 0x1F: "向前扑", 0x20: "向后扑",
    0x21: "战斗模式", 0x22: "蹲下来", 0x23: "抖一抖", 0x24: "开风扇",
    0x25: "关风扇", 0x26: "转动舵机", 0x27: "亮红灯", 0x28: "亮绿灯",
    0x29: "亮蓝灯", 0x2A: "显示笑脸", 0x2B: "显示哭脸",
    0x62: "开启人脸识别", 0x63: "开启标签识别", 0x64: "开启垃圾分类",
    0x65: "开启颜色识别", 0x66: "开启巡线功能", 0x67: "开启颜色追踪",
    0x68: "开启避障功能", 0x69: "分拣红色", 0x6A: "分拣绿色",
    0x6B: "分拣蓝色", 0x6C: "跳舞", 0x6D: "俯卧撑",
    0x6E: "左脚射门", 0x6F: "右脚射门", 0x71: "扭腰",
    0x72: "仰卧起坐", 0x73: "鞠躬", 0x74: "大鹏展翅",
    0x75: "招招手", 0x76: "原地踏步", 0x77: "跌倒起立",
    0x78: "大摇大摆", 0x79: "左勾拳", 0x7A: "右勾拳",
    0x7B: "关闭玩法", 0x7C: "分拣黄色",
    0x80: "执行动作一", 0x81: "执行动作二", 0x82: "执行动作三",
    0x83: "执行动作四", 0x84: "执行动作五", 0x85: "执行动作六",
    0x86: "执行动作七", 0x87: "执行动作八", 0x88: "执行动作九",
    0x89: "执行动作十", 0xA1: "执行动作十一", 0xA2: "执行动作十二",
    0xA3: "执行动作十三", 0xA4: "执行动作十四", 0xA5: "执行动作十五",
    0xA6: "执行动作十六", 0xA7: "执行动作十七", 0xA8: "执行动作十八",
    0xA9: "执行动作十九", 0xAA: "执行动作二十", 0xAB: "执行动作二十一",
    0xAC: "执行动作二十二", 0xAD: "执行动作二十三", 0xAE: "执行动作二十四",
    0xAF: "执行动作二十五", 0xB0: "执行动作二十六", 0xB1: "执行动作二十七",
    0xB2: "执行动作二十八", 0xB3: "执行动作二十九", 0xB4: "执行动作三十",
}

ONLINE_AI_IDS = (0x1A, 0xB2)
EMERGENCY_STOP_ID = 0x09


def _load_deviation():
    try:
        with open(DEVIATION_PATH, "r", encoding="utf-8") as f:
            return yaml.load(f.read(), Loader=yaml.FullLoader) or {}
    except Exception:
        return {}


def _discover_running_func_ids():
    """Parse MasterPi Functions/Running.py to discover exact LoadFunc integer IDs."""
    mapping = {
        "RemoteControl": 0,
        "ColorDetect": 1,
        "ColorSorting": 2,
        "ColorTracking": 3,
        "VisualPatrol": 4,
        "Avoidance": 5,
    }
    try:
        if os.path.exists(RUNNING_PY_PATH):
            with open(RUNNING_PY_PATH, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()
            import re
            for m in re.finditer(r"(\d+)\s*:\s*([A-Za-z0-9_]+)", txt):
                fid = int(m.group(1))
                name = m.group(2)
                mapping[name] = fid
    except Exception:
        pass
    return mapping


class OfflineController:
    """Executes all offline WonderEcho commands safely with instant cancellation."""

    def __init__(self, logger=None):
        self.log = logger or (lambda msg: print(msg, flush=True))
        self.deviation = _load_deviation()
        self.func_ids = _discover_running_func_ids()
        self.state_lock = threading.Lock()
        self.cancel_event = threading.Event()
        self.active_thread = None
        self.active_rpc_func = False
        self.face_proc = None
        self.current_rgb = (0, 0, 0)
        self.state = self._load_state()

    def _load_state(self):
        default = {"wheels_locked": False, "speed_idx": 1, "speaker_vol": 80}
        try:
            if os.path.exists(STATE_PATH):
                with open(STATE_PATH, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    default.update(d)
        except Exception:
            pass
        return default

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
            tmp = STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=2)
            os.replace(tmp, STATE_PATH)
        except Exception:
            pass

    @property
    def wheels_locked(self):
        with self.state_lock:
            return bool(self.state.get("wheels_locked", False))

    def set_wheels_locked(self, locked):
        with self.state_lock:
            self.state["wheels_locked"] = bool(locked)
            self._save_state()
        if locked:
            self.stop_wheels()

    def speed_cfg(self):
        with self.state_lock:
            idx = max(0, min(len(SPEED_LEVELS) - 1, int(self.state.get("speed_idx", 1))))
            return SPEED_LEVELS[idx]

    # ---------- Low-level Hardware ----------
    def rpc(self, method, params=None):
        req = urllib.request.Request(
            RPC_URL,
            data=json.dumps({"jsonrpc": "2.0", "method": method, "params": params or [], "id": 1}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=2.5) as r:
            return json.loads(r.read().decode())["result"]

    def set_motors(self, v1, v2, v3, v4):
        self.rpc("SetBrushMotor", [1, int(v1), 2, int(v2), 3, int(v3), 4, int(v4)])

    def stop_wheels(self):
        try:
            self.set_motors(0, 0, 0, 0)
        except Exception:
            pass

    def read_sonar_once(self):
        try:
            ok, d, _ = self.rpc("GetSonarDistance")
            if ok and 20 <= d <= 5000:
                return d
        except Exception:
            pass
        return None

    def read_sonar_median(self, n=3):
        vals = []
        for _ in range(n):
            d = self.read_sonar_once()
            if d is not None:
                vals.append(d)
            time.sleep(0.025)
        return int(statistics.median(vals)) if vals else 0

    def read_battery_mv(self):
        try:
            ok, mv, _ = self.rpc("GetBatteryVoltage")
            return mv if ok else 0
        except Exception:
            return 0

    def set_rgb(self, r, g, b):
        r, g, b = int(r), int(g), int(b)
        self.current_rgb = (r, g, b)
        try:
            self.rpc("SetSonarRGBMode", [0])
            self.rpc("SetSonarRGB", [0, r, g, b])
            self.rpc("SetSonarRGB", [1, r, g, b])
        except Exception:
            pass

    def get_rgb_name(self):
        r, g, b = self.current_rgb
        if (r, g, b) == (0, 0, 0):
            return "关闭"
        if (r, g, b) == (0, 20, 40):
            return "暗蓝色（待机）"
        named = [
            ((255, 0, 0), "红色"),
            ((0, 255, 0), "绿色"),
            ((0, 200, 100), "绿色（聆听）"),
            ((0, 0, 255), "蓝色"),
            ((0, 120, 255), "亮蓝色（收音中）"),
            ((255, 200, 0), "黄色"),
            ((255, 180, 0), "黄色"),
            ((255, 120, 0), "橙色"),
            ((255, 80, 0), "橙色"),
            ((180, 0, 255), "紫色"),
            ((180, 60, 255), "紫色（思考/播报）"),
            ((0, 220, 255), "青色"),
            ((220, 220, 220), "白色"),
            ((255, 255, 255), "白色"),
        ]
        for rgb, label in named:
            if (r, g, b) == rgb:
                return label
        best = min(named, key=lambda item: sum((a - c) ** 2 for a, c in zip((r, g, b), item[0])))
        if sum((a - c) ** 2 for a, c in zip((r, g, b), best[0])) <= 18000:
            return best[1]
        return "RGB({},{},{})".format(r, g, b)

    def flash_rgb(self, r, g, b, times=2, on_s=0.18, off_s=0.15):
        for _ in range(times):
            if self.cancel_event.is_set():
                break
            self.set_rgb(r, g, b)
            self.sleep_c(on_s)
            self.set_rgb(0, 0, 0)
            self.sleep_c(off_s)

    def speak_wonderecho(self, ann_id, cmd_type=ASR_ANNOUNCER):
        """Trigger WonderEcho offline built-in voice broadcast via I2C 0x6E."""
        if SMBus is None:
            return
        try:
            with SMBus(1) as bus:
                bus.write_i2c_block_data(WONDERECHO_ADDR, ASR_SPEAK_ADDR, [int(cmd_type), int(ann_id)])
        except Exception:
            pass

    def move_arm(self, ms, **servos):
        if SMBus is None:
            return
        use_time = max(0, min(30000, int(ms)))
        items = []
        for k, v in servos.items():
            sid = int(k.replace("s", ""))
            lo, hi = SERVO_BOUNDS[sid]
            p = max(lo, min(hi, int(v)))
            p += int(self.deviation.get(str(sid), 0))
            p = max(500, min(2500, p))
            items.append((sid, p))
        buf = [SERVO_ADDR_CMD, len(items)] + list(use_time.to_bytes(2, "little"))
        for sid, p in items:
            buf.append(sid)
            buf.extend(list(p.to_bytes(2, "little")))
        with SMBus(1) as bus:
            try:
                bus.i2c_rdwr(i2c_msg.write(BOARD_I2C_ADDR, buf))
            except Exception:
                bus.i2c_rdwr(i2c_msg.write(BOARD_I2C_ADDR, buf))

    def rest_arm(self, ms=750):
        self.move_arm(ms, s6=1500, s5=782, s4=2413, s3=695, s1=1500)
        self.sleep_c(ms / 1000.0 + 0.05)

    def sleep_c(self, sec):
        """Cancellable sleep returning True if interrupted."""
        return self.cancel_event.wait(timeout=max(0.0, float(sec)))

    def adjust_speaker_volume(self, delta):
        with self.state_lock:
            vol = max(45, min(95, int(self.state.get("speaker_vol", 80)) + int(delta)))
            self.state["speaker_vol"] = vol
            self._save_state()
        subprocess.run(["amixer", "-c", "Device", "sset", "Speaker", "{}%".format(vol), "unmute"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            env = dict(os.environ)
            env["XDG_RUNTIME_DIR"] = "/run/user/1000"
            out = subprocess.check_output(["pactl", "list", "short", "sinks"], env=env, text=True, timeout=3)
            for line in out.splitlines():
                if "Solid_State" in line or "USB_PnP" in line:
                    sink = line.split()[1]
                    subprocess.run(["pactl", "set-sink-volume", sink, "{}%".format(vol)],
                                   env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
        except Exception:
            pass
        self.log("Speaker volume -> {}%".format(vol))
        self.flash_rgb(0, 220, 255, times=1, on_s=0.2, off_s=0.05)

    def play_offline_chirp(self):
        """Play a cheerful 3-note offline chirp on Waveshare speaker (no internet needed)."""
        try:
            import struct
            sr = 24000
            buf = bytearray()
            for freq, dur in [(784, 0.10), (0, 0.04), (988, 0.10), (0, 0.04), (1175, 0.16)]:
                n = int(sr * dur)
                for i in range(n):
                    if freq == 0:
                        val = 0
                    else:
                        env = math.sin(math.pi * i / n)
                        val = int(7000 * env * math.sin(2 * math.pi * freq * i / sr))
                    buf += struct.pack("<h", val)
            env = dict(os.environ)
            env["XDG_RUNTIME_DIR"] = "/run/user/1000"
            p = subprocess.Popen(
                ["paplay", "--raw", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=120"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env
            )
            p.stdin.write(buf)
            p.stdin.close()
            p.wait(timeout=4)
        except Exception as e:
            self.log("Chirp error: " + str(e))

    def capture_photo_file(self, tag="snap"):
        if cv2 is None or np is None:
            return None
        try:
            os.makedirs(PHOTOS_DIR, exist_ok=True)
            jpg = urllib.request.urlopen(CAM_URL, timeout=3.0).read()
            img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                return None
            fname = "{}_{}.jpg".format(time.strftime("%Y%m%d_%H%M%S"), tag)
            path = os.path.join(PHOTOS_DIR, fname)
            cv2.imwrite(path, img)
            self.log("Saved photo: " + path)
            return path
        except Exception as e:
            self.log("Photo capture error: " + str(e))
            return None

    # ---------- Safe Chassis Primitives ----------
    def _can_drive(self):
        if self.wheels_locked:
            self.log("DRIVE_BLOCKED: wheels are locked (say 动作二十七 to unlock)")
            self.flash_rgb(255, 40, 0, times=2)
            return False
        mv = self.read_battery_mv()
        if mv and mv < MIN_DRIVE_BATTERY_MV:
            self.log("DRIVE_BLOCKED: low battery {}mV".format(mv))
            self.flash_rgb(255, 80, 0, times=3)
            return False
        return True

    def drive_forward(self, dist_cm, check_obstacle=True, speed_scale=1.0):
        if not self._can_drive():
            return False
        cfg = self.speed_cfg()
        pwm = max(25, min(70, int(cfg["fwd_pwm"] * speed_scale)))
        cm_s = cfg["cm_s"] * speed_scale
        if check_obstacle:
            d0 = self.read_sonar_median(3)
            if d0 and d0 <= SAFE_STOP_MM:
                self.speak_wonderecho(ANN_OBSTACLE)
                self.flash_rgb(255, 0, 0, times=2)
                return False
        dur = max(0.15, float(dist_cm) / cm_s)
        try:
            self.set_motors(pwm, pwm, pwm, pwm)
            t0 = time.time()
            near_cnt = 0
            while time.time() - t0 < dur and not self.cancel_event.is_set():
                if check_obstacle:
                    d = self.read_sonar_once()
                    if d is not None and d <= SAFE_STOP_MM:
                        near_cnt += 1
                        if near_cnt >= 2:
                            self.stop_wheels()
                            self.speak_wonderecho(ANN_OBSTACLE)
                            self.flash_rgb(255, 0, 0, times=2)
                            return False
                    else:
                        near_cnt = 0
                time.sleep(0.05)
        finally:
            self.stop_wheels()
        return True

    def drive_backward(self, dist_cm, speed_scale=1.0):
        if not self._can_drive():
            return False
        cfg = self.speed_cfg()
        pwm = max(25, min(70, int(cfg["fwd_pwm"] * speed_scale)))
        dur = max(0.15, float(dist_cm) / (cfg["cm_s"] * speed_scale))
        try:
            self.set_motors(-pwm, -pwm, -pwm, -pwm)
            self.sleep_c(dur)
        finally:
            self.stop_wheels()
        return True

    def drive_strafe(self, direction, dist_cm):
        if not self._can_drive():
            return False
        cfg = self.speed_cfg()
        pwm = cfg["strafe_pwm"]
        dur = max(0.15, float(dist_cm) / cfg["strafe_cm_s"])
        try:
            if direction == "left":
                self.set_motors(-pwm, pwm, pwm, -pwm)
            else:
                self.set_motors(pwm, -pwm, -pwm, pwm)
            self.sleep_c(dur)
        finally:
            self.stop_wheels()
        return True

    def drive_turn(self, direction, angle_deg):
        if not self._can_drive():
            return False
        cfg = self.speed_cfg()
        pwm = cfg["turn_pwm"]
        dur = max(0.15, float(angle_deg) / cfg["deg_s"])
        try:
            if direction == "left":
                self.set_motors(-pwm, pwm, -pwm, pwm)
            else:
                self.set_motors(pwm, -pwm, pwm, -pwm)
            self.sleep_c(dur)
        finally:
            self.stop_wheels()
        return True

    def drive_avoid_forward(self, target_cm):
        if not self._can_drive():
            return False
        cfg = self.speed_cfg()
        traveled = 0.0
        t_all = time.time()
        max_sec = min(40.0, target_cm / cfg["cm_s"] * 2.5 + 10.0)
        try:
            while traveled < target_cm and (time.time() - t_all) < max_sec and not self.cancel_event.is_set():
                d = self.read_sonar_median(3)
                if d and d <= SAFE_STOP_MM:
                    self.speak_wonderecho(ANN_OBSTACLE)
                    self.set_motors(-42, 42, -42, 42); self.sleep_c(0.4); self.stop_wheels(); self.sleep_c(0.12)
                    dl = self.read_sonar_median(3)
                    self.set_motors(42, -42, 42, -42); self.sleep_c(0.8); self.stop_wheels(); self.sleep_c(0.12)
                    dr = self.read_sonar_median(3)
                    self.set_motors(-42, 42, -42, 42); self.sleep_c(0.4); self.stop_wheels(); self.sleep_c(0.12)
                    if max(dl, dr) < SAFE_STOP_MM:
                        self.flash_rgb(255, 0, 0, times=3)
                        break
                    side = "left" if dl >= dr else "right"
                    for _ in range(3):
                        if self.cancel_event.is_set():
                            break
                        self.drive_strafe(side, 12)
                        self.sleep_c(0.12)
                        if self.read_sonar_median(3) >= CLEAR_MM:
                            break
                    continue
                chunk_cm = min(25.0, target_cm - traveled)
                t0 = time.time()
                ok = self.drive_forward(chunk_cm, check_obstacle=True)
                traveled += (time.time() - t0) * cfg["cm_s"]
                if not ok:
                    continue
        finally:
            self.stop_wheels()
        return True

    # ---------- Built-in MasterPi RPC Vision Modes ----------
    def stop_builtin_funcs(self):
        if self.face_proc is not None and self.face_proc.poll() is None:
            try:
                self.face_proc.terminate()
                self.face_proc.wait(timeout=2)
            except Exception:
                try:
                    self.face_proc.kill()
                except Exception:
                    pass
            self.face_proc = None
        if self.active_rpc_func:
            for m in ("StopFunc", "UnloadFunc"):
                try:
                    self.rpc(m, [])
                except Exception:
                    pass
            self.active_rpc_func = False
        self.stop_wheels()

    def start_rpc_func(self, func_name, extra_method=None, extra_params=None):
        self.stop_builtin_funcs()
        fid = self.func_ids.get(func_name)
        if fid is None:
            self.log("RPC func not found: " + func_name)
            return
        if func_name in ("Avoidance", "VisualPatrol", "ColorTracking") and not self._can_drive():
            return
        try:
            self.rpc("LoadFunc", [fid])
            time.sleep(0.2)
            if extra_method:
                self.rpc(extra_method, extra_params or [])
                time.sleep(0.1)
            self.rpc("StartFunc", [])
            self.active_rpc_func = True
            self.log("Started MasterPi builtin func: {} (id={})".format(func_name, fid))
        except Exception as e:
            self.log("Start RPC func error: " + str(e))

    # ---------- Choreographed Offline Routines ----------
    def _arm_dance(self, duration_sec=15.0):
        t0 = time.time()
        t_end = t0 + duration_sec
        colors = [(255, 180, 40), (0, 210, 255), (220, 40, 255), (40, 255, 110), (255, 80, 120)]
        step = 0
        try:
            while time.time() < t_end and not self.cancel_event.is_set():
                dt = time.time() - t0
                if step % 10 == 0:
                    self.set_rgb(*colors[(step // 10) % len(colors)])
                s6 = 1500 + 420 * math.sin(dt * 1.3)
                s5 = 1120 + 290 * math.sin(dt * 2.6)
                s4 = 2120 - 250 * math.cos(dt * 2.6)
                s3 = 980 + 250 * math.cos(dt * 1.3)
                s1 = 1900 + 360 * math.sin(dt * 3.9)
                self.move_arm(220, s6=s6, s5=s5, s4=s4, s3=s3, s1=s1)
                step += 1
                self.sleep_c(0.18)
        finally:
            self.rest_arm()
            self.set_rgb(0, 20, 40)

    def _arm_dance_six_acts(self, duration_sec=120.0):
        """Full 6-act 2-minute robotic arm solo performance (wheels strictly locked; cancellable anytime)."""
        t0 = time.time()
        t_end = t0 + duration_sec

        def wait_t(sec):
            rem = t_end - time.time()
            if rem <= 0 or self.cancel_event.is_set():
                return True
            return self.sleep_c(min(sec, rem))

        try:
            self.stop_wheels()
            # Act 1 (0-20s): Wake up, stretch & wave hello
            self.set_rgb(255, 180, 40)
            self.move_arm(1200, s6=1500, s5=1380, s4=1950, s3=1050, s1=1800)
            if wait_t(1.4): return
            self.move_arm(800, s5=1440, s4=1850, s3=1250, s1=2250)
            if wait_t(1.0): return
            for _ in range(2):
                self.move_arm(450, s3=820, s1=1600)
                if wait_t(0.55): return
                self.move_arm(450, s3=1250, s1=2200)
                if wait_t(0.55): return
            self.move_arm(900, s6=1150, s5=1250, s4=2100, s3=950)
            if wait_t(1.1): return
            self.move_arm(1200, s6=1850, s5=1250, s4=2100, s3=950)
            if wait_t(1.4): return
            self.move_arm(800, s6=1500, s5=1350, s4=2000, s3=1100)
            if wait_t(1.0): return
            while (time.time() - t0) < 20.0 and not self.cancel_event.is_set():
                self.move_arm(350, s6=1380, s3=1250, s1=2250)
                if wait_t(0.45): return
                self.move_arm(350, s6=1620, s3=950, s1=1550)
                if wait_t(0.45): return

            # Act 2 (20-40s): Curious Cat-Radar Scan
            self.set_rgb(0, 210, 255)
            scan_pts = [
                (1020, 1000, 2250, 800), (1280, 1280, 2000, 1150),
                (1500, 900, 2350, 750), (1750, 1320, 1950, 1200),
                (1980, 1050, 2200, 850), (1500, 1200, 2100, 1000),
            ]
            idx = 0
            while (time.time() - t0) < 40.0 and not self.cancel_event.is_set():
                p6, p5, p4, p3 = scan_pts[idx % len(scan_pts)]
                idx += 1
                self.move_arm(900, s6=p6, s5=p5, s4=p4, s3=p3, s1=1550)
                if wait_t(1.05): return
                for _ in range(2):
                    self.move_arm(180, s1=2250, s3=p3 + 150)
                    if wait_t(0.25): return
                    self.move_arm(180, s1=1550, s3=p3)
                    if wait_t(0.25): return

            # Act 3 (40-60s): Robot Wave & Pop Dance
            self.set_rgb(220, 40, 255)
            self.move_arm(700, s6=1500, s5=1150, s4=2100, s3=1000, s1=1500)
            if wait_t(0.8): return
            beat = 0
            while (time.time() - t0) < 60.0 and not self.cancel_event.is_set():
                b = beat % 6
                if b == 0:
                    self.move_arm(380, s5=1420, s4=2350, s3=720, s6=1320, s1=2250)
                elif b == 1:
                    self.move_arm(380, s5=1200, s4=1880, s3=950, s6=1500, s1=1550)
                elif b == 2:
                    self.move_arm(380, s5=860, s4=1950, s3=1320, s6=1680, s1=2250)
                elif b == 3:
                    self.move_arm(380, s5=1100, s4=2380, s3=1100, s6=1500, s1=1550)
                elif b == 4:
                    self.move_arm(320, s5=1400, s4=2000, s3=780, s6=1220, s1=2300)
                else:
                    self.move_arm(320, s5=920, s4=2250, s3=1220, s6=1780, s1=1500)
                beat += 1
                if wait_t(0.45): return

            # Act 4 (60-80s): Cat-Teaser Stalk & Snap
            mv = self.read_battery_mv()
            if mv and mv < 6500:
                self.log("Low battery during 6-act dance; stopping gracefully")
                return
            self.set_rgb(40, 255, 110)
            side = 1
            while (time.time() - t0) < 80.0 and not self.cancel_event.is_set():
                self.move_arm(1400, s6=1500 + side * 280, s5=840, s4=2360, s3=720, s1=1550)
                if wait_t(1.6): return
                self.move_arm(500, s6=1500 + side * 180, s3=880)
                if wait_t(0.6): return
                self.move_arm(500, s6=1500 + side * 320, s3=720)
                if wait_t(0.6): return
                self.move_arm(280, s6=1500, s5=1400, s4=1920, s3=1200, s1=2300)
                if wait_t(0.35): return
                for _ in range(4):
                    self.move_arm(110, s1=1500)
                    if wait_t(0.14): return
                    self.move_arm(110, s1=2300)
                    if wait_t(0.14): return
                side *= -1
                if wait_t(0.4): return

            # Act 5 (80-100s): Smooth Figure-8 Conductor
            colors = [(255, 60, 60), (255, 160, 30), (60, 180, 255), (180, 80, 255)]
            step = 0
            t_act5 = time.time()
            while (time.time() - t0) < 100.0 and not self.cancel_event.is_set():
                dt = time.time() - t_act5
                if step % 12 == 0:
                    self.set_rgb(*colors[(step // 12) % len(colors)])
                s6 = 1500 + 420 * math.sin(dt * 1.1)
                s5 = 1120 + 280 * math.sin(dt * 2.2)
                s4 = 2120 - 240 * math.cos(dt * 2.2)
                s3 = 980 + 240 * math.cos(dt * 1.1)
                s1 = 1900 + 360 * math.sin(dt * 3.3)
                self.move_arm(220, s6=s6, s5=s5, s4=s4, s3=s3, s1=s1)
                step += 1
                if wait_t(0.18): return

            # Act 6 (100-120s): Cheer, Applause, Bow & Finale
            self.set_rgb(255, 220, 120)
            self.move_arm(900, s6=1500, s5=1440, s4=1860, s3=1280, s1=2280)
            if wait_t(1.0): return
            for _ in range(6):
                self.move_arm(140, s1=1520, s6=1420)
                if wait_t(0.18): return
                self.move_arm(140, s1=2280, s6=1580)
                if wait_t(0.18): return
            self.move_arm(1000, s6=1080, s5=1360, s4=1950, s3=1150, s1=2100)
            if wait_t(1.1): return
            self.move_arm(1600, s6=1920, s5=1360, s4=1950, s3=1150, s1=2100)
            if wait_t(1.7): return
            self.move_arm(900, s6=1500, s5=1360, s4=1950, s3=1150, s1=1800)
            if wait_t(1.0): return
            for _ in range(2):
                self.move_arm(1100, s5=920, s4=2320, s3=720, s1=1500)
                if wait_t(1.4): return
                self.move_arm(1000, s5=1350, s4=1950, s3=1150, s1=2000)
                if wait_t(1.2): return
            while (time.time() - t0) < 118.5 and not self.cancel_event.is_set():
                self.move_arm(700, s6=1360, s5=1150, s4=2150, s3=1050, s1=1700)
                if wait_t(0.8): return
                self.move_arm(700, s6=1640, s5=1150, s4=2150, s3=1050, s1=2050)
                if wait_t(0.8): return
        finally:
            self.stop_wheels()
            self.rest_arm()
            self.set_rgb(0, 20, 40)

    def _spin_and_wave(self, circles=1, wave_servo=1):
        if not self._can_drive():
            return
        cfg = self.speed_cfg()
        pwm = cfg["turn_pwm"]
        total_sec = (360.0 * circles) / cfg["deg_s"]
        try:
            self.set_motors(pwm, -pwm, pwm, -pwm)
            t0 = time.time()
            up = True
            while time.time() - t0 < total_sec and not self.cancel_event.is_set():
                if wave_servo == 5:
                    self.move_arm(420, s5=(1360 if up else 780))
                    self.sleep_c(0.46)
                else:
                    self.move_arm(180, s5=1300, s4=2000, s1=(2280 if up else 1500))
                    self.sleep_c(0.22)
                up = not up
        finally:
            self.stop_wheels()
            self.rest_arm()

    def _announce_battery_offline(self):
        mv = self.read_battery_mv()
        if not mv:
            self.flash_rgb(255, 0, 0, times=2)
            return
        v_str = "{:.1f}".format(mv / 1000.0)
        self.log("Offline battery readout: {}V ({}mV)".format(v_str, mv))
        if mv >= 7200:
            self.set_rgb(0, 255, 0)
        elif mv >= 6800:
            self.set_rgb(255, 180, 0)
        else:
            self.set_rgb(255, 0, 0)
        for ch in v_str:
            if self.cancel_event.is_set():
                break
            if ch.isdigit():
                self.speak_wonderecho(ANN_DIGIT_BASE + int(ch))
                self.sleep_c(0.75)

    # ---------- Public Dispatch API ----------
    def emergency_stop(self):
        self.cancel_event.set()
        self.stop_builtin_funcs()
        self.stop_wheels()
        if self.active_thread is not None and self.active_thread.is_alive():
            self.active_thread.join(timeout=1.5)
        self.set_rgb(0, 20, 40)
        self.log("OFFLINE_EMERGENCY_STOP completed")

    def dispatch_async(self, code):
        """Cancel any running offline action and launch the new command in a background thread."""
        if code == EMERGENCY_STOP_ID:
            self.emergency_stop()
            return
        if code in ONLINE_AI_IDS:
            return
        # Stop previous offline action cleanly first
        self.cancel_event.set()
        if self.active_thread is not None and self.active_thread.is_alive():
            self.active_thread.join(timeout=1.5)
        self.cancel_event.clear()

        name = COMMAND_NAMES.get(code, "0x{:02x}".format(code))
        self.log("OFFLINE_EXEC code=0x{:02x} ({})".format(code, name))
        t = threading.Thread(target=self._run_code_safe, args=(code,), daemon=True)
        self.active_thread = t
        t.start()

    def _run_code_safe(self, code):
        try:
            self._execute(code)
        except Exception as e:
            self.log("OFFLINE_ERR code=0x{:02x}: {}".format(code, e))
            self.stop_wheels()

    def _execute(self, code):
        # === 2.1 底盘运动、调速与车身姿态 ===
        if code == 0x01:  # 前进
            self.drive_forward(50)
        elif code == 0x02:  # 后退
            self.drive_backward(40)
        elif code == 0x03:  # 左转
            self.drive_turn("left", 90)
        elif code == 0x04:  # 右转
            self.drive_turn("right", 90)
        elif code == 0x05:  # 前倾
            self.move_arm(650, s5=1150, s4=2000, s3=700); self.sleep_c(0.7)
        elif code == 0x06:  # 后仰
            self.move_arm(650, s5=820, s4=2350, s3=1320); self.sleep_c(0.7)
        elif code == 0x07:  # 左倾
            self.move_arm(350, s6=1750)
            self.drive_strafe("left", 30)
            self.move_arm(400, s6=1500)
        elif code == 0x08:  # 右倾
            self.move_arm(350, s6=1250)
            self.drive_strafe("right", 30)
            self.move_arm(400, s6=1500)
        elif code == 0x0D:  # 加速
            with self.state_lock:
                self.state["speed_idx"] = min(len(SPEED_LEVELS) - 1, int(self.state.get("speed_idx", 1)) + 1)
                self._save_state()
            self.log("Speed -> " + self.speed_cfg()["name"])
            self.flash_rgb(0, 255, 80, times=2)
        elif code == 0x0E:  # 减速
            with self.state_lock:
                self.state["speed_idx"] = max(0, int(self.state.get("speed_idx", 1)) - 1)
                self._save_state()
            self.log("Speed -> " + self.speed_cfg()["name"])
            self.flash_rgb(255, 180, 0, times=2)
        elif code == 0x1D:  # 走两步
            if self.drive_forward(25):
                self.move_arm(200, s1=2250); self.sleep_c(0.25); self.move_arm(200, s1=1500); self.sleep_c(0.25)
                self.drive_forward(25)
        elif code == 0x1F:  # 向前扑
            self.move_arm(500, s5=860, s4=2350, s3=750, s1=1550); self.sleep_c(0.6)
            self.move_arm(220, s5=1380, s4=1920, s3=1100, s1=2280)
            self.drive_forward(25, speed_scale=1.2)
            for _ in range(3):
                if self.cancel_event.is_set(): break
                self.move_arm(110, s1=1500); self.sleep_c(0.14)
                self.move_arm(110, s1=2280); self.sleep_c(0.14)
            self.rest_arm()
        elif code == 0x20:  # 向后扑
            self.move_arm(250, s5=1420, s4=1950, s3=1200, s1=2200)
            self.drive_backward(25, speed_scale=1.2)
            self.rest_arm()

        # === 2.2 机械臂姿态、拟人互动与格斗趣味 ===
        elif code == 0x0A:  # 立正
            self.move_arm(700, s6=1500, s5=1440, s4=1860, s3=1120, s1=1500); self.sleep_c(0.75)
        elif code == 0x0B:  # 趴下
            self.move_arm(700, s6=1500, s5=800, s4=2420, s3=650, s1=1500); self.sleep_c(0.75)
        elif code == 0x0C:  # 坐下
            self.rest_arm()
        elif code == 0x0F:  # 抬高身体
            self.move_arm(750, s6=1500, s5=1460, s4=1820, s3=1250); self.sleep_c(0.8)
        elif code == 0x10:  # 降低身体
            self.move_arm(750, s6=1500, s5=820, s4=2400, s3=660); self.sleep_c(0.8)
        elif code == 0x11:  # 叫一声
            self.flash_rgb(255, 200, 0, times=1, on_s=0.1, off_s=0.02)
            self.play_offline_chirp()
            self.set_rgb(0, 20, 40)
        elif code == 0x1B:  # 介绍自己
            self.rpc("SetSonarRGBStartSymphony", [])
            self.move_arm(550, s6=1500, s5=1350, s4=1950, s3=1100, s1=2200); self.sleep_c(0.6)
            for _ in range(3):
                if self.cancel_event.is_set(): break
                self.move_arm(240, s6=1360, s1=2280); self.sleep_c(0.28)
                self.move_arm(240, s6=1640, s1=1600); self.sleep_c(0.28)
            self.rest_arm()
            self.set_rgb(0, 20, 40)
        elif code == 0x1C:  # 露一手
            self.set_rgb(200, 40, 255)
            self._spin_and_wave(circles=1, wave_servo=5)
            self.set_rgb(0, 20, 40)
        elif code == 0x1E:  # 摇头
            self.move_arm(400, s5=1150, s4=2150, s3=950); self.sleep_c(0.45)
            for _ in range(3):
                if self.cancel_event.is_set(): break
                self.move_arm(260, s6=1200); self.sleep_c(0.30)
                self.move_arm(260, s6=1800); self.sleep_c(0.30)
            self.rest_arm()
        elif code == 0x21:  # 战斗模式
            self.set_rgb(255, 0, 0)
            self.move_arm(350, s6=1500, s5=1380, s4=1920, s3=1150, s1=2300); self.sleep_c(0.4)
            for _ in range(5):
                if self.cancel_event.is_set(): break
                self.move_arm(100, s1=1500); self.sleep_c(0.13)
                self.move_arm(100, s1=2300); self.sleep_c(0.13)
            if not self.wheels_locked:
                self.drive_forward(15, speed_scale=1.1)
                self.drive_backward(15, speed_scale=1.1)
            self.rest_arm()
            self.set_rgb(0, 20, 40)
        elif code == 0x22:  # 蹲下来
            self.move_arm(650, s5=840, s4=2380, s3=720, s1=1950); self.sleep_c(0.7)
        elif code == 0x23:  # 抖一抖
            self.move_arm(350, s5=1200, s4=2080, s3=1000); self.sleep_c(0.4)
            for _ in range(5):
                if self.cancel_event.is_set(): break
                self.move_arm(120, s6=1360, s3=880, s1=2200); self.sleep_c(0.15)
                self.move_arm(120, s6=1640, s3=1120, s1=1600); self.sleep_c(0.15)
            self.rest_arm()
        elif code == 0x26:  # 转动舵机 (6->5->4->3->1依次自检)
            seq = [
                (dict(s6=1250), dict(s6=1750), dict(s6=1500)),
                (dict(s5=1300), dict(s5=782), {}),
                (dict(s4=1950), dict(s4=2413), {}),
                (dict(s3=1220), dict(s3=695), {}),
                (dict(s1=2280), dict(s1=1500), {}),
            ]
            for a, b, c in seq:
                if self.cancel_event.is_set(): break
                self.move_arm(380, **a); self.sleep_c(0.42)
                self.move_arm(380, **b); self.sleep_c(0.42)
                if c:
                    self.move_arm(300, **c); self.sleep_c(0.35)
        elif code == 0x6C:  # 跳舞 (15秒)
            self._arm_dance(15.0)
        elif code == 0x6D:  # 俯卧撑
            for _ in range(3):
                if self.cancel_event.is_set(): break
                self.move_arm(480, s5=1380, s4=1900, s3=1100); self.sleep_c(0.55)
                self.move_arm(480, s5=840, s4=2380, s3=720); self.sleep_c(0.55)
            self.rest_arm()
        elif code == 0x6E:  # 左脚射门
            self.move_arm(350, s6=1750, s5=920, s4=2300); self.sleep_c(0.4)
            self.move_arm(180, s6=1350, s5=1360, s4=1880, s1=2280); self.sleep_c(0.35)
            self.rest_arm()
        elif code == 0x6F:  # 右脚射门
            self.move_arm(350, s6=1250, s5=920, s4=2300); self.sleep_c(0.4)
            self.move_arm(180, s6=1650, s5=1360, s4=1880, s1=2280); self.sleep_c(0.35)
            self.rest_arm()
        elif code == 0x71:  # 扭腰
            self.move_arm(400, s5=1250, s4=2020, s3=1050); self.sleep_c(0.45)
            for _ in range(4):
                if self.cancel_event.is_set(): break
                self.move_arm(260, s6=1150, s4=1900); self.sleep_c(0.30)
                self.move_arm(260, s6=1850, s4=2220); self.sleep_c(0.30)
            self.rest_arm()
        elif code == 0x72:  # 仰卧起坐
            for _ in range(3):
                if self.cancel_event.is_set(): break
                self.move_arm(550, s5=1460, s4=1950, s3=1180); self.sleep_c(0.65)
                self.move_arm(550, s5=790, s4=2400, s3=700); self.sleep_c(0.65)
            self.rest_arm()
        elif code == 0x73:  # 鞠躬
            for _ in range(2):
                if self.cancel_event.is_set(): break
                self.move_arm(650, s5=1320, s4=1960, s3=1150); self.sleep_c(0.75)
                self.move_arm(700, s5=900, s4=2340, s3=680); self.sleep_c(0.85)
            self.rest_arm()
        elif code == 0x74:  # 大鹏展翅
            self.move_arm(650, s6=1500, s5=1450, s4=1820, s3=1280, s1=2300); self.sleep_c(0.75)
            self.move_arm(850, s6=1040); self.sleep_c(0.9)
            self.move_arm(1400, s6=1960); self.sleep_c(1.45)
            self.rest_arm()
        elif code == 0x75:  # 招招手
            self.move_arm(550, s6=1500, s5=1360, s4=1950, s3=1100, s1=2250); self.sleep_c(0.6)
            for _ in range(4):
                if self.cancel_event.is_set(): break
                self.move_arm(230, s6=1360, s1=2280); self.sleep_c(0.27)
                self.move_arm(230, s6=1640, s1=1580); self.sleep_c(0.27)
            self.rest_arm()
        elif code == 0x76:  # 原地踏步
            for _ in range(4):
                if self.cancel_event.is_set(): break
                self.move_arm(160, s1=2250)
                if not self.wheels_locked and self._can_drive():
                    self.set_motors(-36, 36, -36, 36); self.sleep_c(0.16); self.stop_wheels()
                    self.move_arm(160, s1=1520)
                    self.set_motors(36, -36, 36, -36); self.sleep_c(0.16); self.stop_wheels()
                else:
                    self.sleep_c(0.2); self.move_arm(160, s1=1520); self.sleep_c(0.2)
            self.rest_arm()
        elif code == 0x77:  # 跌倒起立
            self.move_arm(900, s6=1050, s5=800, s4=2420, s3=650, s1=1500); self.sleep_c(1.3)
            self.move_arm(320, s6=1500, s5=1450, s4=1860, s3=1180, s1=2250); self.sleep_c(0.8)
            self.rest_arm()
        elif code == 0x78:  # 大摇大摆
            for i in range(4):
                if self.cancel_event.is_set(): break
                self.move_arm(280, s6=(1250 if i % 2 == 0 else 1750), s5=1220)
                if not self.drive_forward(12):
                    break
            self.rest_arm()
        elif code == 0x79:  # 左勾拳
            self.move_arm(300, s6=1200, s5=1100, s4=2280, s1=1500); self.sleep_c(0.35)
            self.move_arm(160, s6=1850, s5=1350, s4=1880, s1=1500); self.sleep_c(0.4)
            self.rest_arm()
        elif code == 0x7A:  # 右勾拳
            self.move_arm(300, s6=1800, s5=1100, s4=2280, s1=1500); self.sleep_c(0.35)
            self.move_arm(160, s6=1150, s5=1350, s4=1880, s1=1500); self.sleep_c(0.4)
            self.rest_arm()

        # === 2.3 灯光控制与原厂离线 AI 视觉玩法 ===
        elif code == 0x12:  # 开灯
            self.set_rgb(255, 220, 160)
        elif code == 0x13:  # 关灯
            self.set_rgb(0, 0, 0)
        elif code == 0x27:  # 亮红灯
            self.set_rgb(255, 0, 0)
        elif code == 0x28:  # 亮绿灯
            self.set_rgb(0, 255, 0)
        elif code == 0x29:  # 亮蓝灯
            self.set_rgb(0, 0, 255)
        elif code == 0x62:  # 开启人脸识别
            self.stop_builtin_funcs()
            face_script = "/home/pi/MasterPi/Functions/face_recognition.py"
            if os.path.exists(face_script):
                self.face_proc = subprocess.Popen(["python3", face_script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.set_rgb(0, 220, 255)
            else:
                self.start_rpc_func("ColorDetect")
        elif code == 0x63:  # 开启标签识别
            self.start_rpc_func("ColorDetect")
        elif code == 0x64:  # 开启垃圾分类
            self.start_rpc_func("ColorSorting", "ColorSorting", ["red", "green", "blue"])
        elif code == 0x65:  # 开启颜色识别
            self.start_rpc_func("ColorDetect")
        elif code == 0x66:  # 开启巡线功能
            self.start_rpc_func("VisualPatrol")
        elif code == 0x67:  # 开启颜色追踪
            self.start_rpc_func("ColorTracking", "ColorTracking", ["red"])
        elif code == 0x68:  # 开启避障功能
            self.start_rpc_func("Avoidance")
        elif code == 0x69:  # 分拣红色
            self.set_rgb(255, 0, 0)
            self.start_rpc_func("ColorSorting", "ColorSorting", ["red"])
        elif code == 0x6A:  # 分拣绿色
            self.set_rgb(0, 255, 0)
            self.start_rpc_func("ColorSorting", "ColorSorting", ["green"])
        elif code == 0x6B:  # 分拣蓝色
            self.set_rgb(0, 0, 255)
            self.start_rpc_func("ColorSorting", "ColorSorting", ["blue"])
        elif code == 0x7C:  # 分拣黄色
            self.set_rgb(255, 200, 0)
            self.start_rpc_func("ColorSorting", "ColorSorting", ["yellow"])
        elif code == 0x7B:  # 关闭玩法
            self.stop_builtin_funcs()
            self.rest_arm()
            self.set_rgb(0, 20, 40)

        # === 3. 10 条智能家居预留口令创意映射 ===
        elif code == 0x14:  # 打开门 -> 夹子全张开
            self.move_arm(350, s1=2300); self.sleep_c(0.4)
        elif code == 0x15:  # 关闭门 -> 夹子闭合
            self.move_arm(350, s1=1500); self.sleep_c(0.4)
        elif code == 0x16:  # 打开水泵 -> 开启彩虹呼吸灯
            try:
                self.rpc("SetSonarRGBStartSymphony", [])
            except Exception:
                pass
        elif code == 0x17:  # 关闭水泵 -> 恢复暗蓝待机灯
            self.set_rgb(0, 20, 40)
        elif code == 0x18:  # 伸出晾衣架 -> 机械臂水平前伸
            self.move_arm(800, s6=1500, s5=1280, s4=1880, s3=920, s1=2000); self.sleep_c(0.85)
        elif code == 0x19:  # 收回晾衣架 -> 机械臂紧凑收回
            self.rest_arm()
        elif code == 0x24:  # 开风扇 -> 微雪音量 +15%
            self.adjust_speaker_volume(+15)
        elif code == 0x25:  # 关风扇 -> 微雪音量 -15%
            self.adjust_speaker_volume(-15)
        elif code == 0x2A:  # 显示笑脸 -> 开心反馈
            self.set_rgb(255, 200, 30)
            self.move_arm(400, s5=1250, s4=2050, s3=1150); self.sleep_c(0.45)
            for _ in range(2):
                if self.cancel_event.is_set(): break
                self.move_arm(220, s3=800); self.sleep_c(0.25)
                self.move_arm(220, s3=1220); self.sleep_c(0.25)
            for _ in range(3):
                if self.cancel_event.is_set(): break
                self.move_arm(120, s1=1520); self.sleep_c(0.15)
                self.move_arm(120, s1=2280); self.sleep_c(0.15)
            self.rest_arm()
        elif code == 0x2B:  # 显示哭脸 -> 委屈反馈
            self.set_rgb(0, 40, 140)
            self.move_arm(700, s5=840, s4=2380, s3=660, s1=1500); self.sleep_c(0.75)
            for _ in range(2):
                if self.cancel_event.is_set(): break
                self.move_arm(450, s6=1320); self.sleep_c(0.5)
                self.move_arm(450, s6=1680); self.sleep_c(0.5)
            self.rest_arm()

        # === 4. 30 个万能动作槽位 (六大主题 x 5) ===
        # --- 主题一 (1-5): 逗猫专场 ---
        elif code == 0x80:  # 动作一: 夹子高频连抓 5 下
            self.move_arm(400, s6=1500, s5=1260, s4=2040, s3=1050, s1=2280); self.sleep_c(0.45)
            for _ in range(5):
                if self.cancel_event.is_set(): break
                self.move_arm(110, s1=1500); self.sleep_c(0.14)
                self.move_arm(110, s1=2280); self.sleep_c(0.14)
            self.rest_arm()
        elif code == 0x81:  # 动作二: 潜伏突袭逗猫
            self.set_rgb(40, 255, 110)
            self.move_arm(900, s6=1260, s5=840, s4=2360, s3=720, s1=1550); self.sleep_c(1.0)
            self.move_arm(500, s6=1740, s3=840); self.sleep_c(0.6)
            self.move_arm(500, s6=1320, s3=720); self.sleep_c(0.6)
            self.move_arm(240, s6=1500, s5=1420, s4=1900, s3=1200, s1=2300); self.sleep_c(0.3)
            for _ in range(4):
                if self.cancel_event.is_set(): break
                self.move_arm(100, s1=1500); self.sleep_c(0.13)
                self.move_arm(100, s1=2300); self.sleep_c(0.13)
            self.rest_arm()
            self.set_rgb(0, 20, 40)
        elif code == 0x82:  # 动作三: 蛇形探头诱猫
            self.move_arm(500, s5=1200, s4=2050, s3=950); self.sleep_c(0.55)
            for i in range(4):
                if self.cancel_event.is_set(): break
                s6 = 1040 if i % 2 == 0 else 1960
                s1 = 2280 if i % 2 == 0 else 1550
                self.move_arm(950, s6=s6, s1=s1); self.sleep_c(1.0)
            self.rest_arm()
        elif code == 0x83:  # 动作四: 原地转 1 圈 + 挥爪
            self._spin_and_wave(circles=1, wave_servo=1)
        elif code == 0x84:  # 动作五: 原地转 3 圈 + 5号大臂上下挥舞
            self._spin_and_wave(circles=3, wave_servo=5)

        # --- 主题二 (6-10): 精准底盘走位 ---
        elif code == 0x85:  # 动作六: 自动避障前进 1 米
            self.drive_avoid_forward(100)
        elif code == 0x86:  # 动作七: 自动避障前进 2 米
            self.drive_avoid_forward(200)
        elif code == 0x87:  # 动作八: 纯向左横移 40 cm
            self.drive_strafe("left", 40)
        elif code == 0x88:  # 动作九: 纯向右横移 40 cm
            self.drive_strafe("right", 40)
        elif code == 0x89:  # 动作十: 原地 180° 精准掉头
            self.drive_turn("right", 180)

        # --- 主题三 (11-15): 视角巡视与本地拍照 ---
        elif code == 0xA1:  # 动作十一: 向左看 45° 并保持
            self.move_arm(650, s6=1950, s5=1080, s4=2180, s3=920); self.sleep_c(0.7)
        elif code == 0xA2:  # 动作十二: 向右看 45° 并保持
            self.move_arm(650, s6=1050, s5=1080, s4=2180, s3=920); self.sleep_c(0.7)
        elif code == 0xA3:  # 动作十三: 抬头仰视高处并保持
            self.move_arm(650, s6=1500, s5=1280, s4=2020, s3=1340); self.sleep_c(0.7)
        elif code == 0xA4:  # 动作十四: 全景三向扫描拍照
            for tag, s6 in [("left", 1920), ("center", 1500), ("right", 1080)]:
                if self.cancel_event.is_set(): break
                self.move_arm(700, s6=s6, s5=1080, s4=2180, s3=920); self.sleep_c(0.85)
                self.capture_photo_file("pano_" + tag)
                self.flash_rgb(0, 255, 100, times=1, on_s=0.15, off_s=0.05)
            self.rest_arm()
            self.set_rgb(0, 20, 40)
        elif code == 0xA5:  # 动作十五: 当前画面抓拍存档
            p = self.capture_photo_file("manual")
            self.flash_rgb(0, 255, 80 if p else 0, times=2)
            self.set_rgb(0, 20, 40)

        # --- 主题四 (16-20): 机械臂表演与单关节特技 ---
        elif code == 0xA6:  # 动作十六: 30 秒精华版独舞
            self._arm_dance(30.0)
        elif code == 0xA7:  # 动作十七: 2 分钟完整 6 幕独舞
            self._arm_dance_six_acts(120.0)
        elif code == 0xA8:  # 动作十八: 5 号大臂上下大幅挥动 5 下
            for _ in range(5):
                if self.cancel_event.is_set(): break
                self.move_arm(420, s5=1420); self.sleep_c(0.48)
                self.move_arm(420, s5=782); self.sleep_c(0.48)
        elif code == 0xA9:  # 动作十九: 精准点头 5 下
            self.move_arm(420, s5=1200, s4=2100, s3=1200); self.sleep_c(0.48)
            for _ in range(5):
                if self.cancel_event.is_set(): break
                self.move_arm(240, s3=720); self.sleep_c(0.28)
                self.move_arm(240, s3=1260); self.sleep_c(0.28)
            self.rest_arm()
        elif code == 0xAA:  # 动作二十: 高举欢呼鼓掌
            self.set_rgb(255, 210, 60)
            self.move_arm(650, s6=1500, s5=1440, s4=1860, s3=1260, s1=2280); self.sleep_c(0.7)
            for _ in range(6):
                if self.cancel_event.is_set(): break
                self.move_arm(130, s1=1520, s6=1420); self.sleep_c(0.16)
                self.move_arm(130, s1=2280, s6=1580); self.sleep_c(0.16)
            self.rest_arm()
            self.set_rgb(0, 20, 40)

        # --- 主题五 (21-25): 离线状态播报与氛围灯 ---
        elif code == 0xAB:  # 动作二十一: 纯离线播报电量
            self._announce_battery_offline()
        elif code == 0xAC:  # 动作二十二: 纯离线测前方障碍
            d = self.read_sonar_median(3)
            self.log("Offline sonar check: {}mm".format(d))
            if d and d <= 400:
                self.speak_wonderecho(ANN_OBSTACLE)
                self.flash_rgb(255, 0, 0, times=3)
            else:
                self.flash_rgb(0, 255, 80, times=2)
            self.set_rgb(0, 20, 40)
        elif code == 0xAD:  # 动作二十三: 警灯爆闪 8 秒
            t0 = time.time()
            while time.time() - t0 < 8.0 and not self.cancel_event.is_set():
                self.set_rgb(255, 0, 0); self.sleep_c(0.18)
                self.set_rgb(0, 0, 255); self.sleep_c(0.18)
            self.set_rgb(0, 20, 40)
        elif code == 0xAE:  # 动作二十四: 暖黄小夜灯常亮
            self.set_rgb(255, 170, 45)
        elif code == 0xAF:  # 动作二十五: 梦幻紫青渐变呼吸灯
            try:
                self.rpc("SetSonarRGBMode", [1])
                self.rpc("SetSonarRGBBreathCycle", [0, 0, 2400])
                self.rpc("SetSonarRGBBreathCycle", [0, 2, 1800])
                self.rpc("SetSonarRGBBreathCycle", [1, 1, 2200])
                self.rpc("SetSonarRGBBreathCycle", [1, 2, 1600])
            except Exception:
                self.set_rgb(160, 40, 255)

        # --- 主题六 (26-30): 系统安全与模式快捷键 ---
        elif code == 0xB0:  # 动作二十六: 一键锁死底盘轮子
            self.set_wheels_locked(True)
            self.log("WHEELS_LOCKED via offline 0xB0")
            self.flash_rgb(255, 0, 0, times=2)
            self.set_rgb(0, 20, 40)
        elif code == 0xB1:  # 动作二十七: 一键解锁底盘轮子
            self.set_wheels_locked(False)
            self.log("WHEELS_UNLOCKED via offline 0xB1")
            self.flash_rgb(0, 255, 80, times=2)
            self.set_rgb(0, 20, 40)
        elif code == 0xB3:  # 动作二十九: 一键静默休眠
            self.stop_builtin_funcs()
            self.stop_wheels()
            self.rest_arm()
            self.set_rgb(0, 0, 0)
        elif code == 0xB4:  # 动作三十: 全车一键自检
            mv = self.read_battery_mv()
            d = self.read_sonar_median(3)
            self.move_arm(200, s1=2100); self.sleep_c(0.25); self.move_arm(200, s1=1500); self.sleep_c(0.25)
            self.log("SELF_TEST battery={}mV sonar={}mm wheels_locked={}".format(mv, d, self.wheels_locked))
            if mv >= 7200:
                self.flash_rgb(0, 255, 80, times=3)
            elif mv >= 6800:
                self.flash_rgb(255, 180, 0, times=3)
            else:
                self.flash_rgb(255, 0, 0, times=3)
            self.set_rgb(0, 20, 40)
        else:
            self.log("Unhandled code: 0x{:02x}".format(code))
