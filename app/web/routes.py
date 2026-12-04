import os
import threading
from datetime import date
from types import SimpleNamespace

import anthropic
from flask import Blueprint, abort, current_app, redirect, render_template, request, url_for
from flask_wtf.csrf import CSRFError

from app.core.analysis import MAX_CHARS, MISSING, STATE_LABELS, AnalysisError, analyze
from app.core.analysis_view import (
    COUNT_LABELS,
    TAG_LABELS,
    WHO_LABELS,
    is_stale,
    json_safe,
    sort_rows,
    state_counts,
)
from app.core.deadlines import (
    CLOSED,
    CLOSED_LEVEL,
    LEVEL_LABELS,
    OPEN,
    TODAY,
    TOMORROW,
    days_remaining,
    days_text,
    display_level,
    israel_date,
    today_in_israel,
)
from app.core.updates import excerpt
from app.storage.repository import (
    MAX_MILESTONE_LENGTH,
    MAX_OUTCOME_LENGTH,
    MAX_TITLE_LENGTH,
    MAX_UPDATE_LENGTHS,
    THREAD,
    USER_SUMMARY,
    add_topic,
    add_update,
    clean_topic_fields,
    clean_update_fields,
    delete_topic,
    delete_update,
    get_topic,
    get_update,
    latest_analysis,
    list_topics,
    list_updates,
    normalize_update_text,
    reserve_analysis_call,
    save_analysis_if_current,
    set_topic_status,
    update_topic,
)

bp = Blueprint("main", __name__)

# Here and not in the template: the templates are checked to contain no "http"
REPO_URL = "https://github.com/Maya-Klein/dependency-followup"
DATE_ERROR = "יש להזין תאריך תקין"
FIELD_ERRORS = {
    "title_blank": "יש להזין כותרת",
    "title_too_long": f"הכותרת ארוכה מדי (עד {MAX_TITLE_LENGTH} תווים)",
    "outcome_blank": "יש להזין תוצאה נדרשת",
    "outcome_too_long": f"התוצאה הנדרשת ארוכה מדי (עד {MAX_OUTCOME_LENGTH} תווים)",
    "milestone_too_long": f"השדה \"מה תלוי בנושא הזה\" ארוך מדי (עד {MAX_MILESTONE_LENGTH} תווים)",
}
EMPTY_FORM = {"title": "", "required_outcome": "", "milestone": "", "due": ""}
UPDATE_ERRORS = {
    "kind_invalid": "יש לבחור סוג עדכון",
    "content_blank": "יש להזין את תוכן העדכון",
}
FUTURE_DATE_ERROR = "אי אפשר להזין תאריך עתידי"
KIND_LABELS = {THREAD: "ציטוט מהתכתבות", USER_SUMMARY: "סיכום שיחה או פגישה"}
TOO_LONG_ERRORS = {
    THREAD: "השרשור ארוך מדי לשמירה: {length:,} תווים, והמותר הוא {limit:,}",
    USER_SUMMARY: (
        "הסיכום ארוך מדי: {length:,} תווים, והמותר הוא {limit:,}. "
        "אפשר לקצר אותו, או לחלק אותו לשני חלקים ולשמור כל חלק כעדכון נפרד"
    ),
}


# What the page says when an analysis did not happen. The address carries only the key; the text is
# looked up here, so nothing from the address is ever shown. Each message says what to do, and the
# previous analysis stays as it was.
ANALYSIS_ERRORS = {
    "not_configured": "הניתוח לא זמין כרגע באתר הזה.",
    "quota": "הגעתם למספר הניתוחים המרבי להיום. אפשר לנתח שוב מחר.",
    "refusal": "המודל לא ניתח את העדכונים האלה, ולכן לא נשמר ניתוח חדש.",
    "incomplete": "התשובה של המודל לא הייתה שלמה או תקינה, ולכן לא נשמרה. אפשר לנסות שוב.",
    "connection": "לא הצלחנו להתחבר לשירות הניתוח. אפשר לנסות שוב מאוחר יותר.",
    "deleted": "אחד העדכונים נמחק בזמן הניתוח, ולכן הניתוח לא נשמר. אפשר לנתח שוב.",
    "running": "ניתוח של הנושא הזה כבר רץ. אפשר לרענן את הדף בעוד רגע.",
    "closed": "הנושא סגור, ולכן אי אפשר לנתח אותו. אפשר לפתוח אותו מחדש ולנתח.",
}
# Statuses that retrying cannot fix, such as a request the API refuses or an account without credit
NOT_AVAILABLE_STATUSES = (400, 402)

# Topics whose analysis is running now. A second click on the same topic (a double click, a second tab)
# would be a second paid call. This is per process: it holds because the site runs one gunicorn worker.
_running = set()
_running_lock = threading.Lock()


