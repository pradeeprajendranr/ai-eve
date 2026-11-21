# Privacy and security design

AI-EVE processes information about people's work, so privacy is part of the design, not an add-on.
This page describes what the code does. Whether a particular use is lawful or fair is a separate
question (see the end).

## What is collected

| Collected | Never collected |
|---|---|
| Public GitHub metadata: pull requests, reviews (state and word count), CI results, issues, due dates | Comment text, chat or message text, meeting recordings or transcripts |
| For people who gave consent: comment counts and timing, meeting attendance minutes, action items | Direct messages, email, private repositories |
| Hashes and similarity sketches of documents and screenshots | The documents or images themselves; OCR text is turned into a vector and discarded |

## Pseudonyms

People are stored as **salted pseudonyms** (`gh_` plus a hash of the username and a secret salt,
`privacy/pseudonyms.py`). Usernames are never stored in the database or printed by the tools.

- Keep `AIEVE_PSEUDONYM_SALT` secret and backed up. Anyone who has it can test guesses of usernames
  against the stored ids, so **pseudonymous is not anonymous**.
- The database remembers which scheme built it. If the salt is changed, added or removed, the tools
  refuse to run (the *scheme guard*) instead of silently mixing two schemes. To change the salt on
  purpose: set the new value, run `python scripts/rebuild_pseudonyms.py --yes` (it makes a backup,
  and clears evidence, scores and people while keeping tasks, deadlines, overrides and the audit
  log), then collect again.

## Access control

- **API keys** are sent in the `X-API-Key` header and stored hashed (`sha256~...`,
  `scripts/hash_keys.py`). `scripts/check_keys.py` shows how each configured key is stored without
  printing it.
- **Lockout:** repeated wrong keys from one address are blocked for a while (10 failures in 5
  minutes by default), and the API answers 429.
- **Roles:** `admin` sees everything and is the only role that can erase a person; `lead` can
  override scores, set deadlines and read summaries; `employee` sees only their own data.
- **Team scoping:** with a team file (`config/teams.yaml`, from `config/teams.example.yaml`), a lead
  sees only the people on their teams. Without the file every lead sees everyone; with it, a lead
  who is not listed sees nobody. The file lists usernames, so it is personal data and is not
  committed to git. Usernames are converted to pseudonyms when the file is loaded.

## Consent for conversation and meeting data

Chat and meeting metadata is **opt-in**. A consent record names the person (as a pseudonym), a
source and a scope (`scripts/consent.py`; sources such as `github_comments` and `meeting_import`,
scopes `chat_metadata`, `meeting_attendance`, `action_items`).

- Nothing is collected for a person without active consent, and consent covers only activity from
  the day it was granted (an explicit, audited `--since` date can cover an earlier period when the
  person agrees to that).
- Withdrawing consent stops collection and removes the person from reports immediately. Data
  already collected can then be deleted (`consent.py delete ... --apply`, a dry run by default).
- Granting, withdrawing and deleting are written to the audit log.

## People's rights

- **Access:** `GET /people/{person_id}/export` returns everything stored about a person (an
  employee may call it for themselves). The export is audited.
- **Erasure:** `DELETE /people/{person_id}` (admin only) removes the person's evidence, scores and
  identity map, and records the deletion in the audit log.
- **Human oversight:** a lead can correct a score; the correction is a separate, explained row.
- **Explanations:** every score lists the evidence and rules behind it (`GET /evidence`).

## Retention

`scripts/retention.py` removes evidence older than `privacy.retention_days` in the scoring profile
(365 by default); `--audit` applies the audit log's own, longer limit
(`audit_retention_days`, 1095 days). It is a dry run unless you add `--apply`.

## Limits and your responsibility

- The metadata is public, but combining it into scores about named people can still affect them.
  Decide in advance who may see scores, for what purpose, and what a score is not allowed to be
  used for.
- Law differs by place (for example GDPR in the EU, DPDP in India). This project is not legal
  advice and has not had a legal review.
- Scores are unvalidated and can be gamed (see `docs/scoring.md`). Do not use them as the sole basis
  for any decision about a person.
- Report security problems privately: see `SECURITY.md`.
