from datetime import date

import pytest

from app.core.deadlines import CLOSED, OPEN
from app.storage.db import get_engine
from app.storage.repository import (
    MAX_ID,
    MAX_MILESTONE_LENGTH,
    MAX_OUTCOME_LENGTH,
    MAX_TITLE_LENGTH,
    add_topic,
    delete_topic,
    get_topic,
    list_topics,
    set_topic_status,
    update_topic,
)

OUTCOME = "אישור כתוב מהספק"
DUE = date(2026, 11, 3)


def test_saved_topic_survives_new_connection(db_url):
    add_topic(get_engine(db_url), "תשובה מהספק", date(2026, 11, 3), OUTCOME)

    rows = list_topics(get_engine(db_url))

    assert len(rows) == 1
    assert rows[0]["title"] == "תשובה מהספק"
    assert rows[0]["due_date"] == date(2026, 11, 3)


@pytest.mark.parametrize("title", ["", "   ", "\t\n"])
def test_blank_title_rejected_and_nothing_saved(engine, title):
    with pytest.raises(ValueError):
        add_topic(engine, title, date(2026, 11, 3), OUTCOME)

    assert list_topics(engine) == []


def test_title_length_limit(engine):
    add_topic(engine, "x" * MAX_TITLE_LENGTH, date(2026, 11, 3), OUTCOME)
    with pytest.raises(ValueError):
        add_topic(engine, "x" * (MAX_TITLE_LENGTH + 1), date(2026, 11, 3), OUTCOME)

    assert len(list_topics(engine)) == 1


def test_title_is_trimmed(engine):
    add_topic(engine, "  x  ", date(2026, 11, 3), OUTCOME)

    assert list_topics(engine)[0]["title"] == "x"


def test_html_title_stored_verbatim(engine):
    add_topic(engine, "<script>alert(1)</script>", date(2026, 11, 3), OUTCOME)

    assert list_topics(engine)[0]["title"] == "<script>alert(1)</script>"


def test_sorted_by_due_date_then_id(engine):
    add_topic(engine, "late", date(2026, 12, 1), OUTCOME)
    add_topic(engine, "early", date(2026, 11, 1), OUTCOME)
    add_topic(engine, "early-second", date(2026, 11, 1), OUTCOME)

    assert [r["title"] for r in list_topics(engine)] == ["early", "early-second", "late"]


def test_outcome_saved_and_trimmed(engine):
    topic_id = add_topic(engine, "x", DUE, "  שורה א\nשורה ב  ")

    assert get_topic(engine, topic_id)["required_outcome"] == "שורה א\nשורה ב"


@pytest.mark.parametrize("outcome", ["", "   ", "\t\n"])
def test_blank_outcome_rejected_and_nothing_saved(engine, outcome):
    with pytest.raises(ValueError, match="outcome_blank"):
        add_topic(engine, "x", DUE, outcome)

    assert list_topics(engine) == []


def test_outcome_length_limit(engine):
    add_topic(engine, "x", DUE, "y" * MAX_OUTCOME_LENGTH)
    with pytest.raises(ValueError, match="outcome_too_long"):
        add_topic(engine, "x", DUE, "y" * (MAX_OUTCOME_LENGTH + 1))

    assert len(list_topics(engine)) == 1


def test_html_outcome_stored_verbatim(engine):
    topic_id = add_topic(engine, "x", DUE, "<b>y</b>")

    assert get_topic(engine, topic_id)["required_outcome"] == "<b>y</b>"


def test_get_topic_missing_returns_none(engine):
    assert get_topic(engine, 999) is None


def test_update_topic_changes_fields(engine):
    topic_id = add_topic(engine, "old", DUE, OUTCOME)

    assert update_topic(engine, topic_id, "  new  ", date(2026, 12, 1), "תוצאה חדשה", "") is True

    topic = get_topic(engine, topic_id)
    assert (topic["title"], topic["due_date"], topic["required_outcome"]) == ("new", date(2026, 12, 1), "תוצאה חדשה")


