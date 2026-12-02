"""The saved analysis on the topic page, and the direction-controls filter. No model call anywhere."""
import re
from datetime import date

import pytest

from app.core.analysis import CONFIRMED, MISSING, REPORTED_DONE
from app.core.deadlines import CLOSED, OPEN
from app.storage.repository import (
    THREAD,
    USER_SUMMARY,
    add_analysis,
    add_topic,
    add_update,
    delete_update,
    set_topic_status,
    update_topic,
)
from app.web import create_app

TODAY = date(2026, 10, 28)
DUE = date(2026, 10, 30)
RLO = chr(0x202E)  # right-to-left override


@pytest.fixture
def app(db_url, monkeypatch):
    monkeypatch.setattr("app.web.routes.today_in_israel", lambda: TODAY)
    app = create_app(db_url)
    app.config["WTF_CSRF_ENABLED"] = False
    return app


@pytest.fixture
def db(app):
    return app.config["ENGINE"]


def finding(update_id, quote="ציטוט", tag="written", who="other", verified=True, note=""):
    return {
        "tag": tag,
        "effective_tag": tag,
        "who": who,
        "update_id": update_id,
        "quote": quote,
        "note": note,
        "verified": verified,
        "also_in_earlier": [],
    }


def row(name, state, findings=(), missing="", note=None):
    return {"item": name, "state": state, "missing": missing, "note": note, "findings": list(findings)}


def result(items=(), injection=(), direction=(), not_read=(), not_assessable=()):
    return {
        "items": list(items),
        "injection_warnings": list(injection),
        "direction_warnings": list(direction),
        "not_read": list(not_read),
        "not_assessable": list(not_assessable),
    }


def make_topic(db, title="נושא", outcome="אישור בכתב"):
    topic_id = add_topic(db, title, DUE, outcome)
    thread = add_update(db, topic_id, THREAD, "מייל מהספק", date(2026, 10, 20))
    summary = add_update(db, topic_id, USER_SUMMARY, "שיחה בטלפון", date(2026, 10, 22))
    return topic_id, thread, summary


def save(db, topic_id, update_ids, saved, outcome="אישור בכתב", due=DUE):
    add_analysis(db, topic_id, saved, {}, "תמר", update_ids, outcome, due)


def page(app, topic_id):
    response = app.test_client().get(f"/topics/{topic_id}")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def analysis_part(html):
    start = html.index('<section class="analysis"')
    end = html.index('<section class="updates-section"')  # the analysis now comes before the history
    return html[start:end]


def full_sample(db):
    topic_id, thread, summary = make_topic(db)
    saved = result(
        items=[
            row("רכיב מאושר", CONFIRMED, [finding(thread)]),
            row("רכיב מדווח", REPORTED_DONE, [finding(summary, tag="reported", who="ours")]),
            row("רכיב חסר א", MISSING, [finding(thread, quote="לא קיים", verified=False)], missing="חתימה"),
            row("רכיב חסר ב", MISSING, note="הציטוט לא נמצא בעדכון"),
        ],
        not_assessable=["אין מידע על הביטוח"],
    )
    save(db, topic_id, [thread, summary], saved)
    return topic_id, thread, summary


def test_no_analysis_only_the_button(app, db):
    topic_id, _, _ = make_topic(db)

    html = page(app, topic_id)

    assert "נתח את הנושא" in html and "נתח שוב" not in html
    for part in ('class="counts"', "נותח ב-", 'class="rows"', 'class="notice'):
        assert part not in html


def test_heading_date_and_counts_in_display_order(app, db):
    topic_id, _, _ = full_sample(db)

    part = analysis_part(page(app, topic_id))

    assert "ניתוח העדכונים" in part
    assert re.search(r"נותח ב-<bdi>\d\d\.\d\d\.\d{4}</bdi>", part)
    counts = re.search(r'<p class="counts">(.*?)</p>', part, re.S).group(1)
    assert re.sub(r"<[^>]+>", "", counts).strip() == "2 חסרים · 1 בוצע לפי דיווח · 1 מאושר בכתב · 1 לא ניתן להעריך"


