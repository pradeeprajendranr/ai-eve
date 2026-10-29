"""Print a ready-to-paste AIEVE_API_KEYS line with fresh random keys.

Usage: python scripts\\make_env_line.py <employee person_id>
"""
import secrets
import sys

if len(sys.argv) != 2:
    raise SystemExit("Usage: python scripts\\make_env_line.py <employee person_id>")

person_id = sys.argv[1]
k = [secrets.token_urlsafe(24) for _ in range(3)]
print(f"AIEVE_API_KEYS={k[0]}:admin:admin_1,{k[1]}:lead:lead_1,{k[2]}:employee:{person_id}")