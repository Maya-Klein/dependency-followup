"""The "נתח" button: POST /topics/<id>/analyze with a fake client. No call to the API anywhere."""
import json
import logging
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2 as httpx  # anthropic 2.6.0 builds its errors from httpx2, which it installs
import pytest
from sqlalchemy import func, select

from app.storage.db import analysis_calls
from app.core.deadlines import CLOSED
from app.storage.repository import (
    THREAD,
    add_analysis,
    add_topic,
    add_update,
    delete_update,
    latest_analysis,
    list_updates,
    set_topic_status,
)
from app.web import create_app
from app.web import routes

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 2)
DUE = date(2026, 12, 20)
CONTENT = "שלום תמר, האישור נשלח בכתב אתמול."
QUOTE = "האישור נשלח בכתב"
RLO = chr(0x202E)  # right-to-left override: gives the analysis a direction warning with a date


def reply(update_id):
    return {
        "items": [
            {
                "item": "אישור",
                "state": "confirmed_in_writing",
                "missing": "",
                "findings": [{"tag": "written", "who": "other", "update_id": update_id, "quote": QUOTE, "note": ""}],
            }
        ],
        "injection_warnings": [],
        "not_assessable": [],
    }


class FakeClient:
    """Stands in for anthropic.Anthropic: records the requests, returns a canned reply or raises."""

    def __init__(self, data=None, *, text=None, stop_reason="end_turn", error=None, before=None):
        body = text if text is not None else json.dumps(data, ensure_ascii=False)
        self.response = SimpleNamespace(
            stop_reason=stop_reason,
            stop_details=None,
            content=[SimpleNamespace(type="text", text=body)],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=800),
            _request_id="req_test",
        )
        self.error, self.before, self.calls = error, before, []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.before:
            self.before()
        if self.error:
            raise self.error
        return self.response


@pytest.fixture
def make_app(db_url, monkeypatch):
    def make(limit="10", our_side="תמר, אורי שגב"):
        monkeypatch.setenv("ANALYSIS_DAILY_LIMIT", limit)
        monkeypatch.setenv("OUR_SIDE", our_side)
        monkeypatch.setattr("app.web.routes.today_in_israel", lambda: TODAY)
        app = create_app(db_url)
        app.config["WTF_CSRF_ENABLED"] = False
        return app

    return make


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def db(app):
    return app.config["ENGINE"]


@pytest.fixture
def topic(db):
    topic_id = add_topic(db, "נושא", DUE, "אישור בכתב")
    update_id = add_update(db, topic_id, THREAD, CONTENT, date(2026, 12, 1))
    return SimpleNamespace(id=topic_id, update_id=update_id)


def use(app, client):
    app.config["ANALYSIS_CLIENT"] = client
    return client


def calls_recorded(db):
    with db.connect() as conn:
        return conn.execute(select(func.count()).select_from(analysis_calls)).scalar_one()


def click(app, topic_id):
    return app.test_client().post(f"/topics/{topic_id}/analyze")


def follow(app, response):
    assert response.status_code == 303
    return app.test_client().get(response.headers["Location"]).get_data(as_text=True)


def connection_error():
    return anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


def status_error(cls, status):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("api said no", response=httpx.Response(status, request=request), body=None)


def auth_error():
    return status_error(anthropic.AuthenticationError, 401)


# --- success ---


def test_success_saves_and_shows_the_analysis(app, db, topic):
    client = use(app, FakeClient(reply(topic.update_id)))

    response = click(app, topic.id)

    assert response.headers["Location"] == f"/topics/{topic.id}#analysis"
    assert len(client.calls) == 1
    saved = latest_analysis(db, topic.id)
    assert saved["update_ids"] == [topic.update_id]
    assert saved["our_side"] == "תמר, אורי שגב"
    assert saved["meta"]["input_tokens"] == 1200 and "meta" not in saved["result"]
    html = follow(app, response)
    assert "נתח שוב" in html and "נותח ב-" in html and "אישור" in html
    assert "הניתוח נעשה לפני השינויים" not in html
    assert 'role="alert"' not in html
    assert calls_recorded(db) == 1