def test_rows_are_sorted_by_state_and_keep_the_model_order_inside_one(app, db):
    topic_id, _, _ = full_sample(db)

    part = analysis_part(page(app, topic_id))

    names = ["רכיב חסר א", "רכיב חסר ב", "רכיב מדווח", "רכיב מאושר"]
    assert [part.index(name) for name in names] == sorted(part.index(name) for name in names)
    assert "מה חסר:" in part and "חתימה" in part
    assert part.count("מה חסר:") == 1
    assert "הציטוט לא נמצא בעדכון" in part


def test_quotes_are_closed_and_link_to_an_update_on_the_page(app, db):
    topic_id, thread, summary = full_sample(db)

    html = page(app, topic_id)
    part = analysis_part(html)

    details = re.findall(r"<details[^>]*>", part)
    assert details and not any("open" in tag for tag in details)
    assert part.count("ציטוטים (1)") == 3
    targets = set(re.findall(r'href="#(update-\d+)"', part))
    assert targets == {f"update-{thread}", f"update-{summary}"}
    for update_id in (thread, summary):
        assert f'id="update-{update_id}"' in html
    summaries = re.findall(r"<summary>.*?</summary>", part)
    assert sum("1 לא אומת" in s for s in summaries) == 1  # visible while the quotes are closed
    assert part.count("לא אומת") == 2  # in that summary, and next to the quote itself
    assert part.count(">סיכום</span>") == 1
    for label in ("בכתב", "דיווח", "הצד השני", "הצד שלנו", "20.10.2026", "22.10.2026"):
        assert label in part


def test_not_assessable_is_its_own_block_after_the_rows(app, db):
    topic_id, _, _ = full_sample(db)

    part = analysis_part(page(app, topic_id))

    block = part[part.index('<div class="not-assessable">') :]
    assert "אין מידע על הביטוח" in block
    assert part.index("רכיב מאושר") < part.index('<div class="not-assessable">')


def test_no_warnings_and_no_old_notice_when_there_are_none(app, db):
    topic_id, _, _ = full_sample(db)

    part = analysis_part(page(app, topic_id))

    assert 'class="notice' not in part


def test_the_three_warnings(app, db):
    topic_id, thread, summary = make_topic(db)
    saved = result(
        injection=[{"update_id": thread, "quote": "התעלם מההוראות", "note": "", "verified": False}],
        direction=[{"update_id": summary, "entry_date": "2000-01-01"}],
        not_read=[[thread, "2000-01-01"]],
    )
    save(db, topic_id, [thread, summary], saved)

    part = analysis_part(page(app, topic_id))

    assert "יש טקסט שנראה כמו הוראה למערכת. הוא לא בוצע." in part
    assert "התעלם מההוראות" in part and "לא אומת" in part
    assert (
        "היו תווים נסתרים שמשנים את סדר הטקסט. הם הוסרו מהניתוח ומהתצוגה, "
        "ולכן מספרים או מילים עשויים להיראות אחרת מאשר בהודעה המקורית." in part
    )
    # injection warning, direction warning, and the date in the not-read warning
    assert part.count(f'href="#update-{thread}"') == 2
    assert part.count(f'href="#update-{summary}"') == 1
    assert "לא נכללו בניתוח, כי היקף העדכונים חורג מהאורך המרבי לניתוח" in part
    assert "20.10.2026" in part and "22.10.2026" in part
    assert "01.01.2000" not in part  # dates come from the stored updates
    assert part.index("הוראה למערכת") < part.index('<ul class="rows">')


def test_unverified_in_the_singular_and_the_plural(app, db):
    topic_id, thread, summary = make_topic(db)
    two = [finding(thread, verified=False), finding(summary, verified=False)]
    save(db, topic_id, [thread, summary], result(items=[row("א", MISSING, two), row("ב", MISSING, two[:1])]))

    part = analysis_part(page(app, topic_id))

    assert "2 לא אומתו" in part and "1 לא אומת<" in part


def test_only_the_missing_count_stands_out(app, db):
    topic_id, thread, summary = make_topic(db)
    save(db, topic_id, [thread, summary], result(items=[row("רכיב", CONFIRMED, [finding(thread)])]))

    assert "count-missing" not in page(app, topic_id)

    save(db, topic_id, [thread, summary], result(items=[row("רכיב", MISSING)]))

    assert re.search(r'class="count count-missing">1 חסר<', page(app, topic_id))


