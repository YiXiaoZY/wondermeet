#!/usr/bin/env bash
# 前台运行 PM01 只读遥测节点（供 systemd 调用，也可手动执行）。
# 只启动遥测节点，不启动控制节点。
set -eo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PARAMS_FILE="${PM01_TELEMETRY_PARAMS:-$HOME/.config/wondermeet/pm01_telemetry.yaml}"
ENGINEAI_WS="${ENGINEAI_WS:-/home/ubuntu/source/engineai_workspace/install}"

# 与机器人 /app 运行栈保持同一 DDS 域，否则看不到 /motion、/hardware 话题。
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-69}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export RMW_IMPLEMENTATION="${RMW_IMPLEMENTATION:-rmw_cyclonedds_cpp}"
export CYCLONEDDS_URI="${CYCLONEDDS_URI:-file:///app/applications/install/bringup/cyclonedds.xml}"

source /opt/ros/humble/setup.bash
source "$ENGINEAI_WS/setup.bash"      # interface_protocol 消息包
source "$PKG_DIR/install/setup.bash"  # 本包（在 $PKG_DIR 下 colcon build 生成）

if [ ! -r "$PARAMS_FILE" ]; then
  echo "找不到参数文件: $PARAMS_FILE" >&2
  exit 1
fi

exec ros2 launch wondermeet_engineai_mqtt pm01_telemetry.launch.py "params_file:=$PARAMS_FILE"
