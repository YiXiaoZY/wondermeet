#!/usr/bin/env bash

set -Eeuo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"

if [[ ! "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
  echo "错误：PORT 必须是 1–65535 之间的整数。"
  exit 1
fi

# Defaults for this Linux deployment. Values already provided by .env win.
export WONDERMEET_MQTT_HOST="${WONDERMEET_MQTT_HOST:-127.0.0.1}"
export WONDERMEET_MQTT_PORT="${WONDERMEET_MQTT_PORT:-1883}"
export WONDERMEET_MQTT_TRANSPORT="${WONDERMEET_MQTT_TRANSPORT:-python}"
# Takeover control is on by default; set WONDERMEET_CONTROL_ENABLED=0 in .env to disable it.
export WONDERMEET_CONTROL_ENABLED="${WONDERMEET_CONTROL_ENABLED:-1}"

if [[ ! -x .venv/bin/python ]]; then
  echo "错误：未找到可用的 .venv/bin/python。"
  echo "请先在 $PROJECT_DIR 创建 Python 虚拟环境并安装 backend/requirements.txt。"
  exit 1
fi

if [[ ! -f frontend/dist/index.html ]]; then
  if ! command -v npm >/dev/null 2>&1; then
    echo "错误：前端尚未构建，并且系统中找不到 npm。"
    exit 1
  fi

  echo "首次启动：正在构建前端……"
  (
    cd frontend
    if [[ ! -d node_modules ]]; then
      npm ci
    fi
    npm run build
  )
fi

EMBEDDED_BROKER_PID=""

cleanup() {
  if [[ -n "$EMBEDDED_BROKER_PID" ]] && kill -0 "$EMBEDDED_BROKER_PID" 2>/dev/null; then
    kill "$EMBEDDED_BROKER_PID" 2>/dev/null || true
    wait "$EMBEDDED_BROKER_PID" 2>/dev/null || true
  fi
}

trap cleanup EXIT

port_is_open() {
  .venv/bin/python - "$1" "$2" <<'PY'
import socket
import sys

host, port = sys.argv[1], int(sys.argv[2])
try:
    with socket.create_connection((host, port), timeout=0.3):
        pass
except OSError:
    raise SystemExit(1)
PY
}

if [[ "$WONDERMEET_MQTT_HOST" == "127.0.0.1" || \
      "$WONDERMEET_MQTT_HOST" == "localhost" ]]; then
  if ! port_is_open "$WONDERMEET_MQTT_HOST" "$WONDERMEET_MQTT_PORT"; then
    if [[ ! -x .venv/bin/amqtt ]]; then
      echo "错误：本机 MQTT Broker 未运行，且 .venv 中未安装 amqtt。"
      echo "请执行：.venv/bin/python -m pip install 'amqtt>=0.11,<1'"
      exit 1
    fi

    mkdir -p backend/data
    BROKER_LOG="backend/data/amqtt.log"
    .venv/bin/amqtt -c scripts/mqtt_broker.yaml >>"$BROKER_LOG" 2>&1 &
    EMBEDDED_BROKER_PID="$!"

    for _ in {1..30}; do
      if port_is_open "$WONDERMEET_MQTT_HOST" "$WONDERMEET_MQTT_PORT"; then
        break
      fi
      if ! kill -0 "$EMBEDDED_BROKER_PID" 2>/dev/null; then
        break
      fi
      sleep 0.1
    done

    if ! port_is_open "$WONDERMEET_MQTT_HOST" "$WONDERMEET_MQTT_PORT"; then
      echo "错误：内置 MQTT Broker 启动失败。最近日志："
      tail -n 20 "$BROKER_LOG" 2>/dev/null || true
      exit 1
    fi

    echo "已启动内置 MQTT Broker：0.0.0.0:${WONDERMEET_MQTT_PORT}"
  fi
fi

if command -v curl >/dev/null 2>&1 && \
   curl --silent --fail --max-time 1 "http://127.0.0.1:${PORT}/api/v1/health" >/dev/null 2>&1; then
  echo "WonderMeet 已经在运行：http://127.0.0.1:${PORT}"
  exit 0
fi

if command -v ss >/dev/null 2>&1 && \
   ss -ltn "sport = :${PORT}" 2>/dev/null | tail -n +2 | grep -q .; then
  echo "错误：端口 ${PORT} 已被其他程序占用。"
  echo "可执行 PORT=8001 bash start.sh 改用 8001 端口。"
  exit 1
fi

LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"

echo "WonderMeet 正在启动……"
echo "本机访问：http://127.0.0.1:${PORT}"
if [[ -n "$LAN_IP" ]]; then
  echo "局域网访问：http://${LAN_IP}:${PORT}"
fi
echo "MQTT：${WONDERMEET_MQTT_HOST}:${WONDERMEET_MQTT_PORT}"
echo "按 Ctrl+C 停止服务。"

.venv/bin/python -m uvicorn backend.app.main:app \
  --host "$HOST" \
  --port "$PORT"