def _claim(topic_id):
    with _running_lock:
        if topic_id in _running:
            return False
        _running.add(topic_id)
        return True


def _release(topic_id):
    with _running_lock:
        _running.discard(topic_id)
# One call per click, and shorter than gunicorn's 180 seconds, so the page is answered before the worker is cut
ANALYSIS_TIMEOUT_SECONDS = 150


def _engine():
    return current_app.config["ENGINE"]


def _client():
    """The API client, created the first time it is needed; None if there is no key.

    Tests put a fake in app.config["ANALYSIS_CLIENT"]. No retries: a retry would be a second paid call.
    """
    client = current_app.config.get("ANALYSIS_CLIENT")
    if client is None and os.environ.get("ANTHROPIC_API_KEY"):
        client = anthropic.Anthropic(timeout=ANALYSIS_TIMEOUT_SECONDS, max_retries=0)
        current_app.config["ANALYSIS_CLIENT"] = client
    return client


def _decorate(topic, today):
    days = days_remaining(topic["due_date"], today)
    level = display_level(days, topic["status"])
    return {
        **topic,
        "days_text": days_text(days),
        # display only: the badge already says "היום" / "מחר", and a closed topic has no countdown
        "show_days": level not in (TODAY, TOMORROW, CLOSED_LEVEL),
        "closed": topic["status"] == CLOSED,
        "level": level,
        "label": LEVEL_LABELS[level],
    }


def _topic_or_404(topic_id):
    topic = get_topic(_engine(), topic_id)
    if topic is None:
        abort(404)
    return topic


def _read_form():
    """Returns (form, due_date, error); error is a Hebrew message or None."""
    form = {
        "title": request.form.get("title", ""),
        "required_outcome": request.form.get("required_outcome", ""),
        "milestone": request.form.get("milestone", ""),
        "due": request.form.get("due_date", ""),
    }
    try:
        due_date = date.fromisoformat(form["due"])
    except ValueError:
        return form, None, DATE_ERROR
    try:
        clean_topic_fields(form["title"], form["required_outcome"], form["milestone"])
    except ValueError as exc:
        return form, None, FIELD_ERRORS[str(exc)]
    return form, due_date, None


def _render_index(status=200, error=None, form=EMPTY_FORM):
    today = today_in_israel()
    items = [_decorate(topic, today) for topic in list_topics(_engine())]
    html = render_template(
        "index.html",
        repo_url=REPO_URL,
        # open first, then the closed ones under their own heading; each part by due date
        open_items=[t for t in items if not t["closed"]],
        closed_items=[t for t in items if t["closed"]],
        error=error,
        form=form,
        max_title=MAX_TITLE_LENGTH,
        max_outcome=MAX_OUTCOME_LENGTH,
        max_milestone=MAX_MILESTONE_LENGTH,
    )
    return html, status


def _render_edit(topic, status=200, error=None, form=None):
    if form is None:
        form = {
            "title": topic["title"],
            "required_outcome": topic["required_outcome"],
            "milestone": topic["milestone"],
            "due": topic["due_date"].isoformat(),
        }
    html = render_template(
        "topic_edit.html",
        topic=topic,
        error=error,
        form=form,
        max_title=MAX_TITLE_LENGTH,
        max_outcome=MAX_OUTCOME_LENGTH,
        max_milestone=MAX_MILESTONE_LENGTH,
    )
    return html, status


def _update_form(today, kind="", content="", entry=None):
    return {"kind": kind, "content": content, "entry": today.isoformat() if entry is None else entry}


def _read_update_form(today):
    """Returns (form, cleaned kind, cleaned content, entry_date, error); error is a Hebrew message or None."""
    form = _update_form(
        today,
        request.form.get("kind", ""),
        request.form.get("content", ""),
        request.form.get("entry_date", ""),
    )
    try:
        entry_date = date.fromisoformat(form["entry"])
    except ValueError:
        return form, None, None, None, DATE_ERROR
    if entry_date > today:
        return form, None, None, None, FUTURE_DATE_ERROR
    try:
        kind, content = clean_update_fields(form["kind"], form["content"])
    except ValueError as exc:
        if str(exc) == "content_too_long":
            length = len(normalize_update_text(form["content"]))
            limit = MAX_UPDATE_LENGTHS[form["kind"]]
            return form, None, None, None, TOO_LONG_ERRORS[form["kind"]].format(length=length, limit=limit)
        return form, None, None, None, UPDATE_ERRORS[str(exc)]
    return form, kind, content, entry_date, None