def test_dates_in_the_result_are_stored_as_text(app, db):
    topic_id = add_topic(db, "נושא", DUE, "אישור בכתב")
    update_id = add_update(db, topic_id, THREAD, f"{RLO}{CONTENT}", date(2026, 12, 1))
    use(app, FakeClient(reply(update_id)))

    click(app, topic_id)

    saved = latest_analysis(db, topic_id)["result"]
    assert saved["direction_warnings"] == [{"update_id": update_id, "entry_date": "2026-12-01"}]
    assert saved["not_read"] == []


def test_the_analysis_does_not_change_the_urgency(app, db, topic):
    use(app, FakeClient(reply(topic.update_id)))
    client = app.test_client()
    before = client.get(f"/topics/{topic.id}").get_data(as_text=True)

    click(app, topic.id)

    after = client.get(f"/topics/{topic.id}").get_data(as_text=True)
    level = lambda html: html.split('class="card detail ')[1].split('"')[0]  # noqa: E731
    assert level(before) == level(after)


def test_the_request_is_the_frozen_analysis_with_our_side(app, topic):
    client = use(app, FakeClient(reply(topic.update_id)))

    click(app, topic.id)

    call = client.calls[0]
    assert "Our side is: תמר, אורי שגב." in call["system"]
    assert CONTENT in call["messages"][0]["content"]


# --- the page ---


def test_the_button_and_the_form(app, topic):
    html = app.test_client().get(f"/topics/{topic.id}").get_data(as_text=True)

    assert f'action="/topics/{topic.id}/analyze"' in html
    assert "נתח את הנושא" in html
    assert 'name="csrf_token"' in html
    assert '<script src="/static/analyze.js" defer></script>' in html
    # An empty live region that the script fills, so a screen reader announces the waiting
    assert '<p class="sr-only" id="analyze-status" role="status" aria-live="polite"></p>' in html
    script = (ROOT / "app" / "web" / "static" / "analyze.js").read_text(encoding="utf-8")
    assert 'form.querySelector("#analyze-status")' in script and "status.textContent" in script


def test_no_updates_no_button_and_no_call(app, db):
    topic_id = add_topic(db, "ריק", DUE, "אישור")
    client = use(app, FakeClient(reply(1)))

    html = app.test_client().get(f"/topics/{topic_id}").get_data(as_text=True)
    response = click(app, topic_id)

    assert "אין עדכונים לנתח" in html and "analyze-form" not in html
    assert response.headers["Location"] == f"/topics/{topic_id}#analysis"
    assert client.calls == [] and calls_recorded(db) == 0


def test_csrf_is_required(db_url, monkeypatch):
    monkeypatch.setenv("OUR_SIDE", "תמר")
    app = create_app(db_url)  # CSRF on
    topic_id = add_topic(app.config["ENGINE"], "נושא", DUE, "אישור")
    add_update(app.config["ENGINE"], topic_id, THREAD, CONTENT, TODAY)
    client = use(app, FakeClient(reply(1)))

    assert click(app, topic_id).status_code == 400
    assert client.calls == []


def test_unknown_topic_is_404(app):
    assert click(app, 999999).status_code == 404


def test_only_known_codes_are_shown(app, topic):
    html = app.test_client().get(f"/topics/{topic.id}?analysis_error=<script>x</script>").get_data(as_text=True)

    assert "<script>x" not in html and "&lt;script" not in html
    assert 'role="alert"' not in html


# --- failures: a message, no new analysis, the old one stays, and the call still counts ---