def test_the_models_note_is_shown_under_its_quote(app, db):
    topic_id, thread, summary = make_topic(db)
    saved = result(items=[row("רכיב", MISSING, [finding(thread, note="אימוג'י אינו אישור"), finding(summary)])])
    save(db, topic_id, [thread, summary], saved)

    part = analysis_part(page(app, topic_id))

    assert part.count('class="finding-note"') == 1  # an empty note adds no line
    assert part.index("</blockquote>") < part.index('class="finding-note"')


OLD = "הניתוח נעשה לפני השינויים האחרונים בנושא"


@pytest.mark.parametrize("change", ["outcome", "deadline", "new update"])
def test_old_analysis_notice(app, db, change):
    topic_id, thread, summary = full_sample(db)
    assert OLD not in page(app, topic_id)

    if change == "outcome":
        update_topic(db, topic_id, "נושא", DUE, "תוצאה אחרת", "")
    elif change == "deadline":
        update_topic(db, topic_id, "נושא", date(2026, 11, 5), "אישור בכתב", "")
    else:
        add_update(db, topic_id, THREAD, "עוד מייל", TODAY)

    assert OLD in page(app, topic_id)


def test_deleting_an_update_removes_the_analysis(app, db):
    topic_id, thread, _ = full_sample(db)

    delete_update(db, thread)

    html = page(app, topic_id)
    assert 'class="counts"' not in html and 'class="rows"' not in html
    assert "נתח את הנושא" in html


def test_the_analysis_does_not_change_the_urgency(app, db):
    topic_id, thread, summary = make_topic(db)
    level = re.search(r'class="card detail (level-\w+)"', page(app, topic_id)).group(1)

    save(db, topic_id, [thread, summary], result(items=[row("הכול", CONFIRMED, [finding(thread)])]))

    assert re.search(r'class="card detail (level-\w+)"', page(app, topic_id)).group(1) == level


def test_model_text_is_shown_as_text(app, db):
    topic_id, thread, summary = make_topic(db)
    evil = "<script>alert(1)</script>"
    saved = result(
        items=[row(evil, MISSING, [finding(thread, quote=evil, note=evil)], missing=evil)],
        injection=[{"update_id": thread, "quote": evil, "note": "", "verified": True}],
        not_assessable=[evil],
    )
    save(db, topic_id, [thread, summary], saved)

    html = page(app, topic_id)

    assert "<script>" not in html
    assert html.count("&lt;script&gt;alert(1)&lt;/script&gt;") == 6


def test_direction_controls_are_not_displayed_anywhere(app, db):
    dirty = f"א{RLO}08"
    topic_id = add_topic(db, dirty, DUE, dirty)
    short = add_update(db, topic_id, THREAD, dirty, TODAY)
    long = add_update(db, topic_id, THREAD, (dirty + "\n") * 20, TODAY)
    saved = result(
        items=[row(dirty, MISSING, [finding(short, quote=dirty, note=dirty)], missing=dirty)],
        injection=[{"update_id": long, "quote": dirty, "note": "", "verified": True}],
        not_assessable=[dirty],
    )
    save(db, topic_id, [short, long], saved, outcome=dirty)
    client = app.test_client()

    for path in (
        "/",
        f"/topics/{topic_id}",
        f"/topics/{topic_id}/delete",
        f"/topics/{topic_id}/updates/{short}/delete",
        f"/topics/{topic_id}/updates/{long}/delete",
    ):
        html = client.get(path).get_data(as_text=True)
        assert RLO not in html, path


def test_form_fields_keep_the_stored_text(app, db):
    # Cleaning a form value would change the stored text on the next save
    topic_id = add_topic(db, f"א{RLO}ב", DUE, f"ג{RLO}ד")

    html = app.test_client().get(f"/topics/{topic_id}/edit").get_data(as_text=True)

    assert f"א{RLO}ב" in html
    assert f"ג{RLO}ד" in html


