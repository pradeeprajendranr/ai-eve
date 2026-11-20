"""Draw the evaluation sample and write blind rating sheets.

Design rules (pre-registered in docs/evaluation_protocol.md):
  * Eligibility is decided ONLY from collected PR facts: merged, not bot-authored, not written
    by a rater. It never reads AI-EVE scores (this module does not touch the scores table), so
    the sample cannot be steered by how well AI-EVE does.
  * PRs that AI-EVE cannot score stay in the sample; that measures coverage.
  * The draw is round-robin across repositories, deterministic for a given seed, and independent
    of the order of rows in the database.
  * Item ids are opaque hashes (no PR numbers). Each rater gets a different random order.
    About 10% of items are repeated under new ids, placed far from the original, so rater
    self-consistency can be measured.
  * Nothing here stores or prints a username. Authors are compared as salted pseudonyms.
"""

import csv
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import MetaData, Table, select

TOOL = "evaluation-sampling-v1"
TASK_RE = re.compile(r"^github:(?P<repo>[^#\s]+)#(?P<number>\d+)$")
DEMO_REPO_PREFIX = "demo-org/"      # synthetic demo data (scripts/make_demo_data.py) is never sampled
MIN_GAP = 15                      # a repeat sits at least this many places from its original
SHEET_COLUMNS = ["item_id", "pr_url", "score", "cannot_rate_reason", "minutes", "notes"]
KEY_COLUMNS = ["item_id", "repeat_of", "task_id", "repo", "number", "pr_url"]
ELIGIBILITY_RULES = [
    "pull request is merged",
    "pull request is not bot-authored",
    "pull request is not written by a rater (compared as salted pseudonyms)",
    "eligibility never depends on AI-EVE scores or confidence",
]


def _payload(value):
    return json.loads(value) if isinstance(value, str) else (value or {})


def pr_url(repo: str, number) -> str:
    return f"https://github.com/{repo}/pull/{number}"


def scan_pull_requests(conn) -> dict:
    """Facts about every PR task, from evidence rows only (the scores table is never read)."""
    evidence = Table("evidence", MetaData(), autoload_with=conn)
    tasks = {}
    for task_id, person_id, raw in conn.execute(
            select(evidence.c.task_id, evidence.c.person_id, evidence.c.payload)):
        match = TASK_RE.match(task_id or "")
        if not match:
            continue
        p = _payload(raw)
        kind = p.get("kind")
        if kind not in ("pull_request", "merge_status"):
            continue
        info = tasks.setdefault(task_id, {
            "task_id": task_id, "repo": match["repo"], "number": int(match["number"]),
            "is_pr": False, "merged": False, "bot": False, "author": None})
        if kind == "pull_request":
            info["is_pr"] = True
            info["bot"] = bool(p.get("author_is_bot"))
            info["author"] = person_id
        elif p.get("merged"):
            info["merged"] = True
    return tasks


def eligible_prs(conn, exclude_person_ids=frozenset()):
    """Return (eligible, report). Eligible items carry no author information."""
    exclude = set(exclude_person_ids)
    counts = Counter()
    eligible = []
    per_repo = defaultdict(Counter)
    for info in scan_pull_requests(conn).values():
        if not info["is_pr"]:
            continue
        if info["repo"].startswith(DEMO_REPO_PREFIX):
            counts["demo_data_ignored"] += 1
            continue
        counts["pull_requests"] += 1
        per_repo[info["repo"]]["pull_requests"] += 1
        if not info["merged"]:
            counts["not_merged"] += 1
        elif info["bot"]:
            counts["bot_authored"] += 1
        elif info["author"] in exclude:
            counts["rater_authored"] += 1
        else:
            counts["eligible"] += 1
            per_repo[info["repo"]]["eligible"] += 1
            eligible.append({"task_id": info["task_id"], "repo": info["repo"],
                             "number": info["number"],
                             "url": pr_url(info["repo"], info["number"])})
    eligible.sort(key=lambda i: (i["repo"], i["number"]))
    report = {"totals": dict(counts),
              "per_repo": {r: dict(c) for r, c in sorted(per_repo.items())}}
    return eligible, report


