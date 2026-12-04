"""The one date format, the LRM lines, the accessibility statement and the cheap fixes from the quick check."""
import re
from datetime import date

import pytest

from app.core.analysis import MISSING
from app.storage.repository import THREAD, add_analysis, add_topic, add_update
from app.web import clean_bidi, create_app

TODAY = date(2026, 3, 4)
DUE = date(2026, 3, 9)
ENTRY = date(2026, 3, 2)
LRM = chr(0x200E)  # left-to-right mark
RLM = chr(0x200F)  # right-to-left mark
RLO = chr(0x202E)  # right-to-left override


@pytest.fixture
def app(db_url, monkeypatch):
    monkeypatch.setattr("app.web.routes.today_in_israel", lambda: TODAY)
    app = create_app(db_url)
    app.config["WTF_CSRF_ENABLED"] = False
    return app


@pytest.fixture
def client(app):
    return app.test_client()


def make_topic(app, content="מייל מהספק"):
    engine = app.config["ENGINE"]
    topic_id = add_topic(engine, "נושא", DUE, "אישור בכתב")
    update_id = add_update(engine, topic_id, THREAD, content, ENTRY)
    return topic_id, update_id


def get(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_every_screen_shows_dates_with_dots(app, client):
    topic_id, update_id = make_topic(app)

    index = get(client, "/")
    detail = get(client, f"/topics/{topic_id}")
    confirm = get(client, f"/topics/{topic_id}/updates/{update_id}/delete")

    assert '<bdi class="due">09.03.2026</bdi>' in index
    assert '<bdi class="due">09.03.2026</bdi>' in detail
    assert '<bdi class="update-date">02.03.2026</bdi>' in detail
    assert "<bdi>02.03.2026</bdi>" in confirm
    for html in (index, detail, confirm):
        assert "09/03/2026" not in html and "02/03/2026" not in html


@pytest.mark.parametrize("mark", [LRM, LRM + LRM])
def test_lrm_at_the_start_of_each_line_is_dropped_for_display(mark):
    text = f"{mark}[23.11.2026, 14:05] אלון: שלום\n{mark}[23.11.2026, 14:06] אלון: תודה"

    assert clean_bidi(text) == "[23.11.2026, 14:05] אלון: שלום\n[23.11.2026, 14:06] אלון: תודה"


def test_a_hebrew_line_that_opens_with_rlm_and_a_latin_word_keeps_it_and_stays_right_to_left():
    text = f"{RLM}PDF נשלח לספק\n{RLM}PDF התקבל"

    assert clean_bidi(text) == text  # without the RLM, "P" would make each line left to right
    assert clean_bidi(f"{LRM}{RLM}PDF נשלח") == f"{RLM}PDF נשלח"


def test_an_english_line_and_a_mark_inside_a_line_are_left_alone():
    assert clean_bidi("Please confirm by Monday.\nThanks") == "Please confirm by Monday.\nThanks"
    assert clean_bidi(f"אישור{LRM} (v3)") == f"אישור{LRM} (v3)"


def test_a_mark_hidden_behind_a_reversing_character_is_dropped_too():
    assert clean_bidi(f"{RLO}{LRM}שלום") == "שלום"


def test_the_stored_text_keeps_the_marks_and_the_page_does_not_start_a_line_with_one(app, client):
    topic_id, update_id = make_topic(app, f"{LRM}שורה ראשונה\n{LRM}שורה שנייה")

    html = get(client, f"/topics/{topic_id}")

    assert "שורה ראשונה\nשורה שנייה" in html and LRM not in html


def test_the_statement_has_its_four_parts_and_a_way_to_report(client):
    html = get(client, "/accessibility")

    assert "<h1>הצהרת נגישות</h1>" in html
    for heading in ("אופן ההנגשה", "הפעלה במקלדת", "מה לא הונגש או לא נבדק", "יצירת קשר"):
        assert f"<h2>{heading}</h2>" in html
    assert 'href="https://github.com/Maya-Klein/dependency-followup/issues"' in html
    assert "אין כאן טענה לעמידה בתקן ישראלי 5568" in html
    not_done = html.split("<h2>מה לא הונגש או לא נבדק</h2>")[1].split("<h2>")[0]
    assert 'אחרי הקישור "הוספת עדכון" המיקוד לא עובר לטופס' in not_done
    assert "@" not in html  # no e-mail address on a public page


def test_every_page_links_to_the_statement(app, client):
    topic_id, update_id = make_topic(app)
    paths = (
        "/",
        "/accessibility",
        f"/topics/{topic_id}",
        f"/topics/{topic_id}/edit",
        f"/topics/{topic_id}/delete",
        f"/topics/{topic_id}/updates/{update_id}/delete",
        "/topics/999",
    )

    for path in paths:
        html = client.get(path).get_data(as_text=True)
        assert '<a href="/accessibility">הצהרת נגישות</a>' in html, path


def test_repeated_links_are_named_by_the_date_of_their_update(app, client):
    topic_id, update_id = make_topic(app)
    finding = {
        "tag": "written", "effective_tag": "written", "who": "other", "update_id": update_id,
        "quote": "מייל מהספק", "note": "", "verified": True, "also_in_earlier": [],
    }
    result = {
        "items": [{"item": "רכיב", "state": MISSING, "missing": "חתימה", "note": None, "findings": [finding]}],
        "injection_warnings": [{"update_id": update_id, "quote": "ציטוט", "verified": True}],
        "direction_warnings": [{"update_id": update_id}],
        "not_read": [],
        "not_assessable": [],
    }
    add_analysis(app.config["ENGINE"], topic_id, result, {}, "תמר", [update_id], "אישור בכתב", DUE)

    html = get(client, f"/topics/{topic_id}")

    assert re.search(r"נותח ב-<bdi>\d\d\.\d\d\.\d{4}</bdi>", html)
    assert re.search(r"הוזן ב-<bdi>\d\d\.\d\d\.\d{4}</bdi>", html)
    assert "בעדכון מ-<bdi>02.03.2026</bdi>" in html
    assert 'aria-label="מחיקה של העדכון מ-02.03.2026">מחיקה</a>' in html
    assert html.count('aria-label="לעדכון מ-02.03.2026">לעדכון</a>') == 3


def test_the_add_update_area_has_no_tabindex(app, client):
    """In Chrome, tabindex="-1" on <details> takes its summary out of the Tab order (found in the keyboard check)."""
    topic_id, _ = make_topic(app)

    html = get(client, f"/topics/{topic_id}?add=1")

    assert '<details class="add-update" id="add-update" open>' in html


def test_a_focused_radio_button_has_a_ring(client):
    css = get(client, "/static/style.css")

    assert ".radios input:focus-visible { outline: 2px solid var(--primary)" in css


def test_fields_and_columns_may_shrink_when_zoomed(client):
    css = get(client, "/static/style.css")

    assert "label > input, textarea { width: 100%; min-width: 0; }" in css
    assert ".layout, .lists, .updates-section, .add-update, form, label { grid-template-columns: minmax(0, 1fr); }" in css
    assert "@media (max-width: 240px)" in css
