# Security policy

AI-EVE is research software that handles pseudonymised information about people's work, so
security and privacy reports are taken seriously.

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Use GitHub's private reporting instead: open the repository's **Security** tab and choose
**Report a vulnerability**. Include what you found, how to reproduce it, and which version or
commit you tested.

This is a small research project. I aim to acknowledge a report within 7 days and to tell you
what I plan to do about it, but I can't promise a fixed fix time.

## What counts

- Anything that exposes API keys, the pseudonym salt, tokens, or the database to someone who
  should not see them.
- Any way to read or change another team's data, or to bypass the roles (admin, lead, employee).
- Any way to recover a real person's identity from the pseudonymous data.
- Collection or storage of anything beyond the documented metadata (for example message or
  comment text).
- Vulnerable dependencies that affect AI-EVE as configured.

## Supported versions

Only the latest release on the `main` branch is supported.

## If you run AI-EVE yourself

- Keep `.env` out of version control (it is in `.gitignore`). Store API keys hashed
  (`scripts/hash_keys.py`) and never paste real keys, tokens or the salt into issues, chats or
  screenshots.
- Choose `AIEVE_PSEUDONYM_SALT` once, keep it private and backed up, and do not change it once data
  exists. Anyone who has the salt can test guesses of usernames against the pseudonyms.
- Bind the services to `127.0.0.1` (the default in `docker-compose.yml`) and put an HTTPS reverse
  proxy in front if you expose them (`deploy/Caddyfile.example`).
- Only collect conversation or meeting metadata for people who have given consent, and honour
  withdrawal (`scripts/consent.py`).