def draw(eligible: list, n: int, seed) -> list:
    """Round-robin stratified draw over repositories. Deterministic for (eligible set, n, seed)."""
    if n < 1:
        raise ValueError("n must be at least 1")
    if n > len(eligible):
        raise ValueError(f"Only {len(eligible)} eligible PRs, but n={n} was requested.")
    rng = random.Random(f"aieve-draw:{seed}")
    by_repo = defaultdict(list)
    for item in sorted(eligible, key=lambda i: (i["repo"], i["number"])):
        by_repo[item["repo"]].append(item)
    repos = sorted(by_repo)
    rng.shuffle(repos)
    for repo in repos:
        rng.shuffle(by_repo[repo])
    drawn = []
    while len(drawn) < n:
        for repo in repos:
            if by_repo[repo] and len(drawn) < n:
                drawn.append(by_repo[repo].pop())
    return drawn


def item_id(seed, task_id: str, repeat: bool = False) -> str:
    digest = hashlib.sha256(f"{seed}|{'r' if repeat else 'm'}|{task_id}".encode()).hexdigest()
    return "it_" + digest[:10]


def build_items(drawn: list, seed, repeat_fraction: float = 0.1):
    """Return (main_items, repeat_items). Repeats are copies under new ids."""
    main = [dict(i, item_id=item_id(seed, i["task_id"]), repeat_of=None) for i in drawn]
    k = round(len(main) * repeat_fraction)
    rng = random.Random(f"aieve-repeat:{seed}")
    chosen = rng.sample(main, k) if k else []
    repeats = [dict(m, item_id=item_id(seed, m["task_id"], repeat=True), repeat_of=m["item_id"])
               for m in chosen]
    return main, repeats


def rater_sequence(main: list, repeats: list, seed, rater: str) -> list:
    """This rater's own random order. A repeat sits at least MIN_GAP places away from its
    original (before or after it), so raters are unlikely to recognise it."""
    rng = random.Random(f"aieve-order:{seed}:{rater}")
    seq = list(main)
    rng.shuffle(seq)
    for rep in rng.sample(repeats, len(repeats)):
        position = next(i for i, x in enumerate(seq) if x["item_id"] == rep["repeat_of"])
        before = list(range(0, position - MIN_GAP + 1))
        after = list(range(min(len(seq), position + MIN_GAP), len(seq) + 1))
        candidates = before + after or [len(seq)]
        seq.insert(rng.choice(candidates), rep)
    return seq


def check_raters(raters: list) -> list:
    labels = [r.strip() for r in raters]
    if len(labels) < 2:
        raise ValueError("At least 2 raters are needed (the protocol measures rater agreement).")
    if len(set(labels)) != len(labels):
        raise ValueError("Rater labels must be unique.")
    for label in labels:
        if not re.fullmatch(r"[A-Za-z0-9]{1,12}", label):
            raise ValueError(f"Rater label {label!r}: use 1-12 letters or digits (not a name).")
    return labels


def _write_csv(path: Path, columns: list, rows: list) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:     # BOM: Excel-friendly
        writer = csv.writer(handle)
        writer.writerow(columns)
        writer.writerows(rows)


def write_study(out_dir, drawn: list, raters: list, seed, report: dict,
                repeat_fraction: float = 0.1, force: bool = False, extra: dict = None) -> dict:
    """Write key.csv (researcher only), one sheet per rater and sampling_info.json."""
    labels = check_raters(raters)
    out = Path(out_dir)
    if (out / "key.csv").exists() and not force:
        raise FileExistsError(f"{out} already holds a draw. Use --force only if you are sure; "
                              "re-drawing after raters have started invalidates their ratings.")
    out.mkdir(parents=True, exist_ok=True)
    main, repeats = build_items(drawn, seed, repeat_fraction)
    _write_csv(out / "key.csv", KEY_COLUMNS,
               [[i["item_id"], i["repeat_of"] or "", i["task_id"], i["repo"], i["number"], i["url"]]
                for i in main + repeats])
    for label in labels:
        rows = [[i["item_id"], i["url"], "", "", "", ""]
                for i in rater_sequence(main, repeats, seed, label)]
        _write_csv(out / f"rater_{label}.csv", SHEET_COLUMNS, rows)
    drawn_per_repo = Counter(i["repo"] for i in drawn)
    info = {
        "tool": TOOL, "seed": seed, "n": len(main), "repeated_items": len(repeats),
        "repeat_fraction": repeat_fraction, "min_gap_for_repeats": MIN_GAP,
        "raters": labels, "eligibility_rules": ELIGIBILITY_RULES,
        "eligible_report": report,
        "drawn_per_repo": dict(sorted(drawn_per_repo.items())),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    info.update(extra or {})
    (out / "sampling_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info