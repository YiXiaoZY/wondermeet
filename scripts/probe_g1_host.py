"""在 G1 板载 NX 上执行一组只读排查命令（ssh 密码登录，仅用于现场排障）。

用法：python scripts/probe_g1_host.py [host] [user] [password]
"""
import sys

import paramiko

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.129"
USER = sys.argv[2] if len(sys.argv) > 2 else "unitree"
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else "123"

SCRIPT = r"""
set +e
echo "===== 主机 / 用户 ====="
hostname; whoami; uname -r; date
echo
echo "===== 家目录 ====="
ls -a ~
echo
echo "===== unitree_ros2 ====="
ls ~/unitree_ros2 2>&1 | head -20
echo "--- install 目录"
ls ~/unitree_ros2/install 2>&1 | head -20
echo "--- setup 脚本内容"
for f in ~/unitree_ros2/setup.sh ~/unitree_ros2/setup_local.sh ~/unitree_ros2/setup_default.sh; do
  if [ -f "$f" ]; then echo "### $f"; cat "$f"; break; fi
done
echo "--- cyclonedds 配置"
ls ~/cyclonedds* 2>&1 | head; cat ~/cyclonedds.xml 2>/dev/null | head -30
echo
echo "===== ROS 安装 ====="
ls /opt/ros 2>&1
echo "RMW_IMPLEMENTATION=[$RMW_IMPLEMENTATION] ROS_DOMAIN_ID=[$ROS_DOMAIN_ID] CYCLONEDDS_URI=[$CYCLONEDDS_URI]"
echo "--- dds 库"
ldconfig -p 2>/dev/null | grep -Ei 'cyclonedds|fastrtps' | head
echo
echo "===== 网卡 ====="
ip -br addr 2>&1 | head -10
echo
echo "===== wondermeet_mqtt_ws ====="
ls ~/wondermeet_mqtt_ws 2>&1 | head
cat ~/wondermeet_mqtt_ws/start.sh 2>/dev/null
echo "--- 机器人端密钥文件"
ls -l ~/.config/wondermeet/ 2>&1
echo
echo "===== 相关进程 ====="
ps -ef | grep -Ei 'unitree|sport_mode|lowlevel|g1_|dds|ros2' | grep -v grep | head -20
echo
echo "===== 相关服务 ====="
systemctl list-units --type=service --state=running 2>/dev/null | grep -Ei 'unitree|sport|g1|dds' | head
echo
echo "===== 话题（默认 RMW） ====="
source /opt/ros/humble/setup.bash 2>/dev/null
source ~/wondermeet_mqtt_ws/install/setup.bash 2>/dev/null
timeout 8 ros2 topic list 2>&1 | sort
echo
echo "===== 用 CycloneDDS 再看一次 ====="
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
timeout 8 ros2 topic list 2>&1 | sort
unset RMW_IMPLEMENTATION
echo
echo "===== /lowstate 频率 ====="
timeout 6 ros2 topic hz /lowstate 2>&1 | tail -4
"""


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    stdin, stdout, stderr = client.exec_command(SCRIPT, timeout=120)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    client.close()
    print(out)
    if err.strip():
        print("---- stderr ----")
        print(err)
    return 0


if __name__ == "__main__":
    sys.exit(main())
