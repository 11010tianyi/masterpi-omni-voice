#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOST="${MASTERPI_HOST:-pi@192.168.31.210}"
REMOTE_DIR="${MASTERPI_REMOTE_DIR:-/home/pi/masterpi_voice}"

echo "=== MasterPi-OmniVoice Deploy ==="
echo "Target: ${HOST}:${REMOTE_DIR}"

python3 "${ROOT_DIR}/scripts/verify_coverage.py"

echo "Uploading src/, scripts/run_service.sh, and docs/USER_MANUAL.md ..."
ssh -o BatchMode=yes -o ConnectTimeout=10 "${HOST}" "mkdir -p '${REMOTE_DIR}/photos'"
scp -q "${ROOT_DIR}/src/offline_commands.py" "${ROOT_DIR}/src/assistant.py" "${ROOT_DIR}/scripts/run_service.sh" "${HOST}:${REMOTE_DIR}/"
scp -q "${ROOT_DIR}/docs/USER_MANUAL.md" "${HOST}:${REMOTE_DIR}/USER_MANUAL.md"

echo "Compiling remotely and restarting service ..."
ssh -o BatchMode=yes -o ConnectTimeout=10 "${HOST}" "
chmod +x '${REMOTE_DIR}/assistant.py' '${REMOTE_DIR}/offline_commands.py' '${REMOTE_DIR}/run_service.sh'
python3 -m py_compile '${REMOTE_DIR}/offline_commands.py' '${REMOTE_DIR}/assistant.py' && echo 'REMOTE_COMPILE_OK'
sudo /sbin/iwconfig wlan0 power off 2>/dev/null || true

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
