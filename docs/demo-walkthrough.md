# Demo walkthrough (about 8 minutes) and question preparation

This script uses the **synthetic demo data** (`scripts/make_demo_data.py`), so no real person is
shown. The screens named here are the ones in `dashboard/app.py`; if you changed a label, change it
here too.

## Before you start (do this the evening before)

1. Docker Desktop is running. In the project folder: `docker compose up -d`, then
   `docker compose exec api python scripts/make_demo_data.py`. Open <http://127.0.0.1:8501>.
2. Have **two API keys** ready (from your password manager): the `admin` key, and the `employee` key
   whose identity is the pseudonym printed by the demo script (`demo_dev_1`). Test both once.
3. Keep **API documentation** open in a second tab: <http://127.0.0.1:8000/docs> (use your
   `AIEVE_API_PORT` if you changed it). It is your fallback if the dashboard misbehaves.
4. **Record a backup video** of this exact walkthrough (Windows: `Win + G`, then Capture, or use OBS).
   If anything fails on the day, play the video and narrate over it.
5. Take **screenshots** of each screen below for your slides and your paper.
6. Close everything that shows secrets (`.env`, password manager, terminals with keys) before
   sharing your screen.

## The talk track

| Time | What you show | What you say |
|---|---|---|
| 0:00 | One slide: the problem | "Managers judge work from impressions or from activity counts. Counts can be gamed and say nothing about whether the work was verified. AI-EVE builds a score only from evidence that can be checked, shows that evidence, and says how sure it is." |
| 0:45 | The architecture diagram from `README.md` | "Connectors collect public metadata. Verifiers check it. The engine combines the results into a score with a confidence. A role-based API and this dashboard sit on top. Everything is traceable back to stored evidence." |
| 1:30 | Sign in: sidebar **Connection**, paste the admin key | "My key decides what I can see and do. I'm signed in as admin." Point out the caption "Decision support for managers, not an automatic judge." |
| 1:45 | **Task scores**, then toggle **Hide low-evidence tasks** | "Each bar is a task score. Tasks with thin evidence are hidden by default. Missing evidence is a visible gap, never a zero, and it lowers the confidence." |
| 2:45 | **Why this score?**: pick a high-scoring task | "The score is explained in words: which checks contributed, with what weight, and what was missing. Underneath is the evidence behind it: merged, approved by a reviewer, CI passed." |
| 3:45 | Pick a low-scoring or thin task | "Here the evidence is weaker or missing, and the explanation says so. This is why I never present a score without its confidence." |
| 4:30 | **Manager override**: change a score, with a reason | "A manager can disagree, but only with a written reason. The computed score is never overwritten. The override is its own record, the explanation now names who did it and why, and it is written to an audit log." |
| 5:30 | **People summary** | "Two separate numbers per person: work quality as a range, and team contribution from reviews. Not one blended rating, so a strength cannot hide a weakness. Where there is not enough evidence, it says so instead of inventing a number. This is not a ranking." |
| 6:15 | Sign in with the **employee** key: **My summary**, **My data** | "An employee sees only their own data and can export everything stored about them. People are pseudonyms (`gh_...`), usernames are never stored, and comment text is never collected." |
| 7:00 | The privacy slide | "Chat and meeting data is opt-in with consent records. Consent can be withdrawn and the data deleted. An admin can erase a person." |
| 7:30 | The limitations slide | "Nothing here is validated yet. My evaluation is pre-registered: blind human ratings of merged pull requests, agreement measured with confidence intervals, and comparison against simple baselines. I also test how easily the score can be gamed." |

If you have only 5 minutes: skip the architecture slide, the deadline form and the privacy slide, and
keep the explanation and override screens, which are the heart of it.

## Question preparation

Answer honestly. "I don't know yet, and here is how I will find out" is a strong answer.

| Likely question | A truthful answer |
|---|---|
| Why not just count commits or pull requests? | Counts are easy to inflate and don't show that the work was reviewed, tested or finished. I compare AI-EVE against simple count-based baselines in the evaluation, so this is tested, not assumed. |
| How accurate is it? | I don't know yet. The study design is fixed in advance (`docs/evaluation_protocol.md`): blind raters, Spearman agreement with a bootstrap interval, baselines, and a pre-set rule for what counts as support. [Replace with the real result once you have one.] |
| Can it be gamed? | Yes, in known ways. For example, an approval from a second account looks like a real approval, because the code check sees review states, not who wrote them. I measure this with a synthetic gaming study and report it. |
| What does "confidence" mean? | How much evidence there was, not the probability the score is right. A high score with low confidence means "looks good, but thin evidence". |
| What about work that leaves no trace on GitHub? | It is invisible to this system. That is a stated limitation, and the reason scores are decision support and not a verdict. |
| Is this fair to the people scored? | It is designed to limit harm: pseudonyms, metadata only, consent for chat data, a human override with a reason, export and erasure. I do not claim it is safe to use on real people before it is validated. |
| Why two numbers per person? | A single number hides trade-offs, for example someone who writes little code but reviews a lot. |
| Why SQLite? Does it scale? | It is a research prototype. The Docker setup supports PostgreSQL as an option, but I developed and tested on SQLite. |
| What did you build yourself? | State exactly what you did, and which tools helped. Follow your college's rule on disclosing AI assistance (see the note in the paper plan). |
| What would you do next? | Run the study with more raters and repositories, reduce the second-account weakness (count distinct non-author reviewers), and add more kinds of evidence. |

## If something goes wrong on the day

- Dashboard won't load: open `/docs` and call `/scores` and `/evidence` there, or play the backup video.
- Wrong or empty data: `docker compose exec api python scripts/make_demo_data.py` reloads the demo
  (it refuses to run only if the database holds non-demo data).
- Keys rejected: check you're using the key, not its hash (`sha256~...`), and the right port.
- No internet: nothing in the demo needs it, because the demo data is local.