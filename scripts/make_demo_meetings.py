"""Write SYNTHETIC meeting files for a demo (no real people).

Usage: python scripts/make_demo_meetings.py
Creates demo/synthetic_attendance.csv and demo/synthetic_actions.csv for four invented users
(demo_ana, demo_ben, demo_chen, demo_dina), then prints the commands to grant consent and import.
The numbers come from a fixed seed, so the demo is repeatable.
"""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

USERS = ["demo_ana", "demo_ben", "demo_chen", "demo_dina"]
ATTEND = {"demo_ana": 0.95, "demo_ben": 0.7, "demo_chen": 0.85, "demo_dina": 0.4}
DONE = {"demo_ana": 0.9, "demo_ben": 0.6, "demo_chen": 0.8, "demo_dina": 0.3}


def main(out_dir="demo", seed=7) -> None:
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(exist_ok=True)
    start = date(2026, 10, 5)
    with open(out / "synthetic_attendance.csv", "w", newline="", encoding="utf-8") as fa, \
            open(out / "synthetic_actions.csv", "w", newline="", encoding="utf-8") as fb:
        att = csv.writer(fa)
        act = csv.writer(fb)
        att.writerow(["meeting_id", "date", "planned_minutes", "username", "minutes_attended"])
        act.writerow(["meeting_id", "action_id", "username", "assigned_date", "due_date",
                      "done_date", "github_task"])
        for week in range(5):
            day = start + timedelta(days=7 * week)
            meeting = f"demo-{week + 1:02d}"
            for user in USERS:
                minutes = round(60 * min(1.0, max(0.0, rng.gauss(ATTEND[user], 0.1))))
                att.writerow([meeting, day.isoformat(), 60, user, minutes])
                due = day + timedelta(days=5)
                done = rng.random() < DONE[user]
                done_day = (due + timedelta(days=rng.choice([-2, -1, 0, 0, 2]))) if done else None
                act.writerow([meeting, f"{meeting}-{user}", user, day.isoformat(), due.isoformat(),
                              done_day.isoformat() if done_day else "", ""])
    print("SYNTHETIC data written to", out)
    for user in USERS:
        for scope in ("meeting_attendance", "action_items"):
            print(f"python scripts/consent.py grant {user} meeting_import {scope} --since 2026-10-01")
    print("python scripts/meeting_import.py --attendance demo/synthetic_attendance.csv "
          "--actions demo/synthetic_actions.csv")


if __name__ == "__main__":
    main()