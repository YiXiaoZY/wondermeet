"""把机器人上的 MQTT 令牌对齐到本机 .env 的 WONDERMEET_BRIDGE_TOKEN，并重启 G1 发布器。

用法：python scripts/fix_g1_token.py [host] [user] [--apply]
默认只做检查（打印机器人令牌哈希与本机期望值），--apply 才写入并重启发布器。
"""
import hashlib
import io
import re
import sys
import time
from pathlib import Path

import paramiko

from _g1_ssh import g1_target

HOST, USER, PASSWORD = g1_target()
ROOT = Path(__file__).resolve().parents[1]
TOKEN_PATH = "/home/unitree/.config/wondermeet/bridge_token"


def read_env_token():
    text = (ROOT / ".env").read_text(encoding="utf-8")
    m = re.search(r"^WONDERMEET_BRIDGE_TOKEN\s*=\s*(.+)$", text, re.MULTILINE)
    if not m:
        raise SystemExit("WONDERMEET_BRIDGE_TOKEN not found in .env")
    return m.group(1).strip()


def sha12(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()[:12]


def connect():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASSWORD, timeout=10,
                   look_for_keys=False, allow_agent=False)
    return client


def run(client, cmd, timeout=60):
    _stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    return out, err


def main():
    apply = "--apply" in sys.argv
    token = read_env_token().encode()
    want = sha12(token)

    client = connect()
    out, _ = run(client, "cat {} 2>/dev/null | tr -d '\\n'".format(TOKEN_PATH))
    current = out.strip().encode()
    have = sha12(current) if current else "(missing)"
    print("本机 WONDERMEET_BRIDGE_TOKEN sha256[:12] =", want)
    print("机器人现有令牌         sha256[:12] =", have)

    if have == want:
        print("令牌已经一致，无需写入。")
    elif not apply:
        print("不一致；加 --apply 写入并重启发布器。")
        client.close()
        return 0
    else:
        sftp = client.open_sftp()
        run(client, "mkdir -p /home/unitree/.config/wondermeet")
        with sftp.file(TOKEN_PATH, "wb") as handle:
            handle.write(token + b"\n")
        sftp.chmod(TOKEN_PATH, 0o600)
        sftp.close()
        out, _ = run(client, "sha256sum {}; wc -c < {}".format(TOKEN_PATH, TOKEN_PATH))
        print("写入后:", out.strip())

    # 重启发布器：先停旧进程，再后台拉起
    print("\n重启发布器 ...")
    run(client, "pkill -f g1_mqtt_node; pkill -f 'g1_mqtt.launch'; sleep 2; "
                "rm -f /home/unitree/wondermeet_mqtt_ws/.publisher.lock")
    time.sleep(1)
    run(
        client,
        "cd /home/unitree/wondermeet_mqtt_ws && "
        "setsid nohup ./start.sh >> run.log 2>&1 < /dev/null & sleep 1; echo started",
    )
    time.sleep(8)
    out, _ = run(
        client,
        "ps -ef | grep -E 'g1_mqtt_node' | grep -v grep | head -3; echo ---; "
        "grep -a -E 'MQTT|Connected|Telemetry' /home/unitree/wondermeet_mqtt_ws/run.log | tail -5",
    )
    print(out.strip())
    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
