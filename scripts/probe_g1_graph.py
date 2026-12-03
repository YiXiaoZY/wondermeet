"""确认话题图变化的来源：开机时长、当前跑着哪些厂商应用、几个关键话题的发布者。

用法：python scripts/probe_g1_graph.py [host] [user] [password]
"""
import sys

import paramiko

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.129"
USER = sys.argv[2] if len(sys.argv) > 2 else "unitree"
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else "123"

CMD = r"""
set +e
echo "===== 开机时长 / 启动时间 ====="
uptime -p; uptime -s
echo
echo "===== 厂商应用进程（前 25 行） ====="
ps -ef --sort=-%mem | grep -Ei 'arm|dex3|gpt|slam|webrtc|audio|vui|voice|sport|lowlevel|unitree' | grep -v grep | awk '{print $1, $2, $8, $9, $10, $11}' | head -25
echo
echo "===== 关键话题发布者数量 ====="
source /opt/ros/humble/setup.bash 2>/dev/null
source ~/unitree_ros2/setup.sh 2>/dev/null
for t in /lowstate /lf/lowstate /lf/bmsstate /sportmodestate /lf/sportmodestate /selftest; do
  n=$(timeout 6 ros2 topic info "$t" 2>/dev/null | grep -E 'Publisher count' | head -1)
  echo "$t -> ${n:-<no info>}"
done
echo
echo "===== 话题总数 ====="
timeout 10 ros2 topic list 2>/dev/null | wc -l
"""


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    _stdin, stdout, stderr = client.exec_command(CMD, timeout=120)
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("---- stderr ----")
        print(err)
    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