@pytest.mark.parametrize("title, outcome", [("", OUTCOME), ("x", ""), ("x" * (MAX_TITLE_LENGTH + 1), OUTCOME)])
def test_update_topic_invalid_leaves_topic_unchanged(engine, title, outcome):
    topic_id = add_topic(engine, "old", DUE, OUTCOME)

    with pytest.raises(ValueError):
        update_topic(engine, topic_id, title, date(2026, 12, 1), outcome, "")

    topic = get_topic(engine, topic_id)
    assert (topic["title"], topic["due_date"], topic["required_outcome"]) == ("old", DUE, OUTCOME)


def test_update_topic_missing_returns_false(engine):
    assert update_topic(engine, 999, "x", DUE, OUTCOME, "") is False


def test_delete_topic_removes_only_that_topic(engine):
    gone = add_topic(engine, "gone", DUE, OUTCOME)
    kept = add_topic(engine, "kept", DUE, OUTCOME)

    assert delete_topic(engine, gone) is True

    assert get_topic(engine, gone) is None
    assert [t["id"] for t in list_topics(engine)] == [kept]


def test_delete_topic_missing_returns_false(engine):
    assert delete_topic(engine, 999) is False


# --- status and milestone (stage 7) ---


def test_new_topic_is_open_with_an_empty_milestone(engine):
    topic = get_topic(engine, add_topic(engine, "x", DUE, OUTCOME))

    assert (topic["status"], topic["milestone"]) == (OPEN, "")


def test_close_and_reopen(engine):
    topic_id = add_topic(engine, "x", DUE, OUTCOME)

    assert set_topic_status(engine, topic_id, CLOSED) is True
    assert get_topic(engine, topic_id)["status"] == CLOSED
    assert set_topic_status(engine, topic_id, OPEN) is True
    assert get_topic(engine, topic_id)["status"] == OPEN


@pytest.mark.parametrize("status", ["", "done", "Closed", None])
def test_unknown_status_is_rejected(engine, status):
    topic_id = add_topic(engine, "x", DUE, OUTCOME)

    with pytest.raises(ValueError, match="status_invalid"):
        set_topic_status(engine, topic_id, status)

    assert get_topic(engine, topic_id)["status"] == OPEN


@pytest.mark.parametrize("topic_id", [999, MAX_ID, MAX_ID + 1, 2**70])
def test_status_of_a_missing_topic_returns_false(engine, topic_id):
    assert set_topic_status(engine, topic_id, CLOSED) is False


def test_milestone_saved_and_trimmed(engine):
    topic_id = add_topic(engine, "x", DUE, OUTCOME, "  הגשת הקטלוג  ")

    assert get_topic(engine, topic_id)["milestone"] == "הגשת הקטלוג"


def test_milestone_length_limit(engine):
    add_topic(engine, "x", DUE, OUTCOME, "מ" * MAX_MILESTONE_LENGTH)
    with pytest.raises(ValueError, match="milestone_too_long"):
        add_topic(engine, "x", DUE, OUTCOME, "מ" * (MAX_MILESTONE_LENGTH + 1))

    assert len(list_topics(engine)) == 1


def test_html_milestone_stored_verbatim(engine):
    topic_id = add_topic(engine, "x", DUE, OUTCOME, "<script>alert(1)</script>")

    assert get_topic(engine, topic_id)["milestone"] == "<script>alert(1)</script>"


def test_update_topic_requires_the_milestone(engine):
    topic_id = add_topic(engine, "x", DUE, OUTCOME, "אבן דרך")

    with pytest.raises(TypeError):
        update_topic(engine, topic_id, "x", DUE, OUTCOME)  # noqa: the missing argument is the point

    assert get_topic(engine, topic_id)["milestone"] == "אבן דרך"


def test_editing_a_closed_topic_keeps_it_closed_and_saves_the_milestone(engine):
    topic_id = add_topic(engine, "x", DUE, OUTCOME, "ישנה")
    set_topic_status(engine, topic_id, CLOSED)

    assert update_topic(engine, topic_id, "y", DUE, OUTCOME, "חדשה") is True

    topic = get_topic(engine, topic_id)
    assert (topic["title"], topic["status"], topic["milestone"]) == ("y", CLOSED, "חדשה")


def test_update_topic_can_clear_the_milestone(engine):
    topic_id = add_topic(engine, "x", DUE, OUTCOME, "ישנה")

    update_topic(engine, topic_id, "x", DUE, OUTCOME, "")

    assert get_topic(engine, topic_id)["milestone"] == ""
