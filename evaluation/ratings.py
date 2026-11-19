"""Read and check returned rating sheets.

A returned sheet is compared with the template the rater was given (same item ids, same links).
Problems are things that must be fixed before analysis (bad score, unknown or duplicate id,
deleted row, changed link, score and "cannot rate" both filled). Warnings are worth a look
(over the 10-minute cap, unusual reason text). Rows left empty are simply "left", not an error.
"""

import csv
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

ALLOWED_REASONS = ("inaccessible", "unfamiliar domain", "too large to judge in 10 minutes", "other")
MINUTE_CAP = 10
REQUIRED = ("item_id", "score", "cannot_rate_reason")
SHEET_RE = re.compile(r"^rater_([A-Za-z0-9]{1,12})\.csv$")


def read_sheet(path):
    """Return (rows, notes). Tolerates Excel quirks: BOM, Windows-1252 text, ; or tab separators."""
    raw = Path(path).read_bytes()
    notes = []
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
        notes.append("file was not UTF-8; read as Windows-1252")
    first = text.splitlines()[0] if text.strip() else ""
    delimiter = max((",", ";", "\t"), key=first.count)
    if delimiter != ",":
        notes.append(f"file uses {'a tab' if delimiter == chr(9) else repr(delimiter)} as separator")
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    rows = [{(k or "").strip(): (v or "").strip() for k, v in row.items() if k is not None}
            for row in reader]
    return rows, notes, list(reader.fieldnames or [])


def parse_score(text: str):
    value = text.strip().replace(",", ".")
    if not value:
        return None
    try:
        number = float(value)
    except ValueError:
        raise ValueError(f"score {text!r} is not a whole number from 1 to 5")
    if number != int(number) or not 1 <= number <= 5:
        raise ValueError(f"score {text!r} is not a whole number from 1 to 5")
    return int(number)


def check_sheet(expected: list, rows: list, fieldnames: list = None) -> dict:
    """expected: the template rows. rows: the returned rows."""
    problems, warnings = [], []
    if fieldnames is not None:
        missing_cols = [c for c in REQUIRED if c not in fieldnames]
        if missing_cols:
            return {"total": len(expected), "rated": 0, "cannot_rate": 0, "left": 0, "missing": 0,
                    "invalid": 0, "median_minutes": None, "warnings": [],
                    "problems": [f"missing column(s): {', '.join(missing_cols)}"]}
    links = {r["item_id"]: r.get("pr_url", "") for r in expected}
    seen, rated, cannot, left, invalid, minutes = set(), 0, 0, 0, 0, []
    for line, row in enumerate(rows, start=2):
        if not any(row.values()):
            continue
        item = row.get("item_id", "")
        if not item:
            problems.append(f"line {line}: row without item_id")
            invalid += 1
            continue
        if item not in links:
            problems.append(f"line {line}: unknown item_id {item!r}")
            invalid += 1
            continue
        if item in seen:
            problems.append(f"line {line}: duplicate item_id {item!r}")
            invalid += 1
            continue
        seen.add(item)
        bad = False
        if row.get("pr_url") and row["pr_url"] != links[item]:
            problems.append(f"line {line}: pr_url was changed for {item}")
            bad = True
        try:
            score = parse_score(row.get("score", ""))
        except ValueError as err:
            problems.append(f"line {line}: {err}")
            bad, score = True, None
        reason = row.get("cannot_rate_reason", "")
        if score is not None and reason:
            problems.append(f"line {line}: both a score and a 'cannot rate' reason are filled")
            bad = True
        if reason and reason.lower() not in ALLOWED_REASONS:
            warnings.append(f"line {line}: reason {reason!r} is not one of: {', '.join(ALLOWED_REASONS)}")
        spent = row.get("minutes", "")
        if spent:
            try:
                value = float(spent.replace(",", "."))
                if value < 0:
                    raise ValueError
                minutes.append(value)
                if value > MINUTE_CAP:
                    warnings.append(f"line {line}: {value:g} minutes is over the {MINUTE_CAP}-minute cap")
            except ValueError:
                problems.append(f"line {line}: minutes {spent!r} is not a number")
                bad = True
        if bad:
            invalid += 1
        elif score is not None:
            rated += 1
        elif reason:
            cannot += 1
        else:
            left += 1
    missing = [i for i in links if i not in seen]
    if missing:
        problems.append(f"{len(missing)} item(s) missing from the returned sheet (deleted rows?), "
                        f"for example {missing[0]}")
    return {"total": len(expected), "rated": rated, "cannot_rate": cannot, "left": left,
            "missing": len(missing), "invalid": invalid,
            "median_minutes": median(minutes) if minutes else None,
            "problems": problems, "warnings": warnings}


def find_sheets(folder) -> dict:
    return {m.group(1): p for p in sorted(Path(folder).glob("rater_*.csv"))
            if (m := SHEET_RE.match(p.name))}


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def lock(returned_dir, labels, name="ratings_locked.json") -> dict:
    """Record the SHA-256 of each returned sheet. Refuses to overwrite an earlier lock."""
    target = Path(returned_dir) / name
    if target.exists():
        raise FileExistsError(f"{target} already exists. A lock is never overwritten.")
    record = {"locked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "files": {f"rater_{label}.csv": sha256(Path(returned_dir) / f"rater_{label}.csv")
                        for label in labels}}
    target.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record