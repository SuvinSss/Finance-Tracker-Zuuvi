from calendar import monthrange
from datetime import date, timedelta

from django.utils import timezone

MONTH_CHOICES = [
    (1, "January"),
    (2, "February"),
    (3, "March"),
    (4, "April"),
    (5, "May"),
    (6, "June"),
    (7, "July"),
    (8, "August"),
    (9, "September"),
    (10, "October"),
    (11, "November"),
    (12, "December"),
]


def month_name(month: int) -> str:
    return dict(MONTH_CHOICES).get(month, str(month))


def month_bounds(year: int, month: int) -> tuple[date, date]:
    last_day = monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def parse_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def get_selected_period(request) -> tuple[int, int]:
    today = timezone.localdate()
    year = parse_int(
        request.GET.get("year") or request.session.get("period_year"),
        today.year,
    )
    month = parse_int(
        request.GET.get("month") or request.session.get("period_month"),
        today.month,
    )
    if not 1 <= month <= 12:
        month = today.month
    if year < 2000 or year > 2100:
        year = today.year
    request.session["period_year"] = year
    request.session["period_month"] = month
    return year, month


# ---------------------------------------------------------------------------
# Date ranges for the dashboard period selector.
# Weeks run Monday to Sunday. Every range includes both its start and end date.
# ---------------------------------------------------------------------------
RANGE_WEEK = "week"
RANGE_MONTH = "month"
RANGE_YEAR = "year"
RANGE_ALL = "all"
RANGE_CUSTOM = "custom"
RANGE_CHOICES = [
    (RANGE_WEEK, "This Week"),
    (RANGE_MONTH, "This Month"),
    (RANGE_YEAR, "This Year"),
    (RANGE_ALL, "All Time"),
    (RANGE_CUSTOM, "Custom"),
]


def week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def year_bounds(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def parse_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def resolve_range(kind: str, today: date, start=None, end=None) -> dict:
    """
    Turn a dashboard period choice into concrete dates.

    Returns kind, start, end (both None for All Time), a label, and an error message when a
    custom range is invalid (it then falls back to This Month).
    """
    error = ""
    if kind == RANGE_CUSTOM:
        start_d, end_d = parse_date(start), parse_date(end)
        if not start_d or not end_d:
            error = "Choose both a start and an end date for a custom range."
        elif start_d > end_d:
            error = "The start date must be on or before the end date."
        else:
            label = f"{start_d:%d %b %Y} – {end_d:%d %b %Y}"
            return {"kind": kind, "start": start_d, "end": end_d, "label": label, "error": ""}
        kind = RANGE_MONTH

    if kind == RANGE_WEEK:
        s, e = week_bounds(today)
        label = f"This week · {s:%d %b} – {e:%d %b %Y}"
    elif kind == RANGE_YEAR:
        s, e = year_bounds(today.year)
        label = f"This year · {today.year}"
    elif kind == RANGE_ALL:
        s, e = None, None
        label = "All time"
    else:
        kind = RANGE_MONTH
        s, e = month_bounds(today.year, today.month)
        label = f"This month · {month_name(today.month)} {today.year}"
    return {"kind": kind, "start": s, "end": e, "label": label, "error": error}


def previous_range(kind: str, start: date | None) -> tuple[date, date] | None:
    """The previous week/month/year of the same kind, for 'vs previous' comparisons."""
    if start is None:
        return None
    if kind == RANGE_WEEK:
        return week_bounds(start - timedelta(days=7))
    if kind == RANGE_MONTH:
        prev = start - timedelta(days=1)
        return month_bounds(prev.year, prev.month)
    if kind == RANGE_YEAR:
        return year_bounds(start.year - 1)
    return None