FAILURES = [
    (dict(stop_reason="refusal"), "המודל לא ניתח את העדכונים האלה"),
    (dict(stop_reason="max_tokens", text="{}"), "התשובה של המודל לא הייתה שלמה או תקינה"),
    (dict(text="not json"), "התשובה של המודל לא הייתה שלמה או תקינה"),
    (dict(error=connection_error()), "לא הצלחנו להתחבר לשירות הניתוח"),
    (dict(error=auth_error()), "הניתוח לא זמין כרגע באתר הזה"),
    # Retrying cannot fix these (for example "credit balance too low" is a 400), and each try uses the quota
    (dict(error=status_error(anthropic.BadRequestError, 400)), "הניתוח לא זמין כרגע באתר הזה"),
    (dict(error=status_error(anthropic.APIStatusError, 402)), "הניתוח לא זמין כרגע באתר הזה"),
    (dict(error=status_error(anthropic.RateLimitError, 429)), "לא הצלחנו להתחבר לשירות הניתוח"),
    (dict(error=status_error(anthropic.InternalServerError, 500)), "לא הצלחנו להתחבר לשירות הניתוח"),
]
FAILURE_IDS = ["refusal", "max_tokens", "bad_json", "connection", "auth", "400", "402", "429", "500"]


@pytest.mark.parametrize("fake, message", FAILURES, ids=FAILURE_IDS)
def test_failure_shows_a_message_and_keeps_the_old_analysis(app, db, topic, fake, message, caplog):
    empty = {"items": [], "injection_warnings": [], "not_assessable": [], "not_read": [], "direction_warnings": []}
    old = add_analysis(db, topic.id, empty, {}, "תמר", [topic.update_id], "אישור בכתב", DUE)
    use(app, FakeClient(**fake))

    with caplog.at_level(logging.WARNING):
        html = follow(app, click(app, topic.id))

    assert message in html and 'role="alert"' in html
    assert latest_analysis(db, topic.id)["id"] == old
    assert calls_recorded(db) == 1
    assert "analysis failed" in caplog.text
    assert CONTENT not in caplog.text and "שלום תמר" not in caplog.text


def test_the_log_has_the_reason_the_request_id_and_the_tokens_only(app, topic, caplog):
    use(app, FakeClient(stop_reason="max_tokens", text="{}"))

    with caplog.at_level(logging.WARNING):
        click(app, topic.id)

    assert "reason=max_tokens status=None request_id=req_test input_tokens=1200 output_tokens=800" in caplog.text


def test_a_saved_analysis_is_logged_with_numbers_only(app, topic, caplog):
    use(app, FakeClient(reply(topic.update_id)))

    with caplog.at_level(logging.INFO):
        click(app, topic.id)

    assert "analysis saved: seconds=" in caplog.text
    assert "input_tokens=1200 output_tokens=800 request_id=req_test" in caplog.text
    assert QUOTE not in caplog.text and CONTENT not in caplog.text


def test_a_failure_is_not_logged_as_saved(app, topic, caplog):
    use(app, FakeClient(stop_reason="max_tokens", text="{}"))

    with caplog.at_level(logging.INFO):
        click(app, topic.id)

    assert "analysis saved" not in caplog.text


def test_the_log_has_the_status_of_an_api_error(app, topic, caplog):
    use(app, FakeClient(error=status_error(anthropic.BadRequestError, 400)))

    with caplog.at_level(logging.WARNING):
        click(app, topic.id)

    assert "reason=BadRequestError status=400" in caplog.text
    assert "api said no" not in caplog.text  # the text of the error is not logged


def test_an_update_deleted_during_the_call_is_not_quoted(app, db, topic):
    extra = add_update(db, topic.id, THREAD, "עוד הודעה", date(2026, 12, 1))
    client = use(app, FakeClient(reply(topic.update_id), before=lambda: delete_update(db, extra)))

    html = follow(app, click(app, topic.id))

    assert len(client.calls) == 1
    assert "אחד העדכונים נמחק בזמן הניתוח" in html
    assert latest_analysis(db, topic.id) is None


def test_the_topic_deleted_during_the_call_saves_nothing_and_does_not_crash(app, db, topic):
    from app.storage.repository import delete_topic

    client = use(app, FakeClient(reply(topic.update_id), before=lambda: delete_topic(db, topic.id)))

    response = click(app, topic.id)

    assert response.status_code == 303 and len(client.calls) == 1
    assert latest_analysis(db, topic.id) is None
    assert app.test_client().get(response.headers["Location"]).status_code == 404  # the topic is gone


