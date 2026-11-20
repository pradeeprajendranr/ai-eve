"""Load a small SYNTHETIC history into an empty AI-EVE database, so the API and dashboard have
something to show. No GitHub token and no network are needed, and no real person is involved.

Usage (PowerShell, project folder, venv active):
  python scripts/make_demo_data.py              # load it and score it
  python scripts/make_demo_data.py --remove     # take it out again
In Docker:  docker compose exec api python scripts/make_demo_data.py

What you get: one invented repository (demo-org/demo-app), six invented developers
(demo_dev_1 ... demo_dev_6) and one bot, about 60 pull requests with reviews, CI checks, linked
issues and due dates, built in the same shape the real GitHub connector produces. Developers
differ on purpose (careful, fast with little review, many tiny changes, mostly a reviewer, a
newcomer), so the scores and the person-level report show variety. The numbers come from a fixed
seed, so the demo is repeatable.

Safety: it refuses to run in a database that holds any other evidence (so demo data can never
mix into real data), and the evaluation sampler ignores the demo repository. Everything it adds
can be removed with --remove.
"""

import argparse
import hashlib
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import MetaData, Table, delete, func, inspect, select

from privacy.pseudonyms import person_id_for_username
from schema.evidence import Evidence, EvidenceType

DEMO_REPO = "demo-org/demo-app"
DEMO_TASK_PREFIX = f"github:{DEMO_REPO}#"
BOT = "demo-bot[bot]"
START = datetime(2026, 9, 1, 9, 0, tzinfo=timezone.utc)

# username, pull requests, P(merged), P(reviewed), P(CI passes), P(links an issue), changed lines
DEVELOPERS = [
    ("demo_dev_1", 14, 0.92, 0.90, 0.90, 0.80, (30, 220)),     # steady
    ("demo_dev_2", 10, 0.90, 0.95, 0.95, 0.90, (60, 400)),     # careful
    ("demo_dev_3", 12, 0.85, 0.25, 0.70, 0.30, (10, 150)),     # fast, little review
    ("demo_dev_4", 16, 0.90, 0.30, 0.60, 0.10, (1, 8)),        # many tiny changes
    ("demo_dev_5", 4, 0.90, 0.80, 0.85, 0.70, (40, 150)),      # mostly reviews others
    ("demo_dev_6", 4, 0.60, 0.60, 0.60, 0.40, (5, 60)),        # newcomer
]
REVIEWER_WEIGHTS = {"demo_dev_1": 2, "demo_dev_2": 4, "demo_dev_3": 1, "demo_dev_4": 1,
                    "demo_dev_5": 8, "demo_dev_6": 1}
VERBS = ["Add", "Fix", "Refactor", "Document", "Speed up", "Clean up", "Test", "Rename"]
THINGS = ["login flow", "export button", "settings page", "search index", "report job",
          "cache layer", "error messages", "date parsing", "upload step", "audit log", "API client"]
CHECKS = ["lint", "tests", "build"]


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment else None


def _pick_reviewer(rng, author):
    names = [n for n in REVIEWER_WEIGHTS if n != author]
    return rng.choices(names, weights=[REVIEWER_WEIGHTS[n] for n in names])[0]


def _evidence(evidence_id, username, task_id, kind, timestamp, payload, explanation):
    return Evidence(id=evidence_id, person_id=person_id_for_username(username), task_id=task_id,
                    evidence_type=kind, source="github", timestamp=timestamp, payload=payload,
                    explanation=explanation)


