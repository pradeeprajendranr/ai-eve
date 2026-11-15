# AI-EVE evaluation protocol (pre-registration)

**Status: DRAFT prepared 15 November 2026. It becomes a pre-registration only when every `TODO`
below is filled in, the file is committed, and the commit is tagged `prereg-v1` BEFORE any rater
receives a sheet.** After registration, nothing above the "Amendments" heading is edited. Any
change is appended under Amendments with its date and reason.

| Field | Value |
|---|---|
| Registered on | TODO (date) |
| Git commit of this file | TODO (`git rev-parse HEAD` after committing) |
| Git tag | TODO (`prereg-v1`) |
| AI-EVE version evaluated (git commit) | TODO |
| Scoring profile and SHA-256 of its YAML | TODO (from the frozen snapshot manifest) |
| Snapshot name and collection date | TODO |

## 1. Purpose and scope

AI-EVE collects public evidence of work on a task (here: a merged pull request), verifies it, and
produces an explainable score with a confidence value. This study asks whether those scores agree
with careful human judgement of the same public record, and whether they do so better than simple
measures. The unit of analysis is the **pull request**. No individual developer is evaluated, named
or ranked in any result.

Out of scope: person-level scores, the engagement block (conversation and meeting signals), and
documents and screenshots evidence on repositories where it does not occur. These may appear as
exploratory or future work, never as primary results.

## 2. Research questions

- **RQ1 Agreement.** Do AI-EVE task scores agree with blind human ratings of the same PRs?
- **RQ2 Baselines.** Is the agreement better than simple baselines using the same data?
- **RQ3 Ablation.** Which evidence types matter? How much does agreement drop when each is removed?
- **RQ4 Gaming and confidence.** How much can low-value activity inflate a baseline score versus an
  AI-EVE score (synthetic study)? Does agreement improve on high-confidence tasks?

## 3. Hypotheses and decision rules

Only H1 and H2 are **primary**. Everything else is **exploratory** and will be labelled as such.

- **H1.** The lower bound of the 95% percentile-bootstrap CI (10,000 resamples, seed TODO) of
  Spearman's rho between the AI-EVE task score and the consensus rating is **at least 0.30**.
- **H2.** The 95% paired-bootstrap CI (same resamples) of `rho(AI-EVE) minus rho(best baseline)`
  **excludes 0 in AI-EVE's favour**. The best baseline is the one with the highest rho on the same
  items, chosen after seeing the data, which is deliberately conservative against AI-EVE.

If a primary hypothesis is not supported, it is reported as not supported. It is not rescued by
changing the metric, the threshold, the subset or the baselines.

### Power, stated plainly

The Spearman confidence interval is approximated with Fisher's z, standard error
`1.06 / sqrt(n - 3)`.

| n | 95% CI if true rho = 0.5 | Observed rho needed for H1 | Chance H1 is met if true rho = 0.4 / 0.5 / 0.6 / 0.7 |
|---|---|---|---|
| 60 | 0.27 to 0.68 | about 0.53 | 13% / 40% / 78% / 98% |
| 80 | 0.30 to 0.66 | about 0.50 | 16% / 51% / 89% / 100% |
| 100 | 0.33 to 0.64 | about 0.48 | 18% / 61% / 95% / 100% |

So even with n = 100 the study has a good chance of meeting H1 only if the true agreement is about
0.6 or higher. A "not supported" result at a true rho of 0.5 is a real possibility and is not a bug.
Differences between correlations smaller than about 0.15 cannot be claimed.

## 4. Sample

- **Sample size:** n = TODO (100 planned; 60 is the minimum acceptable, decided here and not later),
  plus 10% repeated items for rater self-consistency.
- **Repositories (TODO):** list them here before drawing. Selection rules, fixed before looking at any
  AI-EVE score: public; active (at least TODO merged PRs in the last 6 months); uses PR reviews and CI
  checks; English-language; no rater is a maintainer. Repository: TODO.
- **Population:** merged, human-authored PRs in the frozen snapshot.
- **Eligibility (never depends on AI-EVE scores or confidence):** the PR is merged; it is not
  bot-authored; its author is not a rater. PRs that AI-EVE cannot score **stay in the sample**, which
  measures coverage.
- **Draw:** round-robin across repositories, seed TODO, using `scripts/make_rating_sheets.py`
  against the frozen snapshot. The sampling info file (seed, counts, rules) is archived with the
  paper's materials. Re-drawing after any rater has started is not allowed.
- **Development set:** any tuning of AI-EVE (weights, verifiers, parameters) must use PRs outside
  the sample. The profile and code are **frozen** at the commit recorded above before the draw.

## 5. Raters and procedure

