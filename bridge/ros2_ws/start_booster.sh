#!/usr/bin/env bash
# Booster K1 发布器启动脚本：单实例锁 + ROS2 / booster_interface / 本工作空间环境。
set -eo pipefail
WS_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec 9>"$WS_ROOT/.booster_publisher.lock"
if ! flock -n 9; then
  echo "Booster MQTT 发布器已在运行。" >&2
  exit 1
fi
INTERFACE_SETUP="${BOOSTER_INTERFACE_SETUP:-/opt/booster/BoosterRos2Interface/install/setup.bash}"
if [ ! -f "$INTERFACE_SETUP" ]; then
  echo "找不到 booster_interface 环境：$INTERFACE_SETUP；请设置 BOOSTER_INTERFACE_SETUP" >&2
  exit 1
fi
source /opt/ros/"${ROS_DISTRO:-humble}"/setup.bash
source "$INTERFACE_SETUP"
if [ ! -f "$WS_ROOT/install/setup.bash" ]; then
  echo "请先在 $WS_ROOT 执行 bash build_booster.sh" >&2
  exit 1
fi
source "$WS_ROOT/install/setup.bash"
# K1 的 DDS 只在 127.0.0.1 / 内部网卡 + SHM 上通信，必须用厂商的 Fast DDS 配置才能发现话题。
export FASTRTPS_DEFAULT_PROFILES_FILE="${FASTRTPS_DEFAULT_PROFILES_FILE:-/opt/booster/BoosterRos2/fastdds_profile.xml}"
exec ros2 launch wondermeet_booster_mqtt k1_mqtt.launch.py "$@"
