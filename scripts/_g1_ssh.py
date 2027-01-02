"""G1 诊断脚本共用的 SSH 连接参数。地址和密码不写进源码。

地址：第 1 个命令行参数，或环境变量 G1_HOST。
用户：第 2 个命令行参数，或环境变量 G1_USER，默认 unitree。
密码：环境变量 G1_PASSWORD；未设置时在终端里输入（不回显）。不接受命令行参数，以免留在历史记录里。
"""
import getpass
import os
import sys


def g1_target():
    """返回 (地址, 用户, 密码)。以 - 开头的参数留给调用它的脚本。"""
    args = [arg for arg in sys.argv[1:] if not arg.startswith("-")]
    if len(args) > 2:
        raise SystemExit("密码不再通过命令行传入，请设置环境变量 G1_PASSWORD，或按提示输入。")
    host = args[0] if args else os.environ.get("G1_HOST", "").strip()
    if not host:
        raise SystemExit("请提供 G1 地址：作为第 1 个参数传入，或设置环境变量 G1_HOST。")
    user = args[1] if len(args) > 1 else os.environ.get("G1_USER", "").strip() or "unitree"
    password = os.environ.get("G1_PASSWORD") or getpass.getpass(f"{user}@{host} 的密码：")
    return host, user, password
