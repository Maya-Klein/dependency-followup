from datetime import date, datetime, timezone

import pytest

from app.core.deadlines import (
    CLOSED,
    CLOSED_LEVEL,
    LEVEL_LABELS,
    OPEN,
    OVERDUE,
    days_remaining,
    days_text,
    display_level,
    format_display_date,
    today_in_israel,
    urgency_level,
)


def test_dates_are_shown_with_dots_and_two_digits():
    assert format_display_date(date(2026, 3, 4)) == "04.03.2026"
    assert format_display_date(date(2026, 11, 27)) == "27.11.2026"


@pytest.mark.parametrize(
    "days, level",
    [
        (100, "far"),
        (7, "far"),
        (6, "far"),
        (5, "approaching"),
        (3, "approaching"),
        (2, "approaching"),
        (1, "tomorrow"),
        (0, "today"),
        (-1, "overdue"),
        (-30, "overdue"),
    ],
)
def test_urgency_level(days, level):
    assert urgency_level(days) == level


@pytest.mark.parametrize(
    "today, due, expected",
    [
        (date(2026, 1, 31), date(2026, 2, 1), 1),  # month boundary
        (date(2026, 12, 31), date(2027, 1, 1), 1),  # year boundary
        (date(2028, 2, 28), date(2028, 3, 1), 2),  # leap year
        (date(2026, 10, 18), date(2026, 10, 18), 0),
        (date(2026, 10, 18), date(2026, 10, 17), -1),
    ],
)
def test_days_remaining(today, due, expected):
    assert days_remaining(due, today) == expected


@pytest.mark.parametrize(
    "days, text",
    [
        (30, "בעוד 30 ימים"),
        (3, "בעוד 3 ימים"),
        (2, "בעוד יומיים"),
        (1, "בעוד יום"),
        (0, "היום"),
        (-1, "לפני יום"),
        (-2, "לפני יומיים"),
        (-3, "לפני 3 ימים"),
        (-30, "לפני 30 ימים"),
    ],
)
def test_days_text(days, text):
    assert days_text(days) == text


def test_today_in_israel_after_utc_evening_is_next_day():
    now = datetime(2026, 10, 18, 22, 30, tzinfo=timezone.utc)
    assert today_in_israel(now) == date(2026, 10, 19)


def test_today_in_israel_midday_same_day():
    now = datetime(2026, 10, 18, 12, 0, tzinfo=timezone.utc)
    assert today_in_israel(now) == date(2026, 10, 18)


# --- status (stage 7) ---


@pytest.mark.parametrize("days", [-365, -30, -1, 0, 1, 3, 6, 100])
def test_closed_is_neutral_and_never_overdue(days):
    assert display_level(days, CLOSED) == CLOSED_LEVEL
    assert display_level(days, CLOSED) != OVERDUE


@pytest.mark.parametrize("days", [6, 30, 365])
def test_open_with_a_far_date_is_not_overdue(days):
    assert display_level(days, OPEN) == "far"


@pytest.mark.parametrize("days", list(range(-40, 41)))
def test_open_follows_the_urgency_level(days):
    assert display_level(days, OPEN) == urgency_level(days)


def test_open_past_its_date_is_overdue():
    assert display_level(-1, OPEN) == OVERDUE


def test_closed_has_its_own_label():
    assert LEVEL_LABELS[CLOSED_LEVEL] == "סגור"
    assert CLOSED_LEVEL not in (urgency_level(d) for d in range(-40, 41))
