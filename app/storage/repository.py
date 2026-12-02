from datetime import datetime, timezone

from sqlalchemy import delete, func, insert, literal, select, update

from app.core.deadlines import STATUSES
from app.storage.db import analyses, analysis_calls, topics, updates


MAX_TITLE_LENGTH = 200
MAX_OUTCOME_LENGTH = 2000
MAX_MILESTONE_LENGTH = 200

# By form, not by channel: pasted written text vs. the user's own words about something said aloud
THREAD = "thread"
USER_SUMMARY = "user_summary"
# The thread limit only guards against a huge paste; saving a whole thread matters more than keeping it short
MAX_UPDATE_LENGTHS = {THREAD: 200000, USER_SUMMARY: 5000}

# An id above this does not exist, and SQLite raises OverflowError instead of finding nothing
MAX_ID = 2**63 - 1


def clean_topic_fields(title, required_outcome, milestone=""):
    """Trim and validate; ValueError's message is the code of the first problem found.

    The milestone may be empty.
    """
    title = (title or "").strip()
    required_outcome = (required_outcome or "").strip()
    milestone = (milestone or "").strip()
    if not title:
        raise ValueError("title_blank")
    if len(title) > MAX_TITLE_LENGTH:
        raise ValueError("title_too_long")
    if not required_outcome:
        raise ValueError("outcome_blank")
    if len(required_outcome) > MAX_OUTCOME_LENGTH:
        raise ValueError("outcome_too_long")
    if len(milestone) > MAX_MILESTONE_LENGTH:
        raise ValueError("milestone_too_long")
    return title, required_outcome, milestone