def build_demo(seed: int = 2026):
    """Return (tasks, evidence). Deterministic for a seed; nothing is written anywhere."""
    rng = random.Random(f"aieve-demo:{seed}")
    plan = [dev for dev in DEVELOPERS for _ in range(dev[1])]
    plan += [(BOT,) + DEVELOPERS[0][1:]] * 3
    rng.shuffle(plan)
    tasks, evidence = [], []
    for number, (author, _, p_merge, p_review, p_ci, p_link, lines) in enumerate(plan, start=1):
        task_id = f"{DEMO_TASK_PREFIX}{number}"
        title = f"[DEMO] {rng.choice(VERBS)} {rng.choice(THINGS)}"
        tasks.append({"task_id": task_id, "title": title})
        created = START + timedelta(hours=14 * number + rng.randint(0, 6))
        is_bot = author == BOT
        roll = rng.random()
        merged = roll < p_merge
        state = "closed" if merged or roll < p_merge + (1 - p_merge) * 0.4 else "open"
        merged_at = created + timedelta(hours=rng.randint(4, 120)) if merged else None
        head_sha = hashlib.sha1(f"{seed}:{number}".encode()).hexdigest()
        due = created + timedelta(days=rng.randint(5, 10)) if rng.random() < 0.6 else None
        key = f"{DEMO_REPO}#{number}"

        evidence.append(_evidence(
            f"github:issue:{key}", author, task_id, EvidenceType.COLLABORATION, created,
            {"kind": "issue", "number": number, "state": state, "created_at": _iso(created),
             "closed_at": _iso(merged_at), "due_on": _iso(due),
             "due_source": "milestone" if due else None, "author_is_bot": is_bot},
            "Synthetic demo issue metadata."))
        evidence.append(_evidence(
            f"github:pull:{key}", author, task_id, EvidenceType.CODE, created,
            {"kind": "pull_request", "number": number, "state": state, "draft": False,
             "head_sha": head_sha, "created_at": _iso(created),
             "changed_lines": rng.randint(*lines), "linked_issue": rng.random() < p_link,
             "author_is_bot": is_bot},
            "Synthetic demo pull request metadata."))
        evidence.append(_evidence(
            f"github:merge:{key}", author, task_id, EvidenceType.CODE, merged_at or created,
            {"kind": "merge_status", "number": number, "merged": merged, "merged_at": _iso(merged_at)},
            "Synthetic demo merge status."))

        reviewed = (state != "open" and rng.random() < p_review) or (state == "open" and rng.random() < 0.3)
        if reviewed:
            reviewer = _pick_reviewer(rng, author)
            states = ["APPROVED"]
            if rng.random() < 0.25:
                states = ["CHANGES_REQUESTED", "APPROVED"]
            elif rng.random() < 0.15:
                states = ["COMMENTED", "APPROVED"]
            for k, review_state in enumerate(states):
                evidence.append(_evidence(
                    f"github:review:{key}:{7_000_000 + number * 10 + k}", reviewer, task_id,
                    EvidenceType.COLLABORATION, created + timedelta(hours=2 + 3 * k),
                    {"kind": "review", "number": number, "review_id": 7_000_000 + number * 10 + k,
                     "state": review_state, "body_words": rng.randint(3, 60),
                     "reviewer_is_bot": False},
                    "Synthetic demo review metadata."))

        if rng.random() > 0.15:
            for k in range(rng.randint(1, 3)):
                passed = rng.random() < p_ci
                running = state == "open" and rng.random() < 0.5
                evidence.append(_evidence(
                    f"github:check:{key}:{8_000_000 + number * 10 + k}", author, task_id,
                    EvidenceType.CODE, created + timedelta(hours=1, minutes=k),
                    {"kind": "check_run", "number": number, "check_id": 8_000_000 + number * 10 + k,
                     "name": CHECKS[k], "status": "in_progress" if running else "completed",
                     "conclusion": None if running else ("success" if passed else "failure"),
                     "head_sha": head_sha},
                    "Synthetic demo CI check."))
    return tasks, evidence


def demo_person_ids() -> set:
    return {person_id_for_username(name) for name, *_ in DEVELOPERS} | {person_id_for_username(BOT)}


# ------------------------------------------------------------------------ the database side

def _reflect(conn, name):
    return Table(name, MetaData(), autoload_with=conn) if inspect(conn).has_table(name) else None


def foreign_evidence_count(session) -> int:
    """Evidence rows that are NOT part of the demo. Any such row blocks loading the demo."""
    evidence = _reflect(session.connection(), "evidence")
    if evidence is None:
        raise RuntimeError("The database has no evidence table yet. Run: alembic upgrade head")
    return session.execute(select(func.count()).select_from(evidence).where(
        ~evidence.c.task_id.like(DEMO_TASK_PREFIX + "%"))).scalar_one()


def remove_demo(session) -> dict:
    """Delete everything the demo added. Returns the number of rows removed per table."""
    conn = session.connection()
    removed = {}
    for name in ("evidence", "scores", "tasks"):
        table = _reflect(conn, name)
        if table is not None:
            removed[name] = session.execute(
                delete(table).where(table.c.task_id.like(DEMO_TASK_PREFIX + "%"))).rowcount
    people = _reflect(conn, "people")
    if people is not None:
        removed["people"] = session.execute(
            delete(people).where(people.c.person_id.in_(sorted(demo_person_ids())))).rowcount
    return removed


def main(argv=None, session_factory=None, save=None, guard=None, score=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--remove", action="store_true", help="delete the demo data again")
    parser.add_argument("--no-score", action="store_true", help="load the evidence but do not score it")
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args(argv)

    if session_factory is None:
        from db.database import SessionLocal as session_factory
    if save is None:
        from scripts.github_sync import save_collection as save
    if guard is None:
        from privacy.scheme import SchemeMismatch, check_scheme

        def guard(session):
            try:
                check_scheme(session)
            except SchemeMismatch as err:
                raise SystemExit(f"STOP: {err}")
    if score is None:
        def score():
            from scripts import score_all
            score_all.main()

    with session_factory() as session:
        guard(session)
        if args.remove:
            removed = remove_demo(session)
            session.commit()
            total = sum(removed.values())
            print("Demo data removed: " + ", ".join(f"{n} {t}" for t, n in removed.items())
                  if total else "No demo data found.")
            return 0
        try:
            foreign = foreign_evidence_count(session)
        except RuntimeError as err:
            print(f"STOP: {err}")
            return 1
        if foreign:
            print(f"STOP: this database already holds {foreign} evidence rows that are not demo data. "
                  "Demo data is only loaded into an empty database, so it can never mix with real data.\n"
                  "Use a new database (set DATABASE_URL), or in Docker use a fresh volume.")
            return 1
        tasks, evidence = build_demo(args.seed)
        save(tasks, evidence, session)
    print(f"Demo data loaded: {len(tasks)} tasks, {len(evidence)} evidence rows (synthetic).")
    if not args.no_score:
        score()
    print(f"\nTo see the employee view, use this pseudonymous identity for the 'employee' API key: "
          f"{person_id_for_username('demo_dev_1')}\nRemove everything with: python scripts/make_demo_data.py --remove")
    return 0


if __name__ == "__main__":
    sys.exit(main())