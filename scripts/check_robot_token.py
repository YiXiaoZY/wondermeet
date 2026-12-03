"""在机器人上校验 MQTT 令牌哈希，并与本机 .env 里的两个令牌对比。

用法：python scripts/check_robot_token.py [host] [user] [password]
"""
import hashlib
import re
import sys
from pathlib import Path

import paramiko

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.129"
USER = sys.argv[2] if len(sys.argv) > 2 else "unitree"
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else "123"

ROOT = Path(__file__).resolve().parents[1]


def env_tokens():
    out = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(WONDERMEET_\w*TOKEN)\s*=\s*(.+)$", line.strip())
        if m:
            out[m.group(1)] = hashlib.sha256(m.group(2).strip().encode()).hexdigest()[:12]
    return out


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    _stdin, stdout, _stderr = client.exec_command(
        "sha256sum ~/.config/wondermeet/bridge_token; wc -c < ~/.config/wondermeet/bridge_token",
        timeout=20,
    )
    out = stdout.read().decode("utf-8", "replace").strip()
    client.close()
    print("robot:", out)
    robot_hash = out.split()[0][:12] if out else ""
    print("robot token sha256[:12] =", robot_hash)
    for name, value in env_tokens().items():
        mark = "MATCH" if value == robot_hash else ""
        print("  {} = {} {}".format(name, value, mark))
    return 0


if __name__ == "__main__":
    sys.exit(main())
