#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
MasterPi Omni-Console Web Server (HTTP :8090 + self-signed HTTPS :8443)
Provides:
  - Live MJPEG video proxy (/api/video_feed) & snapshot (/api/snapshot)
  - Real-time SSE event stream (/api/events) for chat, tool calls, WonderEcho & logs
  - Online AI text chat (/api/chat/text) & browser voice chat (/api/chat/audio)
  - One-click Pi Waveshare Realtime voice trigger (/api/realtime/start & /stop)
  - Direct chassis, 5-servo arm, wheel lock, memory CRUD & 100-command WonderEcho simulator
"""
import json
import os
import queue
import ssl
import subprocess
import threading
import time
import urllib.request

from flask import Flask, Response, jsonify, request, send_file, stream_with_context
from werkzeug.serving import make_server

from offline_commands import CAM_URL, COMMAND_NAMES, EMERGENCY_STOP_ID, ONLINE_AI_IDS

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UI_HTML_PATH = os.path.join(BASE_DIR, "web_ui.html")
CERT_DIR = os.path.join(BASE_DIR, "certs")
CERT_FILE = os.path.join(CERT_DIR, "cert.pem")
KEY_FILE = os.path.join(CERT_DIR, "key.pem")


def ensure_self_signed_cert():
    if os.path.exists(CERT_FILE) and os.path.exists(KEY_FILE):
        return CERT_FILE, KEY_FILE
    os.makedirs(CERT_DIR, exist_ok=True)
    # Generate a long-lived self-signed cert with SANs for LAN IP & mDNS so HTTPS mic works
    cfg_path = os.path.join(CERT_DIR, "openssl.cnf")
    cfg = (
        "[req]\n"
        "default_bits = 2048\n"
        "prompt = no\n"
        "default_md = sha256\n"
        "x509_extensions = v3_req\n"
        "distinguished_name = dn\n"
        "[dn]\n"
        "CN = MasterPi-OmniConsole\n"
        "[v3_req]\n"
        "subjectAltName = @alt_names\n"
        "[alt_names]\n"
        "DNS.1 = raspberrypi.local\n"
        "DNS.2 = localhost\n"
        "IP.1 = 127.0.0.1\n"
        "IP.2 = 192.168.31.210\n"
    )
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(cfg)
    subprocess.run(
        [
            "openssl", "req", "-x509", "-nodes", "-days", "3650",
            "-newkey", "rsa:2048",
            "-keyout", KEY_FILE, "-out", CERT_FILE,
            "-config", cfg_path,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.chmod(KEY_FILE, 0o600)
    return CERT_FILE, KEY_FILE


def build_command_catalog():
    """Group all WonderEcho command IDs into clean categories for the Web simulator."""
    groups = [
        ("核心路由", [0x09, 0x1A, 0xB2]),
        ("底盘与调速", [0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x0D, 0x0E, 0x1D, 0x1F, 0x20]),
        ("机械臂互动与趣味", [
            0x0A, 0x0B, 0x0C, 0x0F, 0x10, 0x11, 0x12, 0x13,
            0x1B, 0x1C, 0x1E, 0x74, 0x75, 0x76, 0x77, 0x78,
            0x79, 0x7A, 0x7B, 0x7C, 0x7D, 0x7E, 0x7F,
        ]),
        ("灯光与原厂视觉", [
            0x29, 0x2A, 0x2B, 0x2C, 0x2D, 0x2E, 0x2F, 0x30,
            0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0x38,
            0x39, 0x3A, 0x3B, 0x3C, 0x3D,
        ]),
        ("智能家居创意映射", [0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69]),
        ("万能动作 1-15（逗猫/走位/拍照）", list(range(0x80, 0x8A)) + list(range(0xA1, 0xA6))),
        ("万能动作 16-30（独舞/状态/锁轮）", list(range(0xA6, 0xB5))),
    ]
    seen = set()
    out = []
    for title, codes in groups:
        items = []
        for c in codes:
            if c in COMMAND_NAMES and c not in seen:
                seen.add(c)
                items.append({"code": c, "hex": "0x{:02X}".format(c), "name": COMMAND_NAMES[c]})
        if items:
            out.append({"group": title, "items": items})
    # Include any remaining ungrouped codes
    rest = []
    for c in sorted(COMMAND_NAMES.keys()):
        if c not in seen:
            rest.append({"code": c, "hex": "0x{:02X}".format(c), "name": COMMAND_NAMES[c]})
    if rest:
        out.append({"group": "其他命令词", "items": rest})
    return out


def create_app(bridge):
    app = Flask(__name__)
    app.config["JSON_AS_ASCII"] = False

    @app.route("/")
    def index():
        return send_file(UI_HTML_PATH)

    @app.route("/api/video_feed")
    def video_feed():
        stream_url = CAM_URL.replace("action=snapshot", "action=stream")
        try:
            upstream = urllib.request.urlopen(stream_url, timeout=5.0)
            ctype = upstream.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=boundarydonotcross")
        except Exception as e:
            return jsonify({"ok": False, "error": "Camera stream unavailable: " + str(e)}), 503

        def generate():
            try:
                while True:
                    chunk = upstream.read(8192)
                    if not chunk:
                        break
                    yield chunk
            except GeneratorExit:
                pass
            except Exception:
                pass
            finally:
                try:
                    upstream.close()
                except Exception:
                    pass

        return Response(stream_with_context(generate()), content_type=ctype)

    @app.route("/api/snapshot")
    def snapshot():
        save_flag = request.args.get("save", "0") == "1"
        if save_flag:
            path = bridge.ctrl._take_photo(prefix="web")
            if not path or not os.path.exists(path):
                return jsonify({"ok": False, "error": "Snapshot failed"}), 500
            bridge.event_hub.publish("log", {"msg": "WEB_PHOTO saved: " + os.path.basename(path)})
            return jsonify({"ok": True, "path": path, "filename": os.path.basename(path)})
        try:
            jpg = urllib.request.urlopen(CAM_URL, timeout=3.0).read()
            return Response(jpg, mimetype="image/jpeg")
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 503

    @app.route("/api/status")
    def status():
        return jsonify(bridge.get_full_status())

    @app.route("/api/settings", methods=["GET", "POST"])
    def settings_api():
        if request.method == "GET":
            return jsonify({
                "ok": True,
                "voice_mode": bridge.get_voice_mode(),
                "chat_model": bridge.get_chat_model(),
            })
        body = request.get_json(silent=True) or {}
        out = {"ok": True}
        if "voice_mode" in body:
            r1 = bridge.set_voice_mode(body["voice_mode"])
            if not r1.get("ok"):
                return jsonify(r1), 400
            out["voice_mode"] = r1["voice_mode"]
        if "chat_model" in body:
            r2 = bridge.set_chat_model(body["chat_model"])
            if not r2.get("ok"):
                return jsonify(r2), 400
            out["chat_model"] = r2["chat_model"]
        out.setdefault("voice_mode", bridge.get_voice_mode())
        out.setdefault("chat_model", bridge.get_chat_model())
        return jsonify(out)

    @app.route("/api/events")
    def events():
        q = bridge.event_hub.subscribe()

        def gen():
            try:
                # Replay recent chat & log events immediately
                for ev in bridge.event_hub.snapshot():
                    yield "data: {}\n\n".format(json.dumps(ev, ensure_ascii=False))
                while True:
                    try:
                        ev = q.get(timeout=15.0)
                        yield "data: {}\n\n".format(json.dumps(ev, ensure_ascii=False))
                    except queue.Empty:
                        yield ": keepalive\n\n"
            except GeneratorExit:
                pass
            finally:
                bridge.event_hub.unsubscribe(q)

        resp = Response(stream_with_context(gen()), mimetype="text/event-stream")
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp

    @app.route("/api/chat/text", methods=["POST"])
    def chat_text():
        body = request.get_json(silent=True) or {}
        text = (body.get("text") or "").strip()
        if not text:
            return jsonify({"ok": False, "error": "empty text"}), 400
        speak_robot = bool(body.get("speak_robot", True))
        speak_web = bool(body.get("speak_web", False))
        res = bridge.chat_text(text, speak_robot=speak_robot, speak_web=speak_web)
        return jsonify(res)

    @app.route("/api/chat/audio", methods=["POST"])
    def chat_audio():
        body = request.get_json(silent=True) or {}
        audio_b64 = (body.get("audio_b64") or "").strip()
        if not audio_b64:
            return jsonify({"ok": False, "error": "empty audio_b64"}), 400
        speak_robot = bool(body.get("speak_robot", True))
        speak_web = bool(body.get("speak_web", False))
        res = bridge.chat_audio(audio_b64, speak_robot=speak_robot, speak_web=speak_web)
        return jsonify(res)

    @app.route("/api/realtime/start", methods=["POST"])
    def realtime_start():
        ok, msg = bridge.request_realtime_start()
        return jsonify({"ok": ok, "message": msg})

    @app.route("/api/realtime/stop", methods=["POST"])
    def realtime_stop():
        bridge.request_stop_all()
        return jsonify({"ok": True, "message": "Emergency stop / standby requested"})

    @app.route("/api/offline/exec", methods=["POST"])
    def offline_exec():
        body = request.get_json(silent=True) or {}
        raw_code = body.get("code")
        try:
            code = int(raw_code, 0) if isinstance(raw_code, str) else int(raw_code)
        except Exception:
            return jsonify({"ok": False, "error": "invalid code"}), 400
        cname = COMMAND_NAMES.get(code, "unknown")
        if code == EMERGENCY_STOP_ID:
            bridge.request_stop_all()
            return jsonify({"ok": True, "code": code, "name": cname, "mode": "stop"})
        if code in ONLINE_AI_IDS:
            ok, msg = bridge.request_realtime_start()
            return jsonify({"ok": ok, "code": code, "name": cname, "mode": "online_ai", "message": msg})
        bridge.ctrl.dispatch_async(code)
        bridge.event_hub.publish("log", {"msg": "WEB_OFFLINE_EXEC code=0x{:02x} ({})".format(code, cname)})
        return jsonify({"ok": True, "code": code, "name": cname, "mode": "offline"})

    @app.route("/api/chassis/move", methods=["POST"])
    def chassis_move():
        body = request.get_json(silent=True) or {}
        action = body.get("action", "stop")
        dist = body.get("distance_cm", 40)
        angle = body.get("angle_deg", 90)
        res = bridge.run_chassis(action, dist, angle)
        return jsonify(res)

    @app.route("/api/arm/action", methods=["POST"])
    def arm_action():
        body = request.get_json(silent=True) or {}
        res = bridge.run_arm_action(
            body.get("action", "rest"),
            body.get("count", None),
            body.get("speed", "normal"),
        )
        return jsonify(res)

    @app.route("/api/arm/servos", methods=["POST"])
    def arm_servos():
        body = request.get_json(silent=True) or {}
        res = bridge.run_arm_servos(
            mode=body.get("mode", "pose"),
            targets=body.get("targets"),
            duration_ms=body.get("duration_ms", 350),
        )
        return jsonify(res)

    @app.route("/api/wheels/lock", methods=["POST"])
    def wheels_lock():
        body = request.get_json(silent=True) or {}
        locked = bool(body.get("locked", False))
        bridge.ctrl.set_wheels_locked(locked)
        bridge.event_hub.publish("status", {"wheels_locked": locked})
        return jsonify({"ok": True, "wheels_locked": locked})

    @app.route("/api/memory", methods=["GET", "POST", "DELETE"])
    def memory_api():
        if request.method == "GET":
            return jsonify(bridge.get_memory())
        body = request.get_json(silent=True) or {}
        if request.method == "POST":
            return jsonify(bridge.add_fact(body.get("fact", "")))
        return jsonify(bridge.remove_fact(body.get("keyword", "")))

    @app.route("/api/memory/history", methods=["DELETE"])
    def memory_history_clear():
        return jsonify(bridge.clear_history())

    @app.route("/api/commands")
    def commands():
        return jsonify({"groups": build_command_catalog()})

    @app.route("/api/logs")
    def logs():
        return jsonify({"lines": bridge.get_recent_logs(120)})

    # ==================== Home Assistant (HASS) Proxy & Controls ====================

    @app.route("/api/hass/summary")
    def hass_summary():
        return jsonify(bridge.hass.get_summary())

    @app.route("/api/hass/control", methods=["POST"])
    def hass_control():
        body = request.get_json(silent=True) or {}
        target = (body.get("entity_id") or body.get("target") or "").strip()
        action = (body.get("action") or "toggle").strip()
        value = body.get("value", None)
        if not target:
            return jsonify({"ok": False, "error": "entity_id or target required"}), 400
        res = bridge.hass.control_device(target, action=action, value=value)
        bridge.event_hub.publish("log", {"msg": "WEB_HASS_CTRL {} ({}) -> {}".format(target, action, res.get("new_state", res.get("error")))})
        return jsonify(res)

    @app.route("/api/hass/camera/<entity_id>/snapshot")
    def hass_camera_snapshot(entity_id):
        jpg, item, err = bridge.hass.get_camera_snapshot(entity_id)
        if err or not jpg:
            return jsonify({"ok": False, "error": err or "snapshot unavailable"}), 503
        return Response(jpg, mimetype="image/jpeg")

    @app.route("/api/hass/camera/<entity_id>/stream")
    def hass_camera_stream(entity_id):
        try:
            upstream = bridge.hass.open_camera_stream(entity_id)
            ctype = upstream.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 503

        def generate():
            try:
                while True:
                    chunk = upstream.read(8192)
                    if not chunk:
                        break
                    yield chunk
            except GeneratorExit:
                pass
            except Exception:
                pass
            finally:
                try:
                    upstream.close()
                except Exception:
                    pass

        return Response(stream_with_context(generate()), content_type=ctype)

    @app.route("/api/hass/camera/<entity_id>/analyze", methods=["POST"])
    def hass_camera_analyze(entity_id):
        body = request.get_json(silent=True) or {}
        question = (body.get("question") or "").strip()
        res = bridge.analyze_hass_camera(entity_id, question=question)
        return jsonify(res)

    return app


def start_web_servers(bridge, http_port=8090, https_port=8443):
    """Start threaded HTTP + self-signed HTTPS Flask servers as daemon threads."""
    app = create_app(bridge)

    # Silence verbose per-request werkzeug logs so /tmp/masterpi_voice.log stays clean
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    servers = []

    def _run_http():
        try:
            srv = make_server("0.0.0.0", http_port, app, threaded=True)
            servers.append(srv)
            bridge.log("WEB_CONSOLE HTTP listening on http://0.0.0.0:{}".format(http_port))
            srv.serve_forever()
        except Exception as e:
            bridge.log("WEB_CONSOLE HTTP error: {}: {}".format(type(e).__name__, e))

    t_http = threading.Thread(target=_run_http, daemon=True)
    t_http.start()

    def _run_https():
        try:
            cert, key = ensure_self_signed_cert()
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=cert, keyfile=key)
            srv = make_server("0.0.0.0", https_port, app, threaded=True, ssl_context=ctx)
            servers.append(srv)
            bridge.log("WEB_CONSOLE HTTPS listening on https://0.0.0.0:{} (browser mic enabled)".format(https_port))
            srv.serve_forever()
        except Exception as e:
            bridge.log("WEB_CONSOLE HTTPS error: {}: {}".format(type(e).__name__, e))

    t_https = threading.Thread(target=_run_https, daemon=True)
    t_https.start()
    return servers