def add_topic(engine, title, due_date, required_outcome, milestone=""):
    """A new topic is always open."""
    title, required_outcome, milestone = clean_topic_fields(title, required_outcome, milestone)
    with engine.begin() as conn:
        result = conn.execute(
            insert(topics).values(
                title=title,
                required_outcome=required_outcome,
                milestone=milestone,
                due_date=due_date,
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
    return result.inserted_primary_key[0]


def list_topics(engine):
    stmt = select(topics).order_by(topics.c.due_date, topics.c.id)
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(stmt).mappings()]


def get_topic(engine, topic_id):
    if topic_id > MAX_ID:
        return None
    with engine.connect() as conn:
        row = conn.execute(select(topics).where(topics.c.id == topic_id)).mappings().first()
    return dict(row) if row else None


def update_topic(engine, topic_id, title, due_date, required_outcome, milestone):
    """Returns False if the topic does not exist. The status is not changed here.

    milestone has no default, so a call that leaves it out fails instead of erasing it.
    """
    title, required_outcome, milestone = clean_topic_fields(title, required_outcome, milestone)
    with engine.begin() as conn:
        result = conn.execute(
            update(topics)
            .where(topics.c.id == topic_id)
            .values(title=title, required_outcome=required_outcome, milestone=milestone, due_date=due_date)
        )
    return result.rowcount > 0


def set_topic_status(engine, topic_id, status):
    """Close or reopen. Returns False if the topic does not exist; an unknown status raises ValueError."""
    if status not in STATUSES:
        raise ValueError("status_invalid")
    if topic_id > MAX_ID:
        return False
    with engine.begin() as conn:
        result = conn.execute(update(topics).where(topics.c.id == topic_id).values(status=status))
    return result.rowcount > 0


def delete_topic(engine, topic_id):
    """Returns False if the topic does not exist. Its updates are deleted with it (ON DELETE CASCADE)."""
    if topic_id > MAX_ID:
        return False
    with engine.begin() as conn:
        result = conn.execute(delete(topics).where(topics.c.id == topic_id))
    return result.rowcount > 0


def normalize_update_text(content):
    """Trim the ends and use \\n for line breaks; nothing else in the text is touched."""
    return (content or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def clean_update_fields(kind, content):
    """Normalise and validate; ValueError's message is the code of the first problem found."""
    if kind not in MAX_UPDATE_LENGTHS:
        raise ValueError("kind_invalid")
    content = normalize_update_text(content)
    if not content:
        raise ValueError("content_blank")
    if len(content) > MAX_UPDATE_LENGTHS[kind]:
        raise ValueError("content_too_long")
    return kind, content


def add_update(engine, topic_id, kind, content, entry_date):
    kind, content = clean_update_fields(kind, content)
    with engine.begin() as conn:
        result = conn.execute(
            insert(updates).values(
                topic_id=topic_id,
                kind=kind,
                content=content,
                entry_date=entry_date,
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
    return result.inserted_primary_key[0]


def list_updates(engine, topic_id):
    """Newest first: by entry date, then by the order they were added."""
    stmt = (
        select(updates)
        .where(updates.c.topic_id == topic_id)
        .order_by(updates.c.entry_date.desc(), updates.c.id.desc())
    )
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(stmt).mappings()]


def get_update(engine, update_id):
    if update_id > MAX_ID:
        return None
    with engine.connect() as conn:
        row = conn.execute(select(updates).where(updates.c.id == update_id)).mappings().first()
    return dict(row) if row else None


def delete_update(engine, update_id):
    """Only for an update entered by mistake; there is no edit. Returns False if it does not exist.

    All of the topic's analyses are deleted with it: they may quote the deleted text.
    """
    if update_id > MAX_ID:
        return False
    topic_of_update = select(updates.c.topic_id).where(updates.c.id == update_id).scalar_subquery()
    with engine.begin() as conn:
        conn.execute(delete(analyses).where(analyses.c.topic_id == topic_of_update))
        result = conn.execute(delete(updates).where(updates.c.id == update_id))
    return result.rowcount > 0


def add_analysis(engine, topic_id, result, meta, our_side, update_ids, required_outcome, due_date):
    """result and meta must be JSON-serialisable (dates as strings)."""
    with engine.begin() as conn:
        inserted = conn.execute(
            insert(analyses).values(
                topic_id=topic_id,
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                result=result,
                meta=meta,
                our_side=our_side,
                update_ids=list(update_ids),
                required_outcome=required_outcome,
                due_date=due_date,
            )
        )
    return inserted.inserted_primary_key[0]


def save_analysis_if_current(engine, topic_id, result, meta, our_side, update_ids, required_outcome, due_date):
    """Like add_analysis, but only if every update in update_ids still belongs to the topic.

    Returns False, and saves nothing, if one of them was deleted meanwhile (an update deleted
    during the API call would stay quoted in an analysis saved after the deletion). The check and
    the insert are one statement, so a deletion cannot fall between them.
    """
    ids = list(update_ids)
    if not ids:
        return False
    still_there = (
        select(func.count())
        .select_from(updates)
        .where(updates.c.topic_id == topic_id, updates.c.id.in_(ids))
        .scalar_subquery()
    )
    columns = {
        "topic_id": topic_id,
        "created_at": datetime.now(timezone.utc).replace(tzinfo=None),
        "result": result,
        "meta": meta,
        "our_side": our_side,
        "update_ids": ids,
        "required_outcome": required_outcome,
        "due_date": due_date,
    }
    row = select(*(literal(value, analyses.c[name].type) for name, value in columns.items())).where(
        still_there == len(ids)
    )
    with engine.begin() as conn:
        inserted = conn.execute(insert(analyses).from_select(list(columns), row))
    return inserted.rowcount == 1


def latest_analysis(engine, topic_id):
    """The newest analysis of the topic, or None."""
    if topic_id > MAX_ID:
        return None
    stmt = (
        select(analyses)
        .where(analyses.c.topic_id == topic_id)
        .order_by(analyses.c.created_at.desc(), analyses.c.id.desc())
        .limit(1)
    )
    with engine.connect() as conn:
        row = conn.execute(stmt).mappings().first()
    return dict(row) if row else None


def reserve_analysis_call(engine, topic_id, day, limit):
    """Record one API call for `day` unless `limit` calls were already recorded. Returns False if full.

    Call it before the API call. `day` is the date in Israel.

    The count and the insert are one statement on purpose: SQLite takes the write lock before the
    statement reads, so a second request waits and then counts the first one's row. Splitting it
    into a SELECT and an INSERT would let both pass. This is SQLite only: on Postgres (READ
    COMMITTED) it would need an explicit lock.
    """
    used = select(func.count()).select_from(analysis_calls).where(analysis_calls.c.call_date == day)
    row = select(
        literal(day, analysis_calls.c.call_date.type),
        literal(topic_id, analysis_calls.c.topic_id.type),
        literal(datetime.now(timezone.utc).replace(tzinfo=None), analysis_calls.c.created_at.type),
    ).where(used.scalar_subquery() < limit)
    with engine.begin() as conn:
        result = conn.execute(insert(analysis_calls).from_select(["call_date", "topic_id", "created_at"], row))
    return result.rowcount == 1
