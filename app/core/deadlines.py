from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")

# Thresholds in days remaining; the only place they are defined.
FAR_MIN_DAYS = 6
APPROACHING_MIN_DAYS = 2

FAR = "far"
APPROACHING = "approaching"
TOMORROW = "tomorrow"
TODAY = "today"
OVERDUE = "overdue"
# Not an urgency level: the neutral mark of a closed topic
CLOSED_LEVEL = "closed"

# How every date is shown on screen (the prompt of the analysis has its own, frozen, format)
DATE_FORMAT = "%d.%m.%Y"

# A topic's status, set by hand
OPEN = "open"
CLOSED = "closed"
STATUSES = (OPEN, CLOSED)

LEVEL_LABELS = {
    FAR: "בהמשך",
    APPROACHING: "מתקרב",
    TOMORROW: "מחר",
    TODAY: "היום",
    OVERDUE: "באיחור",
    CLOSED_LEVEL: "סגור",
}


def today_in_israel(now=None):
    """Today's calendar date in Israel; `now` must be timezone-aware if given."""
    now = now or datetime.now(ISRAEL_TZ)
    return now.astimezone(ISRAEL_TZ).date()


def israel_date(moment):
    """Calendar date in Israel of a stored timestamp; a naive `moment` is taken as UTC."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(ISRAEL_TZ).date()


def format_display_date(value):
    return value.strftime(DATE_FORMAT)


def days_remaining(due, today):
    return (due - today).days


def days_text(days):
    """Hebrew phrase for days remaining, with the singular and dual forms."""
    if days == 0:
        return "היום"
    count = abs(days)
    if count == 1:
        span = "יום"
    elif count == 2:
        span = "יומיים"
    else:
        span = f"{count} ימים"
    return f"בעוד {span}" if days > 0 else f"לפני {span}"


def urgency_level(days):
    if days >= FAR_MIN_DAYS:
        return FAR
    if days >= APPROACHING_MIN_DAYS:
        return APPROACHING
    if days == 1:
        return TOMORROW
    if days == 0:
        return TODAY
    return OVERDUE


def display_level(days, status):
    """The mark a topic is shown with: a closed topic is neutral and never overdue.

    It takes no analysis, so an analysis cannot change the mark.
    """
    if status == CLOSED:
        return CLOSED_LEVEL
    return urgency_level(days)
