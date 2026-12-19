#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOST="${MASTERPI_HOST:-pi@192.168.31.210}"
REMOTE_DIR="${MASTERPI_REMOTE_DIR:-/home/pi/masterpi_voice}"

echo "=== MasterPi-OmniVoice Deploy ==="
echo "Target: ${HOST}:${REMOTE_DIR}"

python3 "${ROOT_DIR}/scripts/verify_coverage.py"

echo "Streaming files in a single compressed SSH session ..."
COPYFILE_DISABLE=1 tar -C "${ROOT_DIR}" -czf - \
  src/offline_commands.py \
  src/hass_client.py \
  src/assistant.py \
  src/web_console.py \
  src/web_ui.html \
  scripts/run_service.sh \
  docs/USER_MANUAL.md \
| ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 "${HOST}" "
sudo /sbin/iwconfig wlan0 power off 2>/dev/null || true
mkdir -p '${REMOTE_DIR}/photos' '${REMOTE_DIR}/.prev_backup' /tmp/mp_stage
for f in offline_commands.py hass_client.py assistant.py web_console.py web_ui.html run_service.sh USER_MANUAL.md; do
  [ -f '${REMOTE_DIR}/'\"\$f\" ] && cp -p '${REMOTE_DIR}/'\"\$f\" '${REMOTE_DIR}/.prev_backup/'\"\$f\" || true
done
tar -xzf - -C /tmp/mp_stage
cp /tmp/mp_stage/src/offline_commands.py '${REMOTE_DIR}/offline_commands.py'
cp /tmp/mp_stage/src/hass_client.py '${REMOTE_DIR}/hass_client.py'
cp /tmp/mp_stage/src/assistant.py '${REMOTE_DIR}/assistant.py'
cp /tmp/mp_stage/src/web_console.py '${REMOTE_DIR}/web_console.py'
cp /tmp/mp_stage/src/web_ui.html '${REMOTE_DIR}/web_ui.html'
cp /tmp/mp_stage/scripts/run_service.sh '${REMOTE_DIR}/run_service.sh'
cp /tmp/mp_stage/docs/USER_MANUAL.md '${REMOTE_DIR}/USER_MANUAL.md'
rm -rf /tmp/mp_stage
chmod +x '${REMOTE_DIR}/assistant.py' '${REMOTE_DIR}/offline_commands.py' '${REMOTE_DIR}/hass_client.py' '${REMOTE_DIR}/web_console.py' '${REMOTE_DIR}/run_service.sh'
python3 -m py_compile '${REMOTE_DIR}/offline_commands.py' '${REMOTE_DIR}/hass_client.py' '${REMOTE_DIR}/assistant.py' '${REMOTE_DIR}/web_console.py' && echo 'REMOTE_COMPILE_OK'

if systemctl list-unit-files | grep -q '^masterpi-omnivoice.service'; then
  rm -f /tmp/masterpi_voice.log
  sudo systemctl restart masterpi-omnivoice.service
  sleep 2.5
  sudo systemctl status masterpi-omnivoice.service --no-pager -l | head -n 20
else
  if [ -f /tmp/masterpi_voice.pid ]; then
    OLD_PID=\$(cat /tmp/masterpi_voice.pid)
    kill \"\$OLD_PID\" 2>/dev/null || true
    sleep 0.8
  fi
  rm -f /tmp/masterpi_voice.log
  setsid env XDG_RUNTIME_DIR=/run/user/1000 python3 -u '${REMOTE_DIR}/assistant.py' > /tmp/masterpi_voice.log 2>&1 < /dev/null &
  echo \$! > /tmp/masterpi_voice.pid
  sleep 2
  ps -fp \$(cat /tmp/masterpi_voice.pid)
fi
echo '=== STARTUP LOG ==='
tail -n 15 /tmp/masterpi_voice.log 2>/dev/null || true
"
