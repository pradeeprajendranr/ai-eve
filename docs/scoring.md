# Scoring

## A task score

For one task, each evidence type that has a result contributes `(v, c)`: the verification `v`
(0 to 1) and the verifier's confidence `c` (0 to 1). With profile weights `w`:

```
score      = sum(w * c * v) / sum(w * c)      over the evidence types that have a result
confidence = sum(w * c) / sum(w)              over all types in the profile
```

- A type with no result is a **gap**: it is left out of the average and lowers the confidence.
  It never counts as zero.
- If confidence is below `min_confidence` in the profile, the task is flagged **low evidence**. It
  keeps its score, but it is not counted in person-level averages.
- If nothing usable exists, no score is produced ("No usable evidence").
- The weights, the minimum confidence and the timeliness settings are in
  `scoring/profiles/developer.yaml`. The result also records the profile version, so old scores
  can be traced to the rules that made them.

Each score comes with a **plain-language explanation** listing every contribution, every gap and
the share each type had in the result. The confidence and the low-evidence flag are stored as
columns (`scores.confidence`, `scores.low_evidence`); the explanation text is kept as well.

## Manager overrides

A lead or admin can replace a score with a value between 0 and 1 and a written reason (at least 5
characters). The override is a separate row (`profile_version = manager-override`); the computed
score is never overwritten, and the audit log records the old and new values and the actor. An
overridden score counts as manager-confirmed, with full confidence.

## Person-level report

`scoring/people_report.py` builds one summary per person, and keeps the numbers **separate** so a
strength in one cannot hide a weakness in the other:

- **Work quality:** an average of the person's counted task scores, weighted by confidence and task
  difficulty, shown as a **range**, not a single value. It needs a minimum number of scored tasks.
- **Team contribution:** from the reviews the person gave on other people's pull requests, weighted
  by how substantive and how hard the reviewed work was, and saturating so volume cannot dominate.
  It needs a minimum number of reviewed pull requests.
- **Engagement (experimental):** discussion on other people's threads, meeting attendance and
  action items. Only for people who gave consent. It is a separate block, never mixed into the two
  numbers above, and it is labelled as a weak signal that must not be used to rank people.

When there is not enough evidence for a number, the report says so instead of showing a value.

## Known limits

- The scores measure what leaves a public trace. Work that does not is invisible.
- Signals such as approvals, CI results and size can be inflated (see the gaming study:
  `scripts/run_gaming.py`).
- None of this is validated until the study in `docs/evaluation_protocol.md` has been run.
