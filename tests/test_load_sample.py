"""scripts/load_sample.py: a topic and a real saved run into a temporary database. No API call."""
import json
import sys

import pytest

from app.core.deadlines import today_in_israel
from app.storage.repository import latest_analysis, list_topics, list_updates
from app.web import create_app
from scripts import load_sample as ls
from scripts import seed as sd

_opened = None  # a list while a test records which files are opened


def _record_open(event, args):
    if event == "open" and _opened is not None:
        _opened.append(str(args[0]))


sys.addaudithook(_record_open)  # an audit hook cannot be removed, so it is idle unless _opened is a list


def test_loads_a_topic_with_a_current_analysis(engine, db_url):
    topic_id = ls.load_sample(engine, ls.read_sample("topic3", ls.FINAL_STAMP, 1), today_in_israel())

    ids = {u["id"] for u in list_updates(engine, topic_id)}
    saved = latest_analysis(engine, topic_id)
    assert set(saved["update_ids"]) == ids
    assert {f["update_id"] for row in saved["result"]["items"] for f in row["findings"]} <= ids
    assert "meta" not in saved["result"] and saved["meta"]["model"]
    assert saved["our_side"]
    html = create_app(db_url).test_client().get(f"/topics/{topic_id}").get_data(as_text=True)
    assert "ניתוח העדכונים" in html
    assert "הניתוח נעשה לפני השינויים" not in html


def test_ids_are_mapped_and_not_just_equal(engine):
    # A second topic gets database ids that differ from the numbers in its file
    ls.load_sample(engine, ls.read_sample("topic3", ls.FINAL_STAMP, 1), today_in_israel())
    topic_id = ls.load_sample(engine, ls.read_sample("topic6", ls.FINAL_STAMP, 1), today_in_israel())

    ids = {u["id"] for u in list_updates(engine, topic_id)}
    result = latest_analysis(engine, topic_id)["result"]
    assert result["injection_warnings"] and result["direction_warnings"]
    for warning in result["injection_warnings"] + result["direction_warnings"]:
        assert warning["update_id"] in ids


def test_a_run_pointing_at_a_missing_update_writes_nothing(tmp_path, monkeypatch, db_url, engine):
    sample = ls.read_sample("topic3", ls.FINAL_STAMP, 1)
    bad = {**sample[2], "direction_warnings": [{"update_id": 999, "entry_date": "2026-11-01"}]}
    folder = tmp_path / "scripts" / "topic3" / "eval"
    folder.mkdir(parents=True)
    (folder / f"topic3_run1_{ls.FINAL_STAMP}.json").write_text(
        json.dumps({"ok": True, "result": bad}), encoding="utf-8"
    )
    monkeypatch.setattr(sd, "ROOT", tmp_path)
    monkeypatch.setenv("DATABASE_URL", db_url)

    assert ls.main(["--topics", "3"]) == 1
    assert list_topics(engine) == []


def test_a_missing_run_file_writes_nothing(monkeypatch, db_url, engine):
    monkeypatch.setenv("DATABASE_URL", db_url)

    assert ls.main(["--topics", "3", "--run", "99"]) == 1
    assert list_topics(engine) == []


def test_only_the_topic_file_and_the_run_file_are_read(monkeypatch, db_url):
    global _opened
    monkeypatch.setenv("DATABASE_URL", db_url)
    _opened = []
    try:
        assert ls.main(["--topics", "3,5,6"]) == 0
        read = [path.replace("\\", "/") for path in _opened]
    finally:
        _opened = None

    in_topics = {path.split("/scripts/")[1] for path in read if "/scripts/topic" in path}
    assert in_topics == {
        f"topic{n}/{name}"
        for n in (3, 5, 6)
        for name in (f"topic{n}_updates.md", f"eval/topic{n}_run1_{ls.FINAL_STAMP}.json")
    }
