#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
Home Assistant (HASS) REST API client for MasterPi-OmniVoice (v1.5)
Reads HASS_URL and HASS_TOKEN from /home/pi/.masterpi_voice.env (chmod 600) or environment.
Never logs or exposes tokens.
"""
import json
import os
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

    def list_entities(self, domain=None, keyword=None, only_available=True, limit=40):
        states = self.get_states()
        kw = (keyword or "").strip().lower()
        dom_filter = (domain or "").strip().lower()
        results = []
        for s in states:
            item = self._format_entity(s)
            if dom_filter and item["domain"] != dom_filter:
                continue
            if not dom_filter and item["domain"] not in (CONTROLLABLE_DOMAINS + ("camera", "sensor", "binary_sensor")):
                continue
            if only_available and not item["available"]:
                continue
            if kw:
                hay = (item["entity_id"] + " " + item["name"]).lower()
                if kw not in hay:
                    continue
            results.append(item)
        # Prefer available first, then domain, then name
        results.sort(key=lambda x: (0 if x["available"] else 1, x["domain"], x["name"]))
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
                # Skip noisy internal/meta switches unless named nicely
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

    def find_best_entity(self, query, allowed_domains=None):
        q = (query or "").strip()
        if not q:
            return None
        states = self.get_states()
        q_low = q.lower()
        scored = []
        for s in states:
            item = self._format_entity(s)
            if allowed_domains and item["domain"] not in allowed_domains:
                continue
            eid_low = item["entity_id"].lower()
            name_low = item["name"].lower()
            score = 0
            if eid_low == q_low:
                score = 100
            elif name_low == q_low:
                score = 95
            elif q_low in name_low:
                score = 75
            elif q_low in eid_low:
                score = 65
            else:
                # Partial character overlap for natural Chinese phrases like "变焦摄像头" vs "变焦版直播"
                tokens = [t for t in q_low.replace("摄像头", "").replace("摄像机", "").replace("开关", "").split() if t]
                if not tokens and len(q_low) >= 2:
                    tokens = [q_low[:2]]
                if any(t in name_low or t in eid_low for t in tokens if len(t) >= 2):
                    score = 45
            if score > 0:
                if item["available"]:
                    score += 30
                if item["domain"] in ("light", "switch", "climate", "fan", "cover", "camera", "media_player"):
                    score += 5
                # Prefer clean Chinese name without duplicate " Switch" suffix when tied
                if not name_low.endswith(" switch"):
                    score += 2
                scored.append((score, item))
        if not scored:
            return None
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[0][1]

    def control_device(self, target, action="toggle", value=None):
        item = self.find_best_entity(target, allowed_domains=CONTROLLABLE_DOMAINS)
        if not item:
            return {"ok": False, "error": "在 Home Assistant 中未找到匹配的设备: " + str(target)}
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
        item = self.find_best_entity(camera_query, allowed_domains=("camera",))
        if not item:
            # Fallback to first available camera if user just said "家里摄像头"
            cams = self.list_entities(domain="camera", only_available=True, limit=5)
            item = cams[0] if cams else None
        if not item:
            return None, None, "未找到可用的 Home Assistant 摄像头"
        if not item["available"]:
            return None, item, "摄像头 {} 当前离线(unavailable)".format(item["name"])
        try:
            jpg, _ = self._request("GET", "/api/camera_proxy/" + item["entity_id"], timeout=10.0, raw=True)
            return jpg, item, None
        except Exception as e:
            return None, item, "{}: {}".format(type(e).__name__, e)

    def open_camera_stream(self, entity_id):
        url, token = self._creds()
        if not url or not token:
            raise RuntimeError("HASS not configured")
        req = urllib.request.Request(
            url + "/api/camera_proxy_stream/" + entity_id,
            headers={"Authorization": "Bearer " + token},
        )
        return urllib.request.urlopen(req, timeout=10.0)
