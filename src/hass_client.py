#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
Home Assistant (HASS) REST API client for MasterPi-OmniVoice (v2.0)
Features:
  - Reads HASS_URL and HASS_TOKEN from /home/pi/.masterpi_voice.env (chmod 600) or environment.
  - Homophone & alias tolerant Chinese entity matching (e.g. 小猪窝 -> 小茱窝).
  - Multi-entity same-device snapshot fallback (e.g. camera_control 500 -> motion_event OK).
  - NEVER silently falls back to an unrelated camera when user named a specific camera.
  - Cached compact prompt context for dynamic LLM system prompt injection.
"""
import json
import os
import time
import urllib.error
import urllib.request

ENV_PATH = "/home/pi/.masterpi_voice.env"

CONTROLLABLE_DOMAINS = (
    "light", "switch", "climate", "fan", "cover",
    "media_player", "vacuum", "lock", "humidifier",
    "water_heater", "scene", "script", "button",
)

SENSOR_CLASSES = (
    "temperature", "humidity", "motion", "occupancy",
    "door", "window", "illuminance", "pm25", "co2", "power", "battery",
)

# Common ASR homophone / pronunciation normalization pairs
HOMOPHONE_MAP = (
    ("小猪窝", "小茱窝"),
    ("小朱窝", "小茱窝"),
    ("小珠窝", "小茱窝"),
    ("小竹窝", "小茱窝"),
    ("小主窝", "小茱窝"),
    ("小猪", "小茱"),
    ("黑查窝", "黑茶窝"),
    ("黑差窝", "黑茶窝"),
    ("客厅小百", "客厅小白"),
    ("y二", "y2"),
    ("外二", "y2"),
    ("歪二", "y2"),
    ("四变焦", "zoom"),
    ("4变焦", "zoom"),
    ("变焦版", "zoom"),
    ("变焦", "zoom"),
)

GENERIC_CAMERA_QUERIES = (
    "", "摄像头", "摄像机", "家里摄像头", "家里的摄像头", "家里摄像机", "家里", "任意", "默认",
)


def normalize_query(text):
    s = (text or "").strip().lower()
    for src, dst in HOMOPHONE_MAP:
        s = s.replace(src, dst)
    return s


def load_hass_config(env_path=ENV_PATH):
    url = os.environ.get("HASS_URL", "").strip().rstrip("/")
    token = os.environ.get("HASS_TOKEN", "").strip()
    if (not url or not token) and os.path.exists(env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, v = s.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    if k == "HASS_URL" and not url:
                        url = v.rstrip("/")
                    elif k == "HASS_TOKEN" and not token:
                        token = v
        except Exception:
            pass
    return url, token


class HassClient:
    def __init__(self, env_path=ENV_PATH):
        self.env_path = env_path
        self._prompt_cache = ""
        self._prompt_cache_ts = 0.0

    def _creds(self):
        return load_hass_config(self.env_path)

    def is_configured(self):
        url, token = self._creds()
        return bool(url and token)

    def _request(self, method, path, data=None, timeout=8.0, raw=False):
        url, token = self._creds()
        if not url or not token:
            raise RuntimeError("Home Assistant 未配置（缺少 HASS_URL / HASS_TOKEN）")
        headers = {"Authorization": "Bearer " + token}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(url + path, data=body, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
            if raw:
                return payload, r.headers.get("Content-Type", "application/octet-stream")
            return json.loads(payload.decode("utf-8"))

    def get_config(self):
        return self._request("GET", "/api/config", timeout=6.0)

    def get_states(self):
        return self._request("GET", "/api/states", timeout=8.0)

    def get_state(self, entity_id):
        return self._request("GET", "/api/states/" + entity_id, timeout=6.0)

    def _format_entity(self, s):
        eid = s.get("entity_id", "")
        dom = eid.split(".", 1)[0] if "." in eid else ""
        attrs = s.get("attributes") or {}
        st = s.get("state", "unknown")
        name = (attrs.get("friendly_name") or eid).strip()
        avail = st not in ("unavailable", "unknown")
        item = {
            "entity_id": eid,
            "domain": dom,
            "name": name,
            "state": st,
            "available": avail,
        }
        if attrs.get("unit_of_measurement"):
            item["unit"] = attrs.get("unit_of_measurement")
        if attrs.get("device_class"):
            item["device_class"] = attrs.get("device_class")
        if dom == "climate":
            item["current_temperature"] = attrs.get("current_temperature")
            item["temperature"] = attrs.get("temperature")
        elif dom == "light" and attrs.get("brightness") is not None:
            item["brightness_pct"] = int(round(attrs["brightness"] * 100.0 / 255.0))
        return item

    def list_entities(self, domain=None, keyword=None, only_available=True, limit=45):
        states = self.get_states()
        kw_raw = (keyword or "").strip().lower()
        kw_norm = normalize_query(kw_raw)
        dom_filter = (domain or "").strip().lower()
        domain_prio = {
            "switch": 0, "light": 1, "climate": 2, "fan": 3, "cover": 4,
            "media_player": 5, "camera": 6, "vacuum": 7, "humidifier": 8,
            "lock": 9, "water_heater": 10, "sensor": 11, "binary_sensor": 12,
        }
        noisy_tokens = ("指示灯", "勿扰", "focus", "kiosk mode", "wan 状态", "bridge connection")
        results = []
        for s in states:
            item = self._format_entity(s)
            if dom_filter and item["domain"] != dom_filter:
                continue
            if not dom_filter and item["domain"] not in (CONTROLLABLE_DOMAINS + ("camera", "sensor", "binary_sensor")):
                continue
            if only_available and not item["available"]:
                continue
            hay = (item["entity_id"] + " " + item["name"]).lower()
            if not dom_filter and not kw_raw:
                if any(tok in hay for tok in noisy_tokens):
                    continue
                if item["domain"] == "button":
                    continue
            if kw_raw:
                hay_norm = normalize_query(hay)
                if kw_raw not in hay and kw_norm not in hay_norm:
                    continue
            results.append(item)
        results.sort(key=lambda x: (0 if x["available"] else 1, domain_prio.get(x["domain"], 20), x["name"]))
        return results[:limit]

    def get_summary(self):
        url, token = self._creds()
        if not url or not token:
            return {"ok": False, "connected": False, "error": "未配置 HASS_URL / HASS_TOKEN", "cameras": [], "devices": [], "sensors": []}
        try:
            cfg = self.get_config()
            states = self.get_states()
        except Exception as e:
            return {"ok": False, "connected": False, "url": url, "error": "{}: {}".format(type(e).__name__, e), "cameras": [], "devices": [], "sensors": []}

        cameras = []
        devices = []
        sensors = []
        for s in states:
            item = self._format_entity(s)
            dom = item["domain"]
            if dom == "camera":
                cameras.append(item)
            elif dom in CONTROLLABLE_DOMAINS:
                if dom == "button" and item["name"] == "信息":
                    continue
                devices.append(item)
            elif dom in ("sensor", "binary_sensor") and item.get("device_class") in SENSOR_CLASSES:
                sensors.append(item)

        cameras.sort(key=lambda x: (0 if x["available"] else 1, x["name"]))
        devices.sort(key=lambda x: (0 if x["available"] else 1, x["domain"], x["name"]))
        sensors.sort(key=lambda x: (0 if x["available"] else 1, x["name"]))

        return {
            "ok": True,
            "connected": True,
            "url": url,
            "location_name": cfg.get("location_name", "Home Assistant"),
            "version": cfg.get("version", ""),
            "total_entities": len(states),
            "cameras": cameras,
            "devices": devices,
            "sensors": sensors[:40],
        }

    def get_prompt_context(self, ttl=45.0):
        """Return compact live HASS camera & device roster for LLM system prompt injection."""
        if not self.is_configured():
            return ""
        now = time.time()
        if self._prompt_cache and (now - self._prompt_cache_ts) < ttl:
            return self._prompt_cache
        try:
            sm = self.get_summary()
            if not sm.get("connected"):
                return ""
            cams = [c for c in sm.get("cameras", []) if c.get("available")]
            cam_lines = []
            for c in cams[:12]:
                cam_lines.append("  - {} ({})".format(c["name"], c["entity_id"]))
            devs = [
                d for d in sm.get("devices", [])
                if d.get("available") and d["domain"] in ("light", "switch", "climate", "fan", "cover", "media_player")
                and "指示灯" not in d["name"] and "勿扰" not in d["name"] and "移动侦测" not in d["name"]
            ]
            dev_lines = []
            for d in devs[:20]:
                dev_lines.append("  - {} [{}] ({})".format(d["name"], d["state"], d["entity_id"]))
            parts = ["\n【Home Assistant 当前在线摄像头与家居实况（调用工具时请严格使用以下真实名称或 entity_id）】"]
            if cam_lines:
                parts.append("在线摄像头：\n" + "\n".join(cam_lines))
                parts.append("同音提示：主人说“小猪窝”指的是“小茱窝”。调用 hass_view_camera 后必须如实播报返回的 camera_name，若找不到或报错绝不可张冠李戴。")
            if dev_lines:
                parts.append("主要在线可控设备：\n" + "\n".join(dev_lines))
            txt = "\n".join(parts)
            self._prompt_cache = txt
            self._prompt_cache_ts = now
            return txt
        except Exception:
            return self._prompt_cache or ""

    def find_matching_entities(self, query, allowed_domains=None, limit=8):
        q_raw = (query or "").strip()
        if not q_raw:
            return []
        states = self.get_states()
        q_low = q_raw.lower()
        q_norm = normalize_query(q_low)
        # Strip generic suffixes for fuzzy token matching
        q_core = q_norm
        for noise in ("摄像头", "摄像机", "直播", "画面", "开关", "插座", "控制", "camera", "control", "的"):
            q_core = q_core.replace(noise, "")
        q_core = q_core.strip()

        scored = []
        for s in states:
            item = self._format_entity(s)
            if allowed_domains and item["domain"] not in allowed_domains:
                continue
            eid_low = item["entity_id"].lower()
            name_low = item["name"].lower()
            name_norm = normalize_query(name_low)
            hay_norm = normalize_query(eid_low + " " + name_low)
            score = 0
            if eid_low == q_low:
                score = 120
            elif name_low == q_low or name_norm == q_norm:
                score = 110
            elif q_low in name_low or q_norm in name_norm:
                score = 90
            elif q_low in eid_low or q_norm in hay_norm:
                score = 80
            elif q_core and len(q_core) >= 2 and (q_core in name_norm or q_core in hay_norm):
                score = 70
            if score > 0:
                if item["available"]:
                    score += 35
                # For cameras, prefer fast snapshot entities over slow _live RTSP streams
                if item["domain"] == "camera":
                    if eid_low.endswith("_live"):
                        score -= 8
                    elif "camera_control" in eid_low:
                        score += 4
                    elif "motion_event" in eid_low:
                        score += 2
                if not name_low.endswith(" switch"):
                    score += 2
                scored.append((score, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [it for _, it in scored[:limit]]

    def find_best_entity(self, query, allowed_domains=None):
        matches = self.find_matching_entities(query, allowed_domains=allowed_domains, limit=1)
        return matches[0] if matches else None

    def control_device(self, target, action="toggle", value=None):
        item = self.find_best_entity(target, allowed_domains=CONTROLLABLE_DOMAINS)
        if not item:
            avail = self.list_entities(only_available=True, limit=15)
            names = [d["name"] for d in avail if d["domain"] in ("light", "switch", "climate", "fan", "cover", "media_player")][:10]
            return {
                "ok": False,
                "error": "在 Home Assistant 中未找到匹配的设备: " + str(target),
                "available_examples": names,
            }
        if not item["available"]:
            return {"ok": False, "entity_id": item["entity_id"], "name": item["name"], "error": "该设备当前在 HASS 中离线(unavailable)"}

        eid = item["entity_id"]
        dom = item["domain"]
        act = (action or "toggle").strip().lower()
        service_data = {"entity_id": eid}

        if act in ("turn_on", "on", "open", "打开", "开", "开启"):
            if dom == "cover":
                svc_dom, svc = "cover", "open_cover"
            elif dom == "lock":
                svc_dom, svc = "lock", "unlock"
            elif dom == "button":
                svc_dom, svc = "button", "press"
            elif dom in ("scene", "script"):
                svc_dom, svc = dom, "turn_on"
            else:
                svc_dom, svc = dom, "turn_on"
        elif act in ("turn_off", "off", "close", "关闭", "关"):
            if dom == "cover":
                svc_dom, svc = "cover", "close_cover"
            elif dom == "lock":
                svc_dom, svc = "lock", "lock"
            else:
                svc_dom, svc = dom, "turn_off"
        elif act in ("toggle", "切换"):
            if dom in ("light", "switch", "fan", "cover", "media_player", "humidifier"):
                svc_dom, svc = dom, "toggle"
            else:
                svc_dom, svc = "homeassistant", "toggle"
        elif act in ("set_temperature", "调温") and dom == "climate" and value is not None:
            svc_dom, svc = "climate", "set_temperature"
            service_data["temperature"] = float(value)
        elif act in ("set_brightness", "调亮度") and dom == "light" and value is not None:
            svc_dom, svc = "light", "turn_on"
            service_data["brightness_pct"] = max(1, min(100, int(float(value))))
        elif act in ("play", "pause", "stop") and dom == "media_player":
            svc_dom, svc = "media_player", "media_" + act
        else:
            svc_dom, svc = "homeassistant", "toggle"

        try:
            self._request("POST", "/api/services/{}/{}".format(svc_dom, svc), data=service_data, timeout=10.0)
            new_state = self.get_state(eid).get("state", "unknown")
            return {
                "ok": True,
                "entity_id": eid,
                "name": item["name"],
                "service": "{}.{}".format(svc_dom, svc),
                "previous_state": item["state"],
                "new_state": new_state,
            }
        except Exception as e:
            return {"ok": False, "entity_id": eid, "name": item["name"], "error": "{}: {}".format(type(e).__name__, e)}

    def get_camera_snapshot(self, camera_query):
        """
        Fetch JPEG snapshot for a named HASS camera.
        - Supports homophone matching (e.g. 小猪窝 -> 小茱窝) and automatic sibling entity fallback
          (e.g. if camera_control returns HTTP 500, automatically tries matching motion_event).
        - NEVER silently falls back to an unrelated camera when the user specified a camera name!
        """
        q = (camera_query or "").strip()
        is_generic = q.lower() in GENERIC_CAMERA_QUERIES
        if is_generic:
            candidates = self.list_entities(domain="camera", only_available=True, limit=8)
        else:
            candidates = self.find_matching_entities(q, allowed_domains=("camera",), limit=5)

        if not candidates:
            all_online = self.list_entities(domain="camera", only_available=True, limit=12)
            names = [c["name"] for c in all_online]
            return None, None, "未找到名为「{}」的摄像头；当前 HASS 在线摄像头有：{}".format(q, "、".join(names) if names else "无")

        errors = []
        for item in candidates:
            if not item["available"]:
                errors.append("{}(离线)".format(item["name"]))
                continue
            try:
                jpg, _ = self._request("GET", "/api/camera_proxy/" + item["entity_id"], timeout=8.0, raw=True)
                if jpg and len(jpg) > 500 and jpg[:2] == b"\xff\xd8":
                    return jpg, item, None
                errors.append("{}(返回非JPEG)".format(item["name"]))
            except Exception as e:
                errors.append("{}({})".format(item["name"], type(e).__name__ + ": " + str(e)))

        return None, candidates[0], "匹配到的摄像头暂时均无法抓拍：" + "; ".join(errors)

    def open_camera_stream(self, entity_id):
        url, token = self._creds()
        if not url or not token:
            raise RuntimeError("HASS not configured")
        req = urllib.request.Request(
            url + "/api/camera_proxy_stream/" + entity_id,
            headers={"Authorization": "Bearer " + token},
        )
        return urllib.request.urlopen(req, timeout=10.0)
