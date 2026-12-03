"""打印每台机器人已入库的 MQTT 帧数与最后一帧时间（快速自检用）。"""
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "backend" / "data" / "wondermeet.db"

conn = sqlite3.connect(str(DB))
rows = list(conn.execute(
    "SELECT r.number, r.ip, r.reported_ip, COUNT(t.id), MAX(t.received_at)"
    " FROM robots r LEFT JOIN telemetry t ON t.robot_id = r.id"
    " GROUP BY r.id ORDER BY r.number"
))
print("{:<8} {:<18} {:<18} {:>7}  {}".format("编号", "登记地址", "上报地址", "帧数", "最后一帧"))
for number, ip, reported_ip, count, last in rows:
    print("{:<8} {:<18} {:<18} {:>7}  {}".format(
        number, ip, reported_ip or "-", count, last or "-"))
conn.close()
