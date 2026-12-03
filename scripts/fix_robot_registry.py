"""整理三台机器人的登记地址（一次性维护脚本）。

目标状态：
  HT-001  192.168.1.117:8091  ->  192.168.1.119:8091
  G1-001  192.168.1.119:8091  ->  192.168.1.128:8091
  HT-002  （新增）            ->  192.168.1.117:8091

注意唯一索引 real_endpoint(ip,port)：.119 原先被 G1-001 占着，所以必须先挪 G1，
再挪 HT-001，最后插入 HT-002，顺序错了会撞唯一约束。

用法：
    python scripts/fix_robot_registry.py            # 只打印将要做的改动
    python scripts/fix_robot_registry.py --apply    # 备份数据库后真正写入
"""
import argparse
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "backend" / "data" / "wondermeet.db"

TARGETS = {
    "HT-001": {"ip": "192.168.1.119", "port": 8091},
    "G1-001": {"ip": "192.168.1.129", "port": 8091},
}
NEW_ROBOT = {
    "number": "HT-002",
    "name": "高擎 Mini Hi_Plus",
    "brand": "hightorque",
    "model": "Mini Hi_Plus",
    "ip": "192.168.1.117",
    "port": 8091,
    "zone": "主展厅",
    "source": "real",
}


def show(conn, title):
    print("--- {} ---".format(title))
    for row in conn.execute(
        "SELECT number, brand, model, ip, port, source, reported_ip, last_error"
        " FROM robots ORDER BY created_at"
    ):
        print("  {} | {} {} | {}:{} | source={} | reported_ip={} | last_error={}".format(*row))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写入（默认只预览）")
    args = ap.parse_args()

    if not DB.exists():
        print("数据库不存在: {}".format(DB))
        return 1

    conn = sqlite3.connect(str(DB), timeout=15)
    conn.execute("PRAGMA foreign_keys = ON")
    show(conn, "改动前")

    # 先算一遍计划，避免在错误的前置状态下乱改
    current = {r[0]: {"ip": r[1], "port": r[2]} for r in
               conn.execute("SELECT number, ip, port FROM robots WHERE source='real'")}
    plan = []
    for number, want in TARGETS.items():
        got = current.get(number)
        if got is None:
            print("! 找不到机器人 {}，跳过".format(number))
            continue
        if got == want:
            print("= {} 已经是 {}:{}".format(number, want["ip"], want["port"]))
            continue
        plan.append((number, want))
    need_insert = "HT-002" not in current

    print("\n计划：")
    for number, want in plan:
        print("  {}: {}:{}  ->  {}:{}".format(number, current[number]["ip"], current[number]["port"],
                                              want["ip"], want["port"]))
    if need_insert:
        print("  新增 HT-002: {}:{} ({})".format(NEW_ROBOT["ip"], NEW_ROBOT["port"], NEW_ROBOT["model"]))

    if not args.apply:
        print("\n（预览模式，未写入；加 --apply 执行）")
        conn.close()
        return 0

    backup = DB.with_suffix(".db.bak-{}".format(datetime.now().strftime("%Y%m%d-%H%M%S")))
    conn.close()
    shutil.copy2(str(DB), str(backup))
    print("\n已备份数据库 -> {}".format(backup.name))

    conn = sqlite3.connect(str(DB), timeout=15)
    try:
        with conn:  # 单个事务：要么全成，要么全不生效
            # 顺序很关键：先给 G1 让出 .119
            for number, want in sorted(plan, key=lambda item: item[0] != "G1-001"):
                conn.execute(
                    "UPDATE robots SET ip=?, port=? WHERE number=? AND source='real'",
                    (want["ip"], want["port"], number),
                )
                print("  已更新 {}".format(number))
            if need_insert:
                conn.execute(
                    "INSERT INTO robots (id, number, name, brand, model, ip, port, zone,"
                    " source, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:16], NEW_ROBOT["number"], NEW_ROBOT["name"],
                     NEW_ROBOT["brand"], NEW_ROBOT["model"], NEW_ROBOT["ip"],
                     NEW_ROBOT["port"], NEW_ROBOT["zone"], NEW_ROBOT["source"],
                     datetime.now(timezone.utc).isoformat()),
                )
                print("  已新增 HT-002")
    finally:
        conn.close()

    conn = sqlite3.connect(str(DB), timeout=15)
    show(conn, "改动后")
    conn.close()
    print("\n完成。记得重启后端让新代码（型号族）生效。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
