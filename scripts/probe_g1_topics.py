"""第二阶段排查：确认 /lowstate 到底有没有数据、机器人本体服务是否在跑。

用法：python scripts/probe_g1_topics.py [host] [user] [password]
"""
import sys

import paramiko

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.129"
USER = sys.argv[2] if len(sys.argv) > 2 else "unitree"
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else "123"

SCRIPT = r"""
set +e
source /opt/ros/humble/setup.bash 2>/dev/null
source ~/unitree_ros2/setup.sh 2>/dev/null
echo "RMW=[$RMW_IMPLEMENTATION] DOMAIN=[$ROS_DOMAIN_ID]"

echo "===== /lowstate 端点 ====="
timeout 6 ros2 topic info -v /lowstate 2>&1 | grep -Ei 'Type|Publisher count|Reliability|Node name' | head -10

echo "===== /lowstate 频率（12 秒） ====="
timeout 12 ros2 topic hz /lowstate 2>&1 | tail -5

echo "===== /lowstate 一帧 ====="
timeout 12 ros2 topic echo /lowstate --once 2>&1 | head -15

echo "===== /lf/bmsstate 频率（6 秒） ====="
timeout 6 ros2 topic hz /lf/bmsstate 2>&1 | tail -3

echo "===== 机器人本体服务 ====="
systemctl list-units --type=service --all 2>/dev/null | grep -Ei 'unitree|g1|sport|dds|lowlevel' | head -20
ls /etc/systemd/system/*.service 2>/dev/null | head -20

echo "===== 网络（机器人内网） ====="
ping -c 2 -W 1 192.168.123.161 2>&1 | tail -3
ip route get 192.168.123.161 2>&1

echo "===== 本体程序 ====="
ps -ef | grep -Ei 'sport|lowlevel|unitree_|g1_' | grep -v grep | head -10
"""


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    _stdin, stdout, stderr = client.exec_command(SCRIPT, timeout=120)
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
