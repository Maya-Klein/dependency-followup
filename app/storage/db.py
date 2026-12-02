from pathlib import Path

from sqlalchemy import JSON, Column, Date, DateTime, ForeignKey, Integer, MetaData, Table, Text, create_engine, event
from sqlalchemy.engine import make_url

DEFAULT_DATABASE_URL = "sqlite:///data/app.db"

metadata = MetaData()

topics = Table(
    "topics",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("title", Text, nullable=False),
    Column("required_outcome", Text, nullable=False),
    Column("due_date", Date, nullable=False),
    Column("created_at", DateTime, nullable=False),
    # "open" or "closed" (app.core.deadlines.STATUSES), changed by hand
    Column("status", Text, nullable=False, default="open", server_default="open"),
    # Free text: what depends on this topic. Empty when not set.
    Column("milestone", Text, nullable=False, default="", server_default=""),
)

# Append-only history: an update is added or deleted, never edited. Deleting a topic deletes its updates.
updates = Table(
    "updates",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("topic_id", Integer, ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("entry_date", Date, nullable=False),
    Column("created_at", DateTime, nullable=False),
)

# Every successful run is kept. update_ids, required_outcome and due_date record what it was run against.
analyses = Table(
    "analyses",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("topic_id", Integer, ForeignKey("topics.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("created_at", DateTime, nullable=False),
    Column("result", JSON, nullable=False),
    Column("meta", JSON, nullable=False),
    Column("our_side", Text, nullable=False),
    Column("update_ids", JSON, nullable=False),
    Column("required_outcome", Text, nullable=False),
    Column("due_date", Date, nullable=False),
)

# One row per API call, for the daily quota. No foreign key on topic_id: deleting a topic
# must not give quota back.
analysis_calls = Table(
    "analysis_calls",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("call_date", Date, nullable=False, index=True),
    Column("topic_id", Integer, nullable=False),
    Column("created_at", DateTime, nullable=False),
)


def get_engine(url=DEFAULT_DATABASE_URL):
    parsed = make_url(url)
    if parsed.drivername.startswith("sqlite") and parsed.database not in (None, "", ":memory:"):
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url)
    if parsed.drivername.startswith("sqlite"):
        # SQLite ignores foreign keys (and so ON DELETE CASCADE) unless this is set on every connection
        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_connection, _record):
            dbapi_connection.execute("PRAGMA foreign_keys=ON")

    metadata.create_all(engine)
    return engine
