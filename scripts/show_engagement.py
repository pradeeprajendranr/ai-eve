"""Print each person's engagement block (experimental) from the database.

Usage: python scripts/show_engagement.py
Shows only people with consented conversation or meeting data.
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def fmt(value):
    return "n/a" if value is None else value


def main(session_factory=None, report=None) -> int:
    if session_factory is None:
        from db.database import SessionLocal as session_factory
    if report is None:
        from scoring.people_report import build_report as report
    with session_factory() as session:
        people = [p for p in report(session) if p.get("engagement") and (p["engagement"]["threads_helped"] or p["engagement"]["meetings_counted"]
            or p["engagement"]["action_items"])]
    if not people:
        print("No engagement data. Collect it with conversation_sync.py or meeting_import.py "
              "after granting consent.")
        return 0
    for p in people:
        e = p["engagement"]
        print(f"{p['person_id'][:14]}  discussion {fmt(e['discussion_index'])} "
              f"({e['threads_helped']} threads)  attendance {fmt(e['attendance_rate'])} "
              f"({e['meetings_counted']} meetings)  actions {fmt(e['action_item_rate'])} "
              f"({e['action_items_done']}/{e['action_items']} done, "
              f"{e['action_items_verified']} verified)")
    print("\n" + people[0]["engagement"]["note"])
    return 0


if __name__ == "__main__":
    sys.exit(main())