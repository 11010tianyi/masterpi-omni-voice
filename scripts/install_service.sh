#!/usr/bin/env bash
# One-click installer for MasterPi-OmniVoice systemd autostart + Wi-Fi power-save disable.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOST="${MASTERPI_HOST:-pi@192.168.31.210}"
REMOTE_DIR="${MASTERPI_REMOTE_DIR:-/home/pi/masterpi_voice}"

echo "=== Installing MasterPi-OmniVoice Autostart Services on ${HOST} ==="
COPYFILE_DISABLE=1 tar -C "${ROOT_DIR}" -czf - \
  scripts/run_service.sh \
  systemd/masterpi-omnivoice.service \
  systemd/masterpi-wifi-nopowersave.service \
  systemd/masterpi-gemini-tunnel.service \
| ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 "${HOST}" "
sudo /sbin/iwconfig wlan0 power off 2>/dev/null || true
mkdir -p '${REMOTE_DIR}' /tmp/mp_svc_stage
tar -xzf - -C /tmp/mp_svc_stage
cp /tmp/mp_svc_stage/scripts/run_service.sh '${REMOTE_DIR}/run_service.sh'
chmod +x '${REMOTE_DIR}/run_service.sh'

if [ -f /tmp/masterpi_voice.pid ]; then
  kill \$(cat /tmp/masterpi_voice.pid) 2>/dev/null || true
  rm -f /tmp/masterpi_voice.pid
fi

sudo cp /tmp/mp_svc_stage/systemd/masterpi-omnivoice.service /etc/systemd/system/masterpi-omnivoice.service
sudo cp /tmp/mp_svc_stage/systemd/masterpi-wifi-nopowersave.service /etc/systemd/system/masterpi-wifi-nopowersave.service
sudo cp /tmp/mp_svc_stage/systemd/masterpi-gemini-tunnel.service /etc/systemd/system/masterpi-gemini-tunnel.service
sudo chmod 644 /etc/systemd/system/masterpi-omnivoice.service /etc/systemd/system/masterpi-wifi-nopowersave.service /etc/systemd/system/masterpi-gemini-tunnel.service
rm -rf /tmp/mp_svc_stage

sudo systemctl daemon-reload
sudo systemctl enable --now masterpi-wifi-nopowersave.service
if [ -f /home/pi/.ssh/id_ed25519_ali_tunnel ]; then
  sudo systemctl enable --now masterpi-gemini-tunnel.service
fi
rm -f /tmp/masterpi_voice.log
sudo systemctl enable --now masterpi-omnivoice.service

sleep 2.5
echo '=== WIFI STATUS ==='
/sbin/iwconfig wlan0 2>/dev/null | grep -iE 'Power Management|Signal|Bit Rate' || true
echo '=== SERVICE STATUS ==='
sudo systemctl status masterpi-omnivoice.service --no-pager -l | head -n 25
"