def test_an_update_added_during_the_call_makes_the_analysis_old(app, db, topic):
    use(app, FakeClient(reply(topic.update_id), before=lambda: add_update(db, topic.id, THREAD, "חדש", TODAY)))

    html = follow(app, click(app, topic.id))

    assert latest_analysis(db, topic.id)["update_ids"] == [topic.update_id]  # what it was run against
    assert "הניתוח נעשה לפני השינויים האחרונים בנושא" in html


# --- one analysis of a topic at a time ---


def test_a_second_click_while_one_runs_makes_no_second_call(app, db, topic):
    second = []
    client = use(app, FakeClient(reply(topic.update_id), before=lambda: second.append(click(app, topic.id))))

    click(app, topic.id)

    assert len(client.calls) == 1 and calls_recorded(db) == 1  # one paid call, one quota use
    assert second[0].headers["Location"].endswith("?analysis_error=running#analysis")
    assert "ניתוח של הנושא הזה כבר רץ" in follow(app, second[0])


def test_the_topic_is_free_again_after_a_failure_and_after_a_success(app, db, topic):
    use(app, FakeClient(error=connection_error()))
    click(app, topic.id)
    second = use(app, FakeClient(reply(topic.update_id)))

    click(app, topic.id)
    click(app, topic.id)

    assert len(second.calls) == 2
    assert calls_recorded(db) == 3


def test_a_different_topic_is_not_blocked(app, db, topic):
    other = add_topic(db, "אחר", DUE, "אישור בכתב")
    other_update = add_update(db, other, THREAD, CONTENT, date(2026, 12, 1))
    results = []
    client = use(app, FakeClient(reply(topic.update_id), before=lambda: None))

    def during():
        client.before = None
        client.response = FakeClient(reply(other_update)).response
        results.append(click(app, other))

    client.before = during
    click(app, topic.id)

    assert len(client.calls) == 2
    assert results[0].headers["Location"] == f"/topics/{other}#analysis"


# --- the quota ---


def test_the_quota_stops_the_next_call(make_app):
    app = make_app(limit="1")
    db = app.config["ENGINE"]
    topic_id = add_topic(db, "נושא", DUE, "אישור בכתב")
    update_id = add_update(db, topic_id, THREAD, CONTENT, date(2026, 12, 1))
    client = use(app, FakeClient(reply(update_id)))

    click(app, topic_id)
    html = follow(app, click(app, topic_id))

    assert len(client.calls) == 1
    assert "הגעתם למספר הניתוחים המרבי להיום" in html


def test_a_failed_call_uses_the_quota_too(make_app):
    app = make_app(limit="1")
    db = app.config["ENGINE"]
    topic_id = add_topic(db, "נושא", DUE, "אישור בכתב")
    add_update(db, topic_id, THREAD, CONTENT, date(2026, 12, 1))
    client = use(app, FakeClient(error=connection_error()))

    click(app, topic_id)
    follow(app, click(app, topic_id))

    assert len(client.calls) == 1


def test_the_call_is_recorded_before_it_is_sent(app, db, topic):
    seen = []
    use(app, FakeClient(reply(topic.update_id), before=lambda: seen.append(calls_recorded(db))))

    click(app, topic.id)

    assert seen == [1]


def test_a_quota_of_zero_blocks_every_call(make_app):
    app = make_app(limit="0")
    db = app.config["ENGINE"]
    topic_id = add_topic(db, "נושא", DUE, "אישור בכתב")
    add_update(db, topic_id, THREAD, CONTENT, date(2026, 12, 1))
    client = use(app, FakeClient(reply(1)))

    follow(app, click(app, topic_id))

    assert client.calls == []


# --- not configured: no call and no quota used ---


