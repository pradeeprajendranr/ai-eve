"""Run the verifiers over every collected task and print the results."""

import json
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select

from db.database import SessionLocal
from db.models import EvidenceRecord
from verifiers.aggregate import aggregate_pr, task_timing
from verifiers.code import verify_code
from verifiers.timeliness import verify_timeliness


def fmt(result) -> str:
    v, c, _ = result
    return "gap" if v is None else f"v={v:.2f} c={c:.2f}"


def main() -> None:
    by_task = defaultdict(list)
    with SessionLocal() as session:
        for row in session.scalars(select(EvidenceRecord)):
            payload = row.payload
            if isinstance(payload, str):          # JSON may come back as text
                payload = json.loads(payload)
            by_task[row.task_id].append(payload)

    print(f"{'task':45} {'timeliness':18} {'code':18}")
    for task_id, payloads in sorted(by_task.items()):
        due, done = task_timing(payloads)
        t = verify_timeliness(due, done)
        c = verify_code(aggregate_pr(payloads))
        print(f"{task_id[:45]:45} {fmt(t):18} {fmt(c):18}")
    print(f"\n{len(by_task)} tasks verified.")


if __name__ == "__main__":
    main()