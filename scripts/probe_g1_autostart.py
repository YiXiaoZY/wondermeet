"""看清楚：哪些进程是开机自启的、哪些是手动起的，我们的发布器是否自启。

用法：python scripts/probe_g1_autostart.py [host] [user] [password]
"""
import sys

import paramiko

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.129"
USER = sys.argv[2] if len(sys.argv) > 2 else "unitree"
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else "123"

CMD = r"""
set +e
echo "===== 已启用的 systemd 单元（全系统） ====="
systemctl list-unit-files --state=enabled --no-pager 2>/dev/null | grep -Ei 'unitree|dex|g1|robot|sport|lowlevel|dds|ros' | head -20

echo
echo "===== 正在运行的相关服务 ====="
systemctl list-units --type=service --state=running --no-pager 2>/dev/null | grep -Ei 'unitree|dex|g1|robot|sport|dds|ros' | head -20

echo
echo "===== 图形会话自启项（~/.config/autostart 与 /etc/xdg/autostart） ====="
ls -1 ~/.config/autostart 2>/dev/null
grep -rl -Ei 'dexfull|unitree|g1' /etc/xdg/autostart ~/.config/autostart 2>/dev/null | head -10

echo
echo "===== dexfull 应用的父进程链 ====="
pid=$(pgrep -f 'dexfull-bin' | head -1)
echo "dexfull pid=$pid"
while [ -n "$pid" ] && [ "$pid" != "1" ]; do
  ps -o pid=,ppid=,cmd= -p "$pid" 2>/dev/null | cut -c1-150
  pid=$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')
done

echo
echo "===== 我们的发布器父进程链 ====="
pid=$(pgrep -f 'g1_mqtt.launch' | head -1)
echo "launch pid=$pid"
ps -o pid=,ppid=,cmd= -p "$pid" 2>/dev/null | cut -c1-150
ppid=$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')
ps -o pid=,ppid=,cmd= -p "$ppid" 2>/dev/null | cut -c1-150

echo
echo "===== 用户级 systemd 单元 ====="
systemctl --user list-unit-files --state=enabled --no-pager 2>/dev/null | head -20
loginctl show-user unitree -p Linger 2>/dev/null

echo
echo "===== 有没有现成的 wondermeet 服务 ====="
ls -l /etc/systemd/system/*wondermeet* 2>/dev/null
ls -l ~/.config/systemd/user/* 2>/dev/null

echo
echo "===== crontab ====="
crontab -l 2>/dev/null | head -10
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
