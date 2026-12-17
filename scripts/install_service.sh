#!/usr/bin/env bash
# One-click installer for MasterPi-OmniVoice systemd autostart + Wi-Fi power-save disable.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOST="${MASTERPI_HOST:-pi@192.168.31.210}"
REMOTE_DIR="${MASTERPI_REMOTE_DIR:-/home/pi/masterpi_voice}"

echo "=== Installing MasterPi-OmniVoice Autostart Services on ${HOST} ==="
ssh -o BatchMode=yes -o ConnectTimeout=10 "${HOST}" "mkdir -p '${REMOTE_DIR}'"
scp -q "${ROOT_DIR}/scripts/run_service.sh" "${HOST}:${REMOTE_DIR}/run_service.sh"
scp -q "${ROOT_DIR}/systemd/masterpi-omnivoice.service" "${ROOT_DIR}/systemd/masterpi-wifi-nopowersave.service" "${HOST}:/tmp/"

ssh -o BatchMode=yes -o ConnectTimeout=10 "${HOST}" "
chmod +x '${REMOTE_DIR}/run_service.sh'

# Stop any legacy manual background PID first
if [ -f /tmp/masterpi_voice.pid ]; then
  kill \$(cat /tmp/masterpi_voice.pid) 2>/dev/null || true
  rm -f /tmp/masterpi_voice.pid
fi

sudo mv /tmp/masterpi-omnivoice.service /etc/systemd/system/masterpi-omnivoice.service
sudo mv /tmp/masterpi-wifi-nopowersave.service /etc/systemd/system/masterpi-wifi-nopowersave.service
sudo chmod 644 /etc/systemd/system/masterpi-omnivoice.service /etc/systemd/system/masterpi-wifi-nopowersave.service

sudo systemctl daemon-reload
sudo systemctl enable --now masterpi-wifi-nopowersave.service
sudo systemctl enable --now masterpi-omnivoice.service

sleep 2
echo '=== WIFI STATUS ==='
/sbin/iwconfig wlan0 2>/dev/null | grep -iE 'Power Management|Signal|Bit Rate' || true
echo '=== SERVICE STATUS ==='
sudo systemctl status masterpi-omnivoice.service --no-pager -l | head -n 25
"