def _analysis_view(topic, updates):
    """The latest saved analysis, ready for the template, or None. Dates come from the stored updates."""
    analysis = latest_analysis(_engine(), topic["id"])
    if analysis is None:
        return None
    result = analysis["result"]
    by_id = {u["id"]: u for u in updates}
    not_assessable = result["not_assessable"]
    # (number, label, emphasised): only the missing count stands out
    counts = [(n, COUNT_LABELS[state][n > 1], state == MISSING) for state, n in state_counts(result["items"])]
    if not_assessable:
        counts.append((len(not_assessable), "לא ניתן להעריך", False))
    return {
        "analysed_on": israel_date(analysis["created_at"]),
        "stale": is_stale(analysis, topic, by_id),
        "counts": counts,
        "rows": [
            # "source" and not "update": in a template, f.update would be the dict method
            {**row, "findings": [{**f, "source": by_id.get(f["update_id"])} for f in row["findings"]]}
            for row in sort_rows(result["items"])
        ],
        "not_assessable": not_assessable,
        "injection_warnings": [{**w, "source": by_id.get(w["update_id"])} for w in result["injection_warnings"]],
        "direction_updates": [by_id[w["update_id"]] for w in result["direction_warnings"] if w["update_id"] in by_id],
        "not_read": [by_id[update_id] for update_id, _ in result["not_read"] if update_id in by_id],
    }


def _render_detail(topic, status=200, error=None, form=None):
    today = today_in_israel()
    entries = [
        {**u, "excerpt": excerpt(u["content"]), "entered": israel_date(u["created_at"])}
        for u in list_updates(_engine(), topic["id"])
    ]
    html = render_template(
        "topic.html",
        topic=_decorate(topic, today),
        updates=entries,
        analysis=_analysis_view(topic, entries),
        analysis_error=ANALYSIS_ERRORS.get(request.args.get("analysis_error", "")),
        STATE_LABELS=STATE_LABELS,
        TAG_LABELS=TAG_LABELS,
        WHO_LABELS=WHO_LABELS,
        error=error,
        # ?add=1 renders the add-update form open (no JavaScript); the value is never echoed
        open_form=request.args.get("add") == "1",
        form=form or _update_form(today),
        today=today,
        THREAD=THREAD,
        USER_SUMMARY=USER_SUMMARY,
        KIND_LABELS=KIND_LABELS,
    )
    return html, status


def _update_or_404(topic_id, update_id):
    update = get_update(_engine(), update_id)
    if update is None or update["topic_id"] != topic_id:
        abort(404)
    return update


@bp.app_errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


@bp.app_errorhandler(413)
def too_large(_error):
    return render_template("too_large.html"), 413


@bp.app_errorhandler(CSRFError)
def csrf_failed(_error):
    return render_template("csrf_error.html"), 400


@bp.get("/")
def index():
    return _render_index()


@bp.get("/accessibility")
def accessibility():
    return render_template("accessibility.html", issues_url=f"{REPO_URL}/issues")


@bp.post("/")
def create():
    form, due_date, error = _read_form()
    if error:
        return _render_index(400, error, form)

    add_topic(_engine(), form["title"], due_date, form["required_outcome"], form["milestone"])
    return redirect(url_for("main.index"), code=303)


@bp.get("/topics/<int:topic_id>")
def detail(topic_id):
    return _render_detail(_topic_or_404(topic_id))


@bp.post("/topics/<int:topic_id>/updates")
def add_update_route(topic_id):
    topic = _topic_or_404(topic_id)
    form, kind, content, entry_date, error = _read_update_form(today_in_israel())
    if error:
        return _render_detail(topic, 400, error, form)

    add_update(_engine(), topic_id, kind, content, entry_date)
    # The history is below the analysis now, so land on it and not at the top of the page
    return redirect(url_for("main.detail", topic_id=topic_id, _anchor="updates"), code=303)


def _analysis_redirect(topic_id, error=None):
    args = {"analysis_error": error} if error else {}
    return redirect(url_for("main.detail", topic_id=topic_id, _anchor="analysis", **args), code=303)


def _log_failure(reason, meta=None, request_id=None, status=None):
    """Only the reason, the HTTP status, the request id and the token counts: never the text or the key."""
    meta = meta or {}
    current_app.logger.warning(
        "analysis failed: reason=%s status=%s request_id=%s input_tokens=%s output_tokens=%s",
        reason,
        status,
        request_id or meta.get("request_id"),
        meta.get("input_tokens"),
        meta.get("output_tokens"),
    )


@bp.post("/topics/<int:topic_id>/analyze")
def analyze_route(topic_id):
    topic = _topic_or_404(topic_id)
    # Before anything else: a closed topic is never sent and never uses the quota
    if topic["status"] == CLOSED:
        return _analysis_redirect(topic_id, "closed")
    stored = list_updates(_engine(), topic_id)
    if not stored:
        return _analysis_redirect(topic_id)

    client = _client()
    if not current_app.config["OUR_SIDE"] or client is None:
        return _analysis_redirect(topic_id, "not_configured")
    if not _claim(topic_id):
        return _analysis_redirect(topic_id, "running")
    try:
        return _analyze_and_save(topic, stored, client)
    finally:
        _release(topic_id)


