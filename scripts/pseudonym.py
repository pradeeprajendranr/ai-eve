"""Print the pseudonymous ID for a GitHub username (needed to set up an employee API key).

Usage:  python scripts/pseudonym.py octocat
"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from privacy.pseudonyms import is_salted, person_id_for_username


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username", help="GitHub username, for example octocat")
    args = parser.parse_args(argv)
    if not is_salted():
        print("WARNING: AIEVE_PSEUDONYM_SALT is not set, so this is the old unsalted ID.", file=sys.stderr)
    print(person_id_for_username(args.username))
    return 0


if __name__ == "__main__":
    sys.exit(main())