def test_without_our_side_nothing_is_called(make_app):
    app = make_app(our_side="")
    db = app.config["ENGINE"]
    topic_id = add_topic(db, "נושא", DUE, "אישור בכתב")
    add_update(db, topic_id, THREAD, CONTENT, date(2026, 12, 1))
    client = use(app, FakeClient(reply(1)))

    html = follow(app, click(app, topic_id))

    assert "הניתוח לא זמין כרגע באתר הזה" in html
    assert client.calls == [] and calls_recorded(db) == 0


def test_without_a_key_nothing_is_called(app, db, topic, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    created = []
    monkeypatch.setattr(routes.anthropic, "Anthropic", lambda **kwargs: created.append(kwargs))

    html = follow(app, click(app, topic.id))

    assert "הניתוח לא זמין כרגע באתר הזה" in html
    assert created == [] and calls_recorded(db) == 0


def test_the_client_has_no_retries_and_is_created_once(app, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    created = []
    monkeypatch.setattr(routes.anthropic, "Anthropic", lambda **kwargs: created.append(kwargs) or "client")

    with app.app_context():
        assert routes._client() == "client"
        assert routes._client() == "client"

    assert created == [{"timeout": routes.ANALYSIS_TIMEOUT_SECONDS, "max_retries": 0}]


def test_the_client_timeout_is_under_the_one_gunicorn_has():
    start = json.loads((ROOT / "railpack.json").read_text(encoding="utf-8"))["deploy"]["startCommand"]
    gunicorn_timeout = int(re.search(r"--timeout (\d+)", start).group(1))

    assert routes.ANALYSIS_TIMEOUT_SECONDS < gunicorn_timeout
    assert "--workers 1" in start  # the one-at-a-time guard is per process


# --- settings ---


@pytest.mark.parametrize("text, expected", [(None, 10), ("", 10), ("  ", 10), ("3", 3), (" 0 ", 0)])
def test_daily_limit_setting(db_url, monkeypatch, text, expected):
    if text is None:
        monkeypatch.delenv("ANALYSIS_DAILY_LIMIT", raising=False)
    else:
        monkeypatch.setenv("ANALYSIS_DAILY_LIMIT", text)

    assert create_app(db_url).config["ANALYSIS_DAILY_LIMIT"] == expected


@pytest.mark.parametrize("text", ["abc", "-1", "2.5"])
def test_a_bad_daily_limit_stops_the_start(db_url, monkeypatch, text):
    monkeypatch.setenv("ANALYSIS_DAILY_LIMIT", text)

    with pytest.raises(RuntimeError, match="ANALYSIS_DAILY_LIMIT"):
        create_app(db_url)


def test_our_side_is_a_clean_list(db_url, monkeypatch):
    monkeypatch.setenv("OUR_SIDE", " תמר, אורי שגב ,,תמר, Tamar ")

    assert create_app(db_url).config["OUR_SIDE"] == ["תמר", "אורי שגב", "Tamar"]


# --- a closed topic (stage 7) ---


def test_a_closed_topic_is_never_sent_and_uses_no_quota(app, db, topic):
    client = use(app, FakeClient(reply(topic.update_id)))
    set_topic_status(db, topic.id, CLOSED)

    response = click(app, topic.id)

    assert response.headers["Location"] == f"/topics/{topic.id}?analysis_error=closed#analysis"
    assert client.calls == []
    assert calls_recorded(db) == 0
    assert latest_analysis(db, topic.id) is None
    html = follow(app, response)
    assert "הנושא סגור, ולכן אי אפשר לנתח אותו" in html
    assert "נתח את הנושא" not in html


def test_a_closed_topic_is_refused_even_without_a_client(make_app, db_url):
    app = make_app(our_side="")
    db = app.config["ENGINE"]
    topic_id = add_topic(db, "נושא", DUE, "אישור בכתב")
    add_update(db, topic_id, THREAD, CONTENT, date(2026, 12, 1))
    set_topic_status(db, topic_id, CLOSED)

    response = click(app, topic_id)

    assert "analysis_error=closed" in response.headers["Location"]
    assert calls_recorded(db) == 0
