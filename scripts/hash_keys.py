"""Print AIEVE_API_KEYS with every key replaced by its hash, so .env no longer holds working keys.

Usage:  python scripts/hash_keys.py
It only PRINTS the new line; it never edits .env. Before you replace the line in .env, save the
PLAIN keys somewhere safe (a password manager): after hashing they cannot be recovered.
"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env")

from api.security import HASH_PREFIX, hash_key


def hash_line(raw: str) -> str:
    """Hash every plain key in a 'key:role:identity,...' line; hashed ones are left as they are."""
    out = []
    for item in raw.split(","):
        parts = item.strip().split(":")
        if len(parts) == 3 and not parts[0].startswith(HASH_PREFIX):
            parts[0] = hash_key(parts[0])
        out.append(":".join(parts))
    return ",".join(out)


def main() -> int:
    raw = os.getenv("AIEVE_API_KEYS", "")
    if not raw:
        print("AIEVE_API_KEYS not found in .env")
        return 1
    print("SAVE THE PLAIN KEYS FIRST. After hashing they cannot be recovered.\n")
    print("AIEVE_API_KEYS=" + hash_line(raw))
    return 0


if __name__ == "__main__":
    sys.exit(main())