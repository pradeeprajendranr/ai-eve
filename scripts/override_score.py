"""Record a manager override: python scripts\\override_score.py TASK_ID 0.8 --reason "..." --actor mgr_1"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.database import SessionLocal
from scoring.store import override_score


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task_id")
    p.add_argument("score", type=float)
    p.add_argument("--reason", required=True)
    p.add_argument("--actor", required=True)
    a = p.parse_args()
    with SessionLocal() as session:
        override_score(session, a.task_id, a.score, a.reason, a.actor)
    print(f"Override saved for {a.task_id}: {a.score:.2f} (logged in audit_log).")


if __name__ == "__main__":
    main()