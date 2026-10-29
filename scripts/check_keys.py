"""Show how the API will read AIEVE_API_KEYS (keys are masked)."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
raw = os.getenv("AIEVE_API_KEYS", "")
if not raw:
    print("AIEVE_API_KEYS not found in .env")
for i, item in enumerate(raw.split(","), 1):
    parts = item.strip().split(":")
    if len(parts) != 3:
        print(f"entry {i}: BAD FORMAT (needs key:role:identity, got {len(parts)} parts)")
    else:
        key, role, ident = parts
        print(f"entry {i}: key starts '{key[:4]}', length {len(key)}, "
              f"role '{role}', identity '{ident[:12]}...'")