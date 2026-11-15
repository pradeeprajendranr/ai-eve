import csv
import json

import pytest

from evaluation import ratings as rt
from scripts import check_ratings as cli

HEAD = "item_id,pr_url,score,cannot_rate_reason,minutes,notes\n"
EXPECTED = [{"item_id": f"it_{i}", "pr_url": f"https://github.com/o/r/pull/{i}"} for i in range(1, 6)]


def sheet(rows, head=HEAD):
    return head + "".join(r + "\n" for r in rows)


def check(rows_text, head=HEAD):
    text = sheet(rows_text, head)
    import io
    reader = csv.DictReader(io.StringIO(text))
    rows = [{k.strip(): (v or "").strip() for k, v in r.items()} for r in reader]
    return rt.check_sheet(EXPECTED, rows, reader.fieldnames)


def line(i, score="", reason="", minutes="", url=None):
    return f"it_{i},{url or f'https://github.com/o/r/pull/{i}'},{score},{reason},{minutes},"


def test_progress_counts():
    r = check([line(1, 4, minutes=3), line(2, 2, minutes=5), line(3, reason="inaccessible"),
               line(4), line(5)])
    assert (r["rated"], r["cannot_rate"], r["left"], r["missing"]) == (2, 1, 2, 0)
    assert r["problems"] == [] and r["median_minutes"] == 4


@pytest.mark.parametrize("value,ok", [("1", True), ("5", True), ("4.0", True), ("0", False),
                                      ("6", False), ("3.5", False), ("seven", False), ("-2", False)])
def test_score_must_be_a_whole_number_from_1_to_5(value, ok):
    r = check([line(1, value)] + [line(i) for i in range(2, 6)])
    assert (r["problems"] == []) == ok and (r["rated"] == 1) == ok


def test_decimal_comma_scores_from_european_excel_are_understood():
    assert rt.parse_score("4,0") == 4


def test_unknown_duplicate_and_blank_ids_are_problems():
    r = check([line(1, 3), "it_999,https://x,3,,,", line(1, 4), ",,3,,,"]
              + [line(i) for i in range(2, 6)])
    text = " ".join(r["problems"])
    assert "unknown item_id 'it_999'" in text and "duplicate item_id 'it_1'" in text
    assert "row without item_id" in text and r["rated"] == 1       # the duplicate is not counted


def test_deleted_rows_are_reported():
    r = check([line(1, 3), line(2, 3)])
    assert r["missing"] == 3 and "3 item(s) missing" in r["problems"][0]


def test_score_and_reason_together_is_a_problem():
    r = check([line(1, 3, reason="other")] + [line(i) for i in range(2, 6)])
    assert any("both a score and" in p for p in r["problems"]) and r["rated"] == 0


def test_changed_link_is_a_problem():
    r = check([line(1, 3, url="https://github.com/o/r/pull/777")] + [line(i) for i in range(2, 6)])
    assert any("pr_url was changed" in p for p in r["problems"])


def test_minutes_validation_and_cap_warning():
    r = check([line(1, 3, minutes="12"), line(2, 3, minutes="abc"), line(3, 3, minutes="-1")]
              + [line(4), line(5)])
    assert any("12 minutes is over the 10-minute cap" in w for w in r["warnings"])
    assert sum("minutes" in p and "not a number" in p for p in r["problems"]) == 2


def test_odd_reason_text_is_a_warning_not_a_problem():
    r = check([line(1, reason="Inaccessible"), line(2, reason="dunno")] + [line(i) for i in range(3, 6)])
    assert r["cannot_rate"] == 2 and r["problems"] == [] and len(r["warnings"]) == 1


def test_missing_columns_are_reported_clearly():
    r = check(["it_1,3"], head="item_id,score\n")
    assert r["problems"] == ["missing column(s): cannot_rate_reason"]


def test_read_sheet_handles_bom_semicolons_and_windows_encoding(tmp_path):
    bom = tmp_path / "a.csv"
    bom.write_bytes(("\ufeff" + HEAD + line(1, 4) + "\n").encode("utf-8"))
    rows, notes, fields = rt.read_sheet(bom)
    assert rows[0]["score"] == "4" and notes == []
    semi = tmp_path / "b.csv"
    semi.write_text("item_id;pr_url;score;cannot_rate_reason;minutes;notes\nit_1;u;4;;;\n", encoding="utf-8")
    rows, notes, _ = rt.read_sheet(semi)
    assert rows[0]["score"] == "4" and "separator" in notes[0]
    cp = tmp_path / "c.csv"
    cp.write_bytes((HEAD + "it_1,u,4,,,caf\xe9\n").encode("cp1252"))
    rows, notes, _ = rt.read_sheet(cp)
    assert rows[0]["notes"] == "caf\u00e9" and "Windows-1252" in notes[0]


# ----------------------------------------------------------------------- the script

def make_draw(tmp_path, raters=("A", "B")):
    draw = tmp_path / "draw"
    draw.mkdir()
    for label in raters:
        (draw / f"rater_{label}.csv").write_text(sheet([line(i) for i in range(1, 6)]), encoding="utf-8-sig")
    return draw


def give_back(draw, label, rows):
    folder = draw / "returned"
    folder.mkdir(exist_ok=True)
    (folder / f"rater_{label}.csv").write_text(sheet(rows), encoding="utf-8")


def test_script_reports_progress_and_missing_raters(tmp_path, capsys):
    draw = make_draw(tmp_path)
    assert cli.main([str(draw)]) == 3                       # nothing returned
    give_back(draw, "A", [line(1, 4), line(2, 3), line(3), line(4), line(5)])
    assert cli.main([str(draw)]) == 0
    out = capsys.readouterr().out
    assert "Rater A: 2 of 5 done (40%): 2 rated, 0 cannot rate, 3 left" in out
    assert "Rater B: not returned yet (5 items)" in out


def test_script_exit_code_2_when_there_are_problems(tmp_path, capsys):
    draw = make_draw(tmp_path)
    give_back(draw, "A", [line(1, 9)] + [line(i) for i in range(2, 6)])
    assert cli.main([str(draw)]) == 2
    assert "PROBLEM: line 2: score '9'" in capsys.readouterr().out


def test_lock_only_when_everyone_is_finished_and_never_overwrites(tmp_path, capsys):
    draw = make_draw(tmp_path)
    give_back(draw, "A", [line(i, 3) for i in range(1, 6)])
    cli.main([str(draw), "--lock"])
    assert "Not locked" in capsys.readouterr().out
    assert not (draw / "returned" / "ratings_locked.json").exists()
    give_back(draw, "B", [line(1, 4), line(2, 3), line(3, reason="other"), line(4, 5), line(5, 1)])
    assert cli.main([str(draw), "--lock"]) == 0
    record = json.loads((draw / "returned" / "ratings_locked.json").read_text())
    assert sorted(record["files"]) == ["rater_A.csv", "rater_B.csv"]
    assert record["files"]["rater_A.csv"] == rt.sha256(draw / "returned" / "rater_A.csv")
    assert cli.main([str(draw), "--lock"]) == 1
    assert "never overwritten" in capsys.readouterr().out


def test_no_templates_is_a_clean_stop(tmp_path, capsys):
    assert cli.main([str(tmp_path)]) == 1
    assert "STOP" in capsys.readouterr().out