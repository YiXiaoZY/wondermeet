"""读取机器人上已安装的发布器配置（令牌值打码）。

用法：python scripts/show_g1_config.py [host] [user] [password]
"""
import sys

import paramiko

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.129"
USER = sys.argv[2] if len(sys.argv) > 2 else "unitree"
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else "123"

CMD = (
    "for f in ~/wondermeet_mqtt_ws/install/wondermeet_g1_mqtt/share/"
    "wondermeet_g1_mqtt/config/g1.yaml "
    "~/wondermeet_mqtt_ws/src/wondermeet_g1_mqtt/config/g1.yaml; do "
    'if [ -f "$f" ]; then echo "### $f"; sed -E "s/(token[^:]*:).*/\\1 ***/" "$f"; fi; done'
)


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    _stdin, stdout, stderr = client.exec_command(CMD, timeout=30)
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("---- stderr ----")
        print(err)
    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
