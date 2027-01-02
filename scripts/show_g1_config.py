"""读取机器人上已安装的发布器配置（令牌值打码）。

用法：python scripts/show_g1_config.py [host] [user]
"""
import sys

import paramiko

from _g1_ssh import g1_target

HOST, USER, PASSWORD = g1_target()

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