def _analyze_and_save(topic, stored, client):
    topic_id, config = topic["id"], current_app.config
    # The call is recorded before it is sent: a call that fails still costs money
    today = today_in_israel()
    if not reserve_analysis_call(_engine(), topic_id, today, config["ANALYSIS_DAILY_LIMIT"]):
        return _analysis_redirect(topic_id, "quota")

    records = [SimpleNamespace(id=u["id"], entry_date=u["entry_date"], kind=u["kind"], content=u["content"]) for u in stored]
    try:
        result = analyze(
            client, topic["required_outcome"], topic["due_date"], records,
            today=today, our_side=config["OUR_SIDE"], max_chars=MAX_CHARS,
        )
    except AnalysisError as error:
        _log_failure(error.reason, error.meta)
        return _analysis_redirect(topic_id, "refusal" if error.reason == "refusal" else "incomplete")
    except anthropic.APIError as error:
        status = getattr(error, "status_code", None)
        _log_failure(type(error).__name__, request_id=getattr(error, "request_id", None), status=status)
        # Retrying cannot fix a refused request, a bad key or an account without credit, and each try uses the quota
        if isinstance(error, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)) or (
            status in NOT_AVAILABLE_STATUSES
        ):
            return _analysis_redirect(topic_id, "not_configured")
        return _analysis_redirect(topic_id, "connection")
    except ValueError:
        _log_failure("invalid_input")
        return _analysis_redirect(topic_id, "incomplete")

    result = json_safe(result)
    meta = result.pop("meta")
    saved = save_analysis_if_current(
        _engine(), topic_id, result, meta, ", ".join(config["OUR_SIDE"]),
        [u["id"] for u in stored], topic["required_outcome"], topic["due_date"],
    )
    if saved:
        # Like the failure line: numbers and the request id only, never the text or the key
        current_app.logger.info(
            "analysis saved: seconds=%s input_tokens=%s output_tokens=%s request_id=%s",
            meta.get("seconds"),
            meta.get("input_tokens"),
            meta.get("output_tokens"),
            meta.get("request_id"),
        )
    return _analysis_redirect(topic_id, None if saved else "deleted")


@bp.get("/topics/<int:topic_id>/updates/<int:update_id>/delete")
def delete_update_confirm(topic_id, update_id):
    topic = _topic_or_404(topic_id)
    update = _update_or_404(topic_id, update_id)
    return render_template(
        "update_delete.html",
        topic=topic,
        update=update,
        excerpt=excerpt(update["content"]),
        kind_label=KIND_LABELS[update["kind"]],
        THREAD=THREAD,
    )


@bp.post("/topics/<int:topic_id>/updates/<int:update_id>/delete")
def delete_update_route(topic_id, update_id):
    _topic_or_404(topic_id)
    _update_or_404(topic_id, update_id)
    delete_update(_engine(), update_id)
    return redirect(url_for("main.detail", topic_id=topic_id), code=303)


@bp.get("/topics/<int:topic_id>/edit")
def edit_form(topic_id):
    return _render_edit(_topic_or_404(topic_id))


@bp.post("/topics/<int:topic_id>/edit")
def edit(topic_id):
    topic = _topic_or_404(topic_id)
    form, due_date, error = _read_form()
    if error:
        return _render_edit(topic, 400, error, form)

    update_topic(_engine(), topic_id, form["title"], due_date, form["required_outcome"], form["milestone"])
    return redirect(url_for("main.detail", topic_id=topic_id), code=303)


def _set_status(topic_id, status):
    """POST only, behind CSRF like every form; no confirmation page, since it can be undone with one click."""
    if not set_topic_status(_engine(), topic_id, status):
        abort(404)
    return redirect(url_for("main.detail", topic_id=topic_id), code=303)


@bp.post("/topics/<int:topic_id>/close")
def close(topic_id):
    return _set_status(topic_id, CLOSED)


@bp.post("/topics/<int:topic_id>/reopen")
def reopen(topic_id):
    return _set_status(topic_id, OPEN)


@bp.get("/topics/<int:topic_id>/delete")
def delete_confirm(topic_id):
    return render_template("topic_delete.html", topic=_topic_or_404(topic_id))


@bp.post("/topics/<int:topic_id>/delete")
def delete(topic_id):
    if not delete_topic(_engine(), topic_id):
        abort(404)
    return redirect(url_for("main.index"), code=303)
