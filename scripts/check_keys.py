"""Show how the API will read AIEVE_API_KEYS (keys are masked) and check each employee's
pseudonymous ID against the database.

Usage:  python scripts/check_keys.py
"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env")

from sqlalchemy import text

from api.security import HASH_PREFIX
from db.database import SessionLocal
from privacy.pseudonyms import is_salted


def main() -> int:
    raw = os.getenv("AIEVE_API_KEYS", "")
    if not raw:
        print("AIEVE_API_KEYS not found in .env")
        return 1
    print("pseudonym salt:", "set" if is_salted() else "NOT set (person IDs are unsalted)")
    problems = 0
    with SessionLocal() as session:
        for i, item in enumerate(raw.split(","), 1):
            parts = item.strip().split(":")
            if len(parts) != 3:
                print(f"entry {i}: BAD FORMAT (needs key:role:identity, got {len(parts)} parts)")
                problems += 1
                continue
            key, role, identity = parts
            if key.startswith(HASH_PREFIX):
                line = f"entry {i}: key is HASHED, role '{role}', identity '{identity[:12]}...'"
                if len(key) != len(HASH_PREFIX) + 64:
                    line += "  <-- hash has the wrong length"
                    problems += 1
            else:
                line = (f"entry {i}: key starts '{key[:4]}', length {len(key)}, role '{role}', "
                        f"identity '{identity[:12]}...'  (plain)")
                if len(key) < 20:
                    line += "  <-- key is too short (a placeholder?)"
                    problems += 1
            if role == "employee":
                rows = session.execute(text("SELECT COUNT(*) FROM evidence WHERE person_id = :p"),
                                       {"p": identity}).scalar()
                if rows:
                    line += f"  -> found, {rows} evidence rows"
                else:
                    line += "  <-- NOT FOUND in the database (old ID, typo, or data not collected yet)"
                    problems += 1
            print(line)
    print("All good." if not problems else f"{problems} problem(s) found.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())