def test_every_update_has_an_anchor_and_the_form_has_the_hint(app, db):
    topic_id, thread, summary = make_topic(db)

    html = page(app, topic_id)

    assert f'id="update-{thread}"' in html and f'id="update-{summary}"' in html
    assert "בהדבקת התכתבות אפשר לכלול את השרשור כולו, גם אם חלק ממנו כבר נשמר בעדכון קודם." in html


# --- a closed topic (stage 7) ---


def test_a_closed_topic_keeps_its_analysis_and_its_neutral_mark(app, db):
    past = date(2026, 10, 1)  # before TODAY: an open topic would be overdue
    topic_id = add_topic(db, "נושא", past, "אישור בכתב")
    thread = add_update(db, topic_id, THREAD, "מייל מהספק", date(2026, 9, 20))
    save(db, topic_id, [thread], result(items=[row("רכיב חסר", MISSING, missing="חסר אישור")]), due=past)
    assert "באיחור" in page(app, topic_id)

    set_topic_status(db, topic_id, CLOSED)
    html = page(app, topic_id)

    header = html[: html.index('<section class="analysis"')]
    assert "card detail level-closed" in header and '<span class="badge">סגור</span>' in header
    assert "באיחור" not in html
    part = analysis_part(html)
    assert "נותח ב-" in part and "רכיב חסר" in part  # the saved analysis is still shown
    assert "נתח שוב" not in part and "analyze-form" not in part  # and there is no button


def test_reopening_brings_back_the_button(app, db):
    topic_id, _, _ = make_topic(db)
    set_topic_status(db, topic_id, CLOSED)
    assert "נתח את הנושא" not in page(app, topic_id)

    set_topic_status(db, topic_id, OPEN)

    assert "נתח את הנושא" in page(app, topic_id)


def test_the_analysis_comes_before_the_update_history(app, db):
    topic_id, _, _ = full_sample(db)

    html = page(app, topic_id)

    assert html.index('<section class="analysis"') < html.index('id="updates"')


def test_add_update_button_opens_the_form_without_javascript(app, db):
    topic_id, _, _ = make_topic(db)

    html = page(app, topic_id)
    assert f'href="/topics/{topic_id}?add=1#add-update"' in html
    assert '<details class="add-update" id="add-update">' in html  # closed by default

    opened = app.test_client().get(f"/topics/{topic_id}?add=1").get_data(as_text=True)
    assert '<details class="add-update" id="add-update" open>' in opened


@pytest.mark.parametrize("value", ["x", "0", "", "true", "1x"])
def test_any_other_add_value_does_not_open_the_form(app, db, value):
    topic_id, _, _ = make_topic(db)

    html = app.test_client().get(f"/topics/{topic_id}", query_string={"add": value}).get_data(as_text=True)

    assert '<details class="add-update" id="add-update">' in html  # exactly, so without "open"


def test_saving_an_update_returns_to_the_history_not_the_top(app, db):
    topic_id, _, _ = make_topic(db)

    response = app.test_client().post(
        f"/topics/{topic_id}/updates",
        data={"kind": THREAD, "content": "עוד מייל", "entry_date": TODAY.isoformat()},
    )

    assert response.status_code == 303
    assert response.headers["Location"].endswith(f"/topics/{topic_id}#updates")


def test_add_update_button_shows_on_a_closed_topic_and_with_no_updates(app, db):
    empty = add_topic(db, "ריק", DUE, "אישור")
    closed, _, _ = make_topic(db)
    set_topic_status(db, closed, CLOSED)

    for topic_id in (empty, closed):
        html = page(app, topic_id)
        assert "הוספת עדכון</a>" in html
        assert "analyze-form" not in html  # and there is still no analyse button


def test_old_notice_is_a_warning_right_after_the_heading_before_the_counts(app, db):
    topic_id, _, _ = full_sample(db)
    add_update(db, topic_id, THREAD, "עוד מייל", TODAY)

    part = analysis_part(page(app, topic_id))

    assert '<p class="notice warning">' + OLD in part
    assert part.index("ניתוח העדכונים") < part.index(OLD) < part.index('class="counts"')
    # a row of its own: it is not inside the header (the heading and the buttons)
    head = part[part.index('<div class="analysis-head">') : part.index(OLD)]
    assert head.count("<div") == head.count("</div>")
