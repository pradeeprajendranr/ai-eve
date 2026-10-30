"""Run the whole pipeline once: sync each repository, then verify and score.

Usage:  python scripts/run_pipeline.py owner/repo [owner/repo ...] [--limit 20]
Schedule it to run every hour. Exit code is 0 only if every step succeeded.
"""

import argparse
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_step(args: list) -> bool:
    """Run one script with the same Python (so the venv is used). True if it succeeded."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp} UTC] running: {' '.join(args)}", flush=True)
    return subprocess.run([sys.executable, *args], cwd=ROOT).returncode == 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repos", nargs="+", help="Public repositories, e.g. owner/name")
    parser.add_argument("--limit", type=int, default=20,
                        help="Most recent issues and PRs to read per repository")
    args = parser.parse_args(argv)

    failed = [repo for repo in args.repos
              if not run_step(["scripts/github_sync.py", repo, "--limit", str(args.limit)])]
    scored = run_step(["scripts/score_all.py"])     # still score, so other repos update

    for repo in failed:
        print(f"FAILED to sync {repo}")
    if not scored:
        print("FAILED to score")
    return 1 if failed or not scored else 0


if __name__ == "__main__":
    sys.exit(main())