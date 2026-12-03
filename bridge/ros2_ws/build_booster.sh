#!/usr/bin/env bash
# 在 Booster K1 机载电脑上构建 wondermeet_booster_mqtt（只构建这一个包，不需要 unitree_hg）。
set -eo pipefail
WS_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source /opt/ros/"${ROS_DISTRO:-humble}"/setup.bash
source "${BOOSTER_INTERFACE_SETUP:-/opt/booster/BoosterRos2Interface/install/setup.bash}"
cd "$WS_ROOT"
exec colcon build --packages-select wondermeet_booster_mqtt --cmake-args -DCMAKE_BUILD_TYPE=Release "$@"
