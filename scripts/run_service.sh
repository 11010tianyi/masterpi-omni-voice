#!/usr/bin/env bash
# Startup wrapper for systemd service: waits for MasterPi RPC (9030) and PulseAudio,
# enforces Waveshare anti-howling audio mixer settings, then execs assistant.py.
set -u

export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export PULSE_RUNTIME_PATH="${XDG_RUNTIME_DIR}/pulse"

# 1. Wait up to 45s for MasterPi.py JSON-RPC (9030)
for _ in $(seq 1 45); do
  if python3 -c "import socket; s=socket.create_connection(('127.0.0.1', 9030), 1); s.close()" 2>/dev/null; then
    break
  fi
  sleep 1
done

# 2. Wait up to 35s for PulseAudio user daemon (start it if needed)
for _ in $(seq 1 35); do
  if [ -S "${XDG_RUNTIME_DIR}/pulse/native" ]; then
    break
  fi
  pulseaudio --check 2>/dev/null || pulseaudio --start 2>/dev/null || true
  sleep 1
done

# 3. Configure Waveshare USB TO AUDIO as PulseAudio & ALSA default (mute Mic Playback loopback!)
amixer -c Device sset Mic playback 0% mute >/dev/null 2>&1 || true
amixer -c Device sset Mic capture 95% cap >/dev/null 2>&1 || true
amixer -c Device sset Speaker 80% unmute >/dev/null 2>&1 || true

SINK="$(timeout 3 pactl list short sinks 2>/dev/null | grep -iE 'Solid_State|USB_PnP|Device' | head -n1 | awk '{print $2}')"
SRC="$(timeout 3 pactl list short sources 2>/dev/null | grep -v '\.monitor' | grep -iE 'Solid_State|USB_PnP|Device' | head -n1 | awk '{print $2}')"
if [ -n "${SINK}" ]; then
  timeout 3 pactl set-default-sink "${SINK}" >/dev/null 2>&1 || true
  timeout 3 pactl set-sink-mute "${SINK}" 0 >/dev/null 2>&1 || true
  timeout 3 pactl set-sink-volume "${SINK}" 80% >/dev/null 2>&1 || true
fi
if [ -n "${SRC}" ]; then
  timeout 3 pactl set-default-source "${SRC}" >/dev/null 2>&1 || true
  timeout 3 pactl set-source-mute "${SRC}" 0 >/dev/null 2>&1 || true
  timeout 3 pactl set-source-volume "${SRC}" 95% >/dev/null 2>&1 || true
fi

# 4. Exec main assistant directly so systemd tracks Python PID & delivers SIGTERM cleanly
exec python3 -u /home/pi/masterpi_voice/assistant.py
