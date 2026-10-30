from types import SimpleNamespace

from scripts import run_pipeline


def fake_runner(failing=()):
    calls = []

    def run(cmd, cwd=None):
        calls.append(cmd[1:])
        return SimpleNamespace(returncode=1 if any(f in cmd for f in failing) else 0)

    return run, calls


def test_syncs_every_repo_then_scores(monkeypatch):
    run, calls = fake_runner()
    monkeypatch.setattr(run_pipeline.subprocess, "run", run)
    assert run_pipeline.main(["a/x", "b/y", "--limit", "7"]) == 0
    assert calls == [["scripts/github_sync.py", "a/x", "--limit", "7"],
                     ["scripts/github_sync.py", "b/y", "--limit", "7"],
                     ["scripts/score_all.py"]]


def test_one_failing_repo_does_not_stop_the_others_or_scoring(monkeypatch, capsys):
    run, calls = fake_runner(failing=["a/x"])
    monkeypatch.setattr(run_pipeline.subprocess, "run", run)
    assert run_pipeline.main(["a/x", "b/y"]) == 1
    assert len(calls) == 3 and calls[-1] == ["scripts/score_all.py"]
    assert "FAILED to sync a/x" in capsys.readouterr().out


def test_failing_scoring_is_reported(monkeypatch, capsys):
    run, _ = fake_runner(failing=["scripts/score_all.py"])
    monkeypatch.setattr(run_pipeline.subprocess, "run", run)
    assert run_pipeline.main(["a/x"]) == 1
    assert "FAILED to score" in capsys.readouterr().out