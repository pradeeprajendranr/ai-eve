import json
import sqlite3

con = sqlite3.connect("ai_eve.db")
con.row_factory = sqlite3.Row

tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
print("Tables:", tables)

if "evidence" not in tables:
    print("No 'evidence' table found. Run: alembic upgrade head")
    raise SystemExit

cols = [r[1] for r in con.execute("PRAGMA table_info(evidence)")]
print("Evidence columns:", cols)
print("Total evidence rows:", con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0])

# Find one code-related row (works whether stored as 'code' or 'EvidenceType.CODE')
type_col = "evidence_type" if "evidence_type" in cols else None
row = None
if type_col:
    row = con.execute(
        f"SELECT * FROM evidence WHERE LOWER({type_col}) LIKE '%code%' LIMIT 1"
    ).fetchone()
if row is None:
    row = con.execute("SELECT * FROM evidence LIMIT 1").fetchone()

if row is None:
    print("No evidence rows yet. Run: python scripts\\github_sync.py pallets/click")
else:
    record = dict(row)
    if isinstance(record.get("payload"), str):      # payload is stored as JSON text
        try:
            record["payload"] = json.loads(record["payload"])
        except ValueError:
            pass
    print(json.dumps(record, indent=2, default=str))