- **Raters:** TODO (2 required, 3 preferred), each an experienced developer, identified in all
  materials only by labels A, B, C. They did not author any sampled PR.
- **Blind:** raters never see AI-EVE output, other raters' scores, or `key.csv`. After calibration
  there is **no contact** between raters about the items.
- **Calibration:** one session on 5 PRs that are **not** in the sample (chosen by the researcher,
  TODO). Raters may discuss the rubric there. Any rubric clarification is logged under Amendments.
- **Per item:** open the public PR page and judge from the public record (description, discussion,
  reviews, CI results, the change itself). **Cap: 10 minutes per PR** (expected 3 to 6). Do not
  research the author, do not use AI tools to produce the rating, do not consult anyone.
- **Record** the score, the minutes spent, and notes if useful, in the rater's own sheet.
- **"Cannot rate":** leave the score empty and give a reason: `inaccessible`, `unfamiliar domain`,
  `too large to judge in 10 minutes`, or `other`.
- **Locking:** when a rater returns a sheet, record its SHA-256 and the date. No analysis comparing
  ratings with AI-EVE scores is run until all sheets are locked.

### Rubric: "How convincingly does the public record of this PR show the task was completed, and completed well?"

| Score | Anchor |
|---|---|
| 1 | Little or nothing in the record shows the task was done, or the change contradicts its stated purpose. |
| 2 | Some relevant change, but major doubts remain: unclear scope, unaddressed review concerns, failing or missing checks with no explanation. |
| 3 | Plausibly does what it says. Limited review or testing evidence. Some uncertainty remains. |
| 4 | Clear change that matches its description, with some review or discussion or passing checks. Minor gaps only. |
| 5 | Clearly complete and well done: change matches the description, reviewed by others, checks pass, concerns addressed, tests or docs where appropriate. |

## 6. Analysis plan

- **Consensus rating:** the mean of the raters' first ratings for an item. Repeated items are used
  only for self-consistency. An item is dropped from correlations if fewer than half of the raters
  rated it. The number dropped is reported.
- **Primary population:** items with a consensus rating and a computed AI-EVE score. Items where
  AI-EVE gives no score are reported as **coverage**. A sensitivity analysis gives them the lowest rank.
- **Statistics:** Spearman rho with average ranks; Kendall tau-b as a secondary check; seeded
  percentile bootstrap CIs; paired bootstrap for differences.
- **Baselines (fixed now):** B1 log of changed lines; B2 number of reviews; B3 share of CI checks
  that passed; B4 an unweighted checklist of AI-EVE's own evidence types (equal weights, no
  confidence). "Merged" cannot be a baseline because every sampled PR is merged.
- **Rater reliability:** Krippendorff's alpha (ordinal) across raters. Alpha of at least 0.80 is
  reliable. 0.667 to 0.80 is tentative. Below 0.667 the results are reported but flagged as
  unreliable, and the alpha is presented as a **ceiling** on achievable agreement. Self-consistency:
  quadratic-weighted kappa between a rater's first and repeated ratings.
- **Exploratory (labelled as such):** ablation by evidence type; confidence layer (agreement on
  high-confidence versus low-confidence tasks); a hard subset (merged PRs with failing or missing
  CI); results per repository; synthetic gaming study (adding trivial commits, splitting PRs,
  self-approval) measuring score inflation for baselines and AI-EVE.

## 7. Threats to validity (to be reported in the paper)

1. **Circularity.** AI-EVE and the raters both see merge status, reviews and CI. Some agreement is
   built in. Mitigations: baselines on the same data, the ablation, and the hard subset.
2. **Rater expertise and fatigue.** Few raters, long sheets; mitigated by calibration, the time cap
   and reliability reporting.
3. **Repository selection.** Chosen for being active and review-heavy; results may not transfer to
   projects with other habits (for example no formal approvals or issue links).
4. **Small n.** See the power table. Small differences are not claimed.
5. **Rubric subjectivity.** Reported through alpha and the ceiling interpretation.
6. **Synthetic gaming study.** Shows robustness to specific tactics, not real-world accuracy.
7. **Public data from real people.** See Ethics.

## 8. Ethics and data handling

- Analysis uses public GitHub metadata. No developer is named, ranked or evaluated in any result.
  Authors appear only as salted pseudonyms internally and are not reported.
- Raters are participants. Ethics approval or exemption: TODO (ask the institution; record the
  decision and reference here). Participation is voluntary and unpaid or paid as TODO.
- Raters are identified by labels, not names, in all research files. Rating sheets contain no author
  information. The key file and the database snapshot stay private.
- Comment text, message text and meeting content are never collected or stored by AI-EVE.

## Amendments

(none yet; append dated entries here, never edit above this line)