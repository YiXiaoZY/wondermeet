#!/usr/bin/env bash
set -eo pipefail
WS_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec 9>"$WS_ROOT/.publisher.lock"
if ! flock -n 9; then
  echo "G1 MQTT 发布器已在运行。" >&2
  exit 1
fi
UNITREE_SETUP="${UNITREE_ROS_SETUP:-$HOME/unitree_ros2/setup.sh}"
if [ ! -f "$UNITREE_SETUP" ]; then
  echo "找不到宇树 ROS2 环境：$UNITREE_SETUP；请设置 UNITREE_ROS_SETUP" >&2
  exit 1
fi
source "$UNITREE_SETUP"
if [ ! -f "$WS_ROOT/install/setup.bash" ]; then
  echo "请先在 $WS_ROOT 执行 colcon build --packages-select wondermeet_g1_mqtt" >&2
  exit 1
fi
source "$WS_ROOT/install/setup.bash"
exec ros2 launch wondermeet_g1_mqtt g1_mqtt.launch.py "$@"
