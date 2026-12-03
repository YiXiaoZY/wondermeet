"""第三阶段排查：DDS 数据面是否通、哪些话题真的在出数据、本机 unitree_ros2 版本与文档。

用法：python scripts/probe_g1_rates.py [host] [user] [password]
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

echo "===== unitree_ros2 版本 ====="
cat ~/unitree_ros2/version.txt 2>&1
ls ~/unitree_ros2/docs 2>&1 | head
ls ~/unitree_ros2/example 2>&1 | head

echo "===== 可用的 unitree 消息类型 ====="
timeout 10 ros2 interface list 2>/dev/null | grep -i unitree | head -20

echo "===== 各话题是否在出数据 ====="
for t in /odommodestate /brainco/right/state /api/sport/response /lowstate; do
  echo "--- $t"
  timeout 6 ros2 topic hz "$t" 2>&1 | tail -2
done

echo "===== /lowstate 端点细节 ====="
timeout 6 ros2 topic info -v /lowstate 2>&1 | sed -n '1,40p'

echo "===== 发布器日志尾部 ====="
tail -n 20 ~/wondermeet_mqtt_ws/run.log 2>&1

echo "===== 已装的 g1.yaml ====="
grep -n 'lowstate_topic' ~/wondermeet_mqtt_ws/install/wondermeet_g1_mqtt/share/wondermeet_g1_mqtt/config/g1.yaml 2>&1
"""


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    _stdin, stdout, stderr = client.exec_command(SCRIPT, timeout=180)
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
