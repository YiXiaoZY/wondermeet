import sqlite3, json, sys

db = r"backend/data/wondermeet.db"
c = sqlite3.connect(db)
c.row_factory = sqlite3.Row

print("=== robots schema ===")
for r in c.execute("PRAGMA table_info(robots)"):
    print(r["cid"], r["name"], r["type"], "notnull" if r["notnull"] else "")

print("\n=== robots rows ===")
for r in c.execute("SELECT * FROM robots ORDER BY id"):
    print(json.dumps(dict(r), ensure_ascii=False, default=str))

print("\n=== indexes / unique constraints ===")
for r in c.execute("SELECT name, sql FROM sqlite_master WHERE type='index'"):
    print(r["name"], "|", r["sql"])

print("\n=== table ddl ===")
for r in c.execute("SELECT sql FROM sqlite_master WHERE type='table'"):
    print(r["sql"], "\n")

for t in ("snapshots", "telemetry"):
    try:
        n = c.execute("SELECT COUNT(*) FROM {}".format(t)).fetchone()[0]
        print(t, "rows =", n)
    except Exception as exc:
        print(t, "ERR", exc)
