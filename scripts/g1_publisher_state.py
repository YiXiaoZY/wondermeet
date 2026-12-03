"""查看 G1 发布器的运行状态：进程、MQTT 连接日志、最近一条日志时间。

用法：python scripts/g1_publisher_state.py [host] [user] [password]
"""
import sys

import paramiko

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.129"
USER = sys.argv[2] if len(sys.argv) > 2 else "unitree"
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else "123"

CMD = r"""
echo "===== 进程 ====="
ps -ef | grep -E 'g1_mqtt_node|g1_mqtt.launch' | grep -v grep | head -5
echo
echo "===== run.log 里的 MQTT 行 ====="
grep -a -E 'MQTT|paused|Connected|signature|Topic|config' ~/wondermeet_mqtt_ws/run.log 2>/dev/null | tail -n 25
echo
echo "===== 最后 3 行（含时间戳） ====="
tail -n 3 ~/wondermeet_mqtt_ws/run.log 2>/dev/null | cut -c1-160
echo
echo "===== 与本机 broker 的 TCP 连接 ====="
ss -tnp 2>/dev/null | grep '192.168.1.128:1883' | head -5
"""


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    _stdin, stdout, stderr = client.exec_command(CMD, timeout=40)
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("---- stderr ----")
        print(err)
    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
