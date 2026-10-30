"""Turn the many evidence rows of one task into the inputs the verifiers expect."""

FAILING = {"failure", "timed_out", "cancelled", "action_required"}
PASSING = {"success", "neutral", "skipped"}


def aggregate_pr(payloads: list[dict]) -> dict:
    """Join one PR's rows into the dict that verify_code() reads.

    Returns {} when the task has no pull_request row (so verify_code reports a gap).
    """
    pr = next((p for p in payloads if p.get("kind") == "pull_request"), None)
    if pr is None:
        return {}

    merge = next((p for p in payloads if p.get("kind") == "merge_status"), {})
    reviews = [p.get("state") for p in payloads if p.get("kind") == "review"]
    checks = [p for p in payloads if p.get("kind") == "check_run"]

    # CI: any failing check = failure; all finished and passing = success; else unknown
    if not checks:
        ci_state = None
    elif any(c.get("conclusion") in FAILING for c in checks):
        ci_state = "failure"
    elif all(c.get("status") == "completed" and c.get("conclusion") in PASSING for c in checks):
        ci_state = "success"
    else:
        ci_state = None

    return {
        "merged": merge.get("merged"),
        "state": pr.get("state"),
        "reviews": reviews,
        "ci_state": ci_state,
        "linked_issue": pr.get("linked_issue"),
        "changed_lines": pr.get("changed_lines"),
    }


def task_timing(payloads: list[dict], completion: str = "merged") -> tuple:
    """Return (due_at, completed_at) for verify_timeliness().

    completion="merged": work counts as done when it was merged (or the issue closed).
    completion="submitted": for MERGED pull requests, work counts as done when the PR was
    opened, so a slow reviewer does not make the author look late. An unmerged PR never
    counts as submitted work (opening an empty PR before the deadline must not pay off).
    """
    issue = next((p for p in payloads if p.get("kind") == "issue"), {})
    merge = next((p for p in payloads if p.get("kind") == "merge_status"), {})
    pr = next((p for p in payloads if p.get("kind") == "pull_request"), {})

    completed_at = merge.get("merged_at") or issue.get("closed_at")
    if completion == "submitted" and merge.get("merged"):
        completed_at = pr.get("created_at") or completed_at
    return issue.get("due_on"), completed_at


def github_due_source(payloads: list[dict]):
    """Where the GitHub deadline came from: 'milestone', 'label', 'body' or None.
    Rows collected before due_source existed only knew about milestones."""
    issue = next((p for p in payloads if p.get("kind") == "issue"), {})
    return issue.get("due_source") or ("milestone" if issue.get("due_on") else None)