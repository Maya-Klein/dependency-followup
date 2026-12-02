"""How a saved analysis is ordered, counted, labelled and checked for age. Pure functions, no AI."""

from datetime import date

from app.core.analysis import (
    COMMITMENT,
    CONFIRMED,
    DECISION,
    MISSING,
    NO_LONGER_REQUIRED,
    OPINION,
    OTHER,
    OURS,
    PROCEEDING,
    REPORTED,
    REPORTED_DONE,
    UNCLEAR,
    WRITTEN,
)

# What needs attention comes first
STATE_ORDER = (MISSING, PROCEEDING, REPORTED_DONE, CONFIRMED, NO_LONGER_REQUIRED)

# (one, several) for the count line
COUNT_LABELS = {
    MISSING: ("חסר", "חסרים"),
    PROCEEDING: ("הוחלט להתקדם בלי אישור מלא", "הוחלט להתקדם בלי אישור מלא"),
    REPORTED_DONE: ("בוצע לפי דיווח", "בוצעו לפי דיווח"),
    CONFIRMED: ("מאושר בכתב", "מאושרים בכתב"),
    NO_LONGER_REQUIRED: ("לא נדרש עוד", "לא נדרשים עוד"),
}
TAG_LABELS = {
    WRITTEN: "בכתב",
    REPORTED: "דיווח",
    OPINION: "חוות דעת",
    COMMITMENT: "התחייבות",
    DECISION: "החלטה",
}
WHO_LABELS = {OURS: "הצד שלנו", OTHER: "הצד השני", UNCLEAR: "לא ברור"}


def json_safe(value):
    """The value with dates as ISO strings and tuples as lists, so it can be stored as JSON."""
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


def sort_rows(items):
    """By state; inside one state the model's order is kept (sorted is stable)."""
    return sorted(items, key=lambda row: STATE_ORDER.index(row["state"]))


def state_counts(items):
    """(state, count) pairs in display order, only for states that appear."""
    counts = ((state, sum(row["state"] == state for row in items)) for state in STATE_ORDER)
    return [(state, count) for state, count in counts if count]


def is_stale(analysis, topic, update_ids):
    """True if the topic's updates, required outcome or deadline are not the ones that were analysed."""
    return (
        set(analysis["update_ids"]) != set(update_ids)
        or analysis["required_outcome"] != topic["required_outcome"]
        or analysis["due_date"] != topic["due_date"]
    )
