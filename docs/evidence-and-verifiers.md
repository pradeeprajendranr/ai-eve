# Evidence and verifiers

## Evidence rows

Every fact is one row (`schema/evidence.py`): an `id`, the pseudonymous `person_id`, the `task_id`,
an `evidence_type` (timeliness, code, document, screenshot, collaboration), a `source`, a
`timestamp`, a JSON `payload`, and an optional explanation. Rows are identified by stable ids such as
`github:pull:owner/repo#12`, so collecting again updates instead of duplicating.

A GitHub task (`github:owner/repo#12`) can carry these payload kinds:

| `kind` | Fields used by the verifiers |
|---|---|
| `issue` | state, `due_on` and its source, `closed_at`, `author_is_bot` |
| `pull_request` | state, `changed_lines`, `linked_issue`, `author_is_bot`, `head_sha` |
| `merge_status` | `merged`, `merged_at` |
| `review` | state (approved, commented, changes requested), `body_words`, `reviewer_is_bot` |
| `check_run` | status and conclusion of each CI check |
| `document`, `screenshot` | hashes and sketches, never the content itself |

Comment and meeting evidence (opt-in) uses the kinds `comment`, `meeting_attendance` and
`action_item`, and feeds only the experimental engagement block (see `docs/scoring.md`).

## Verifiers

Each verifier returns `(verification, confidence, note)`. `verification` is between 0 and 1.
`None` means there was nothing to judge, which the engine treats as a gap.

- **Timeliness** (`verifiers/timeliness.py`): compares the completion time with the deadline. A
  deadline set by a manager in AI-EVE beats one found on GitHub (milestone or label). The profile
  sets whether work counts from submission or from merge, the penalty per day late, and a
  provisional score for overdue work that is not yet submitted.
- **Code** (`verifiers/code.py`): reads signals from the pull request: merged, approved, CI passed,
  linked issue, non-trivial size. Signals that are not known are left out, and confidence grows with
  how many were known. An open pull request is "in progress" (no verdict). The exact signals and
  weights are in that file.
- **Documents** (`verifiers/document.py`): uses text statistics, an exact hash and a similarity
  sketch to spot empty, templated or copied documents. Content is not stored.
- **Screenshots** (`verifiers/screenshot.py`): image hashes to detect reuse, and optional OCR
  (off by default) whose text is turned into a vector and discarded.

`scoring/pipeline.py` runs all of them for a task and hands the results to the scoring engine.

## Bots

Tasks authored by bots are skipped, and bot reviews do not count towards team contribution.
