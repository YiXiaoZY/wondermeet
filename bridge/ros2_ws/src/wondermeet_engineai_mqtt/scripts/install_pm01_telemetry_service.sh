#!/usr/bin/env bash
# 安装并启动 PM01 遥测 systemd 服务。用法：sudo bash scripts/install_pm01_telemetry_service.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "请用 sudo 运行" >&2
  exit 1
fi

SERVICE=wondermeet-pm01-telemetry
PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-$(stat -c %U "$PKG_DIR")}"
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"

if [ ! -f "$PKG_DIR/install/setup.bash" ]; then
  echo "未找到 $PKG_DIR/install，请先在该目录执行 colcon build" >&2
  exit 1
fi
chmod 755 "$PKG_DIR/scripts/run_pm01_telemetry.sh"

# 停掉之前用 nohup 手动启动的实例，避免两个节点同时发布。
PID_FILE="$PKG_DIR/pm01_telemetry.pid"
if [ -f "$PID_FILE" ]; then
  OLD="$(cat "$PID_FILE")"
  if ps -o cmd= -p "$OLD" 2>/dev/null | grep -q pm01_telemetry.launch.py; then
    kill -TERM -- "-$OLD" 2>/dev/null || kill -TERM "$OLD" || true
    sleep 2
  fi
  rm -f "$PID_FILE"
fi

sed -e "s|@USER@|$RUN_USER|g" -e "s|@HOME@|$RUN_HOME|g" -e "s|@PKG_DIR@|$PKG_DIR|g" \
  "$PKG_DIR/systemd/$SERVICE.service" > "/etc/systemd/system/$SERVICE.service"
chmod 644 "/etc/systemd/system/$SERVICE.service"

systemctl daemon-reload
systemctl enable "$SERVICE"
systemctl restart "$SERVICE"
sleep 3
systemctl --no-pager --lines=8 status "$SERVICE" || true
echo
echo "已安装：开机自启已启用。查看日志：journalctl -u $SERVICE -f"
