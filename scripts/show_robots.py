"""打印本机后端的健康状态与机器人列表（UTF-8 直出，避免 PowerShell 5.1 的编码坑）。"""

import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8000/api/v1"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    watch = len(sys.argv) > 1 and sys.argv[1] == "--watch"
    first = get("/health")
    print("health:", json.dumps(first, ensure_ascii=False))
    if watch:
        time.sleep(10)
        second = get("/health")
        a1, a2 = first["mqtt"]["accepted"], second["mqtt"]["accepted"]
        print("accepted delta in 10s:", a2 - a1, "rejected:", second["mqtt"]["rejected"])
    robots = get("/robots")
    items = robots.get("items", robots) if isinstance(robots, dict) else robots
    print("\nrobots: {} 台".format(len(items)))
    for r in items:
        print(
            "  {number:<7} {name:<12} ip={ip:<15} reported={rep:<15} port={port} "
            "online={online} last_seen={seen} adapter={adapter}".format(
                number=r.get("number"),
                name=r.get("name"),
                ip=r.get("ip"),
                rep=r.get("reported_ip") or "-",
                port=r.get("port"),
                online=r.get("online"),
                seen=r.get("last_seen"),
                adapter=r.get("adapter"),
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
