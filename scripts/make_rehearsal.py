"""Create a REHEARSAL copy of a draw folder with synthetic ratings, to practise the analysis.

Usage: python scripts/make_rehearsal.py evaluation/sheets/draw-<seed> --seed 1

Writes <draw>-REHEARSAL/ next to the real draw: the same key and templates, fake random ratings
in returned/, a lock file, and "rehearsal": true in sampling_info.json (the analysis prints a
banner for it). The real draw folder is never touched. The fake ratings share a hidden random
"quality" per item, so rater agreement looks realistic, but they are unrelated to any AI-EVE
score. The results mean nothing.
"""

import argparse
import csv
import json
import random
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation import ratings as rt
from evaluation import sampling


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("draw")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)

    draw = Path(args.draw)
    if not (draw / "key.csv").exists():
        print(f"STOP: {draw} does not look like a draw folder (no key.csv).")
        return 1
    target = draw.parent / f"{draw.name}-REHEARSAL"
    if target.exists():
        print(f"STOP: {target} already exists.")
        return 1
    shutil.copytree(draw, target, ignore=shutil.ignore_patterns("returned", "analysis_result*.json"))
    info_file = target / "sampling_info.json"
    info = json.loads(info_file.read_text(encoding="utf-8"))
    info["rehearsal"] = True
    info_file.write_text(json.dumps(info, indent=2), encoding="utf-8")

    rng = random.Random(args.seed)
    key = {}
    with open(target / "key.csv", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            key[row["item_id"]] = row["repeat_of"] or row["item_id"]
    quality = {}
    returned = target / "returned"
    returned.mkdir()
    labels = []
    for label, template in sorted(rt.find_sheets(target).items()):
        labels.append(label)
        rows, _, _ = rt.read_sheet(template)
        for row in rows:
            original = key[row["item_id"]]
            q = quality.setdefault(original, rng.uniform(1, 5))
            if rng.random() < 0.04:
                row["cannot_rate_reason"] = "other"
                continue
            row["score"] = str(min(5, max(1, round(q + rng.gauss(0, 0.8)))))
            row["minutes"] = str(round(rng.uniform(2, 7), 1))
        with open(returned / template.name, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=sampling.SHEET_COLUMNS)
            writer.writeheader()
            writer.writerows([{c: r.get(c, "") for c in sampling.SHEET_COLUMNS} for r in rows])
    rt.lock(returned, labels)
    print(f"REHEARSAL folder written: {target}\nThese ratings are synthetic. Do not report anything "
          f"computed from them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())