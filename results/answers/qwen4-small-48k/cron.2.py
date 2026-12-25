"""Fast 5-field cron evaluation using only the Python standard library.

The public entry point is :func:`next_run`::

    >>> from datetime import datetime
    >>> next_run("30 4 * * *", datetime(2021, 1, 1, 0, 0))
    datetime.datetime(2021, 1, 1, 4, 30)

Syntax
------
Five whitespace separated fields::

    minute        0-59
    hour          0-23
    day-of-month  1-31
    month         1-12   (jan .. dec, case insensitive)
    day-of-week   0-7    (sun .. sat, case insensitive; 0 and 7 are Sunday)

Every field is a comma separated list of items, and an item is one of::

    *        every value
    */n      every n-th value of the whole range
    N        a single value
    A-B      inclusive range (A <= B)
    A-B/n    every n-th value of the range

Names may be used for months and weekdays, both alone and inside ranges
("jan-mar", "mon-fri").  Anything else raises ``ValueError``.

Day-of-month / day-of-week follow classic cron semantics: when *both* fields
are restricted a date matches if *either* of them matches; otherwise both must
match.

Speed
-----
The search never walks minute by minute.  It uses the sorted list of allowed
months to jump straight to the next candidate month, walks only the days of
those months (skipping impossible days such as 30 February), and picks the
allowed hour and minute with binary searches.  If nothing matches within eight
years a ``ValueError`` is raised.
"""

from __future__ import annotations

import bisect
import calendar
from datetime import datetime, timedelta
from functools import lru_cache

__all__ = ["next_run"]

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_WEEKDAY_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}

# (field name, low, high, symbolic names, "fold modulo 7" flag)
_FIELDS = (
    ("minute", 0, 59, {}, False),
    ("hour", 0, 23, {}, False),
    ("day-of-month", 1, 31, {}, False),
    ("month", 1, 12, _MONTH_NAMES, False),
    ("day-of-week", 0, 7, _WEEKDAY_NAMES, True),
)

_MAX_YEARS = 8


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------
def _is_unsigned_int(text: str) -> bool:
    return bool(text) and text.isascii() and text.isdigit()


def _parse_value(token: str, low: int, high: int, names, what: str) -> int:
    """Parse a single number or symbolic name inside ``[low, high]``."""
    tok = token.strip().lower()
    if not tok:
        raise ValueError("%s: missing value in %r" % (what, token))
    if names and tok in names:
        return names[tok]
    if _is_unsigned_int(tok):
        value = int(tok)
        if low <= value <= high:
            return value
        raise ValueError("%s: %d is out of range %d-%d" % (what, value, low, high))
    raise ValueError("%s: %r is neither a number nor a known name" % (what, token))


def _parse_span(text: str, low: int, high: int, names, what: str):
    """Return ``(start, end)`` for ``*``, ``N`` or ``A-B``."""
    if text == "*":
        return low, high
    if "-" in text:
        left, _, right = text.partition("-")
        start = _parse_value(left, low, high, names, what)
        end = _parse_value(right, low, high, names, what)
        if start > end:
            raise ValueError("%s: range %r ends before it starts" % (what, text))
        return start, end
    value = _parse_value(text, low, high, names, what)
    return value, value


def _parse_step(text: str, what: str) -> int:
    tok = text.strip()
    if _is_unsigned_int(tok):
        step = int(tok)
        if step > 0:
            return step
        raise ValueError("%s: step must be at least 1, got %r" % (what, text))
    raise ValueError("%s: bad step %r" % (what, text))


def _parse_field(text: str, low: int, high: int, names, fold: bool, what: str):
    """Parse one field into a set of concrete values."""
    values = set()
    for item in text.split(","):
        item = item.strip()
        if not item:
            raise ValueError("%s: empty item in %r" % (what, text))
        if "/" in item:
            span, _, step_text = item.partition("/")
            step = _parse_step(step_text, what)
            span = span.strip()
            if span == "*":
                start, end = low, high
            elif "-" in span:
                start, end = _parse_span(span, low, high, names, what)
            else:
                raise ValueError(
                    "%s: %r before '/%d' must be '*' or 'A-B'" % (what, span, step)
                )
        else:
            start, end = _parse_span(item, low, high, names, what)
        for value in range(start, end + 1, step):
            values.add(value % 7 if fold else value)
    return values


class _Spec:
    """Parsed, search-ready cron expression."""

    __slots__ = ("minutes", "hours", "months", "dom", "dow",
                 "dom_full", "dow_full", "either_day")

    def __init__(self, minutes, hour, dom, month, dow):
        self.minutes = sorted(minutes)
        self.hours = sorted(hour)
        self.months = sorted(month)
        self.dom = frozenset(dom)
        self.dow = frozenset(dow)
        self.dom_full = len(self.dom) == 31      # day-of-month unrestricted
        self.dow_full = len(self.dow) == 7       # day-of-week unrestricted
        # classic cron: when both are restricted, either one may match
        self.either_day = not self.dom_full and not self.dow_full


@lru_cache(maxsize=256)
def _compile(expr: str) -> _Spec:
    fields = expr.split()
    if len(fields) != len(_FIELDS):
        raise ValueError("cron expression needs exactly %d fields, got %d: %r"
                         % (len(_FIELDS), len(fields), expr))
    parsed = []
    for text, (what, low, high, names, fold) in zip(fields, _FIELDS):
        parsed.append(_parse_field(text, low, high, names, fold, what))
    return _Spec(*parsed)


# --------------------------------------------------------------------------
# searching
# --------------------------------------------------------------------------
def _first_time_at_or_after(spec: _Spec, hour: int, minute: int):
    """Smallest allowed ``(hour, minute)`` >= ``(hour, minute)`` or ``None``."""
    minutes = spec.minutes
    hours = spec.hours
    slot = bisect.bisect_left(hours, hour)
    for index in range(slot, len(hours)):
        first_minute = minute if index == slot else 0
        at = bisect.bisect_left(minutes, first_minute)
        if at < len(minutes):
            return hours[index], minutes[at]
    return None


def _search(spec: _Spec, expr: str, start: datetime, template: datetime) -> datetime:
    minutes = spec.minutes
    months = spec.months
    dom, dow = spec.dom, spec.dow
    dom_full, dow_full = spec.dom_full, spec.dow_full
    either = spec.either_day
    base_year = start.year

    year = base_year
    limit = base_year + _MAX_YEARS
    index = bisect.bisect_left(months, start.month)   # first month >= start.month

    while True:
        if index >= len(months):
            index = 0
            year += 1
            if year > limit:
                break
        month = months[index]
        at_start_month = (year == base_year and month == start.month)
        first_day = start.day if at_start_month else 1
        last_day = calendar.monthrange(year, month)[1]

        for day in range(first_day, last_day + 1):
            if dom_full and dow_full:
                match = True
            else:
                day_hit = dom_full or day in dom
                weekday_hit = True
                if not dow_full:
                    cron_weekday = (calendar.weekday(year, month, day) + 1) % 7
                    weekday_hit = cron_weekday in dow
                match = (day_hit or weekday_hit) if either else (day_hit and weekday_hit)
            if not match:
                continue

            if at_start_month and day == start.day:
                found = _first_time_at_or_after(spec, start.hour, start.minute)
                if found is None:
                    continue          # no hour/minute left on the starting day
            else:
                found = (spec.hours[0], minutes[0])

            return template.replace(year=year, month=month, day=day,
                                    hour=found[0], minute=found[1])
        index += 1

    raise ValueError("cron expression %r does not match within %d years of %r"
                     % (expr, _MAX_YEARS, template))


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------
def next_run(expr: str, after: datetime) -> datetime:
    """Return the first whole minute strictly after ``after`` matching ``expr``.

    :param expr:  five-field cron expression (see the module docstring)
    :param after: a :class:`datetime.datetime` (naive or aware; the result
                  keeps its ``tzinfo``)
    :raises ValueError: on malformed / out-of-range expressions, or when no
                  minute matching ``expr`` exists within eight years
    """
    if not isinstance(expr, str):
        raise ValueError("cron expression must be a string, got %s"
                         % type(expr).__name__)
    if not isinstance(after, datetime):
        raise ValueError("'after' must be a datetime, got %s"
                         % type(after).__name__)

    spec = _compile(expr)

    # strictly after: drop to the minute and step one minute forward, so that
    # any whole minute >= start is > after and every whole minute > after
    # is >= start.
    try:
        start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    except OverflowError:
        raise ValueError("no whole minute exists after %r" % (after,)) from None

    return _search(spec, expr, start, after)


# --------------------------------------------------------------------------
# smoke tests
# --------------------------------------------------------------------------
def _self_test() -> None:
    dt = datetime

    assert next_run("* * * * *", dt(2021, 5, 1, 12, 0)) == dt(2021, 5, 1, 12, 1)
    assert next_run("* * * * *", dt(2021, 5, 1, 12, 0, 0, 1)) == dt(2021, 5, 1, 12, 1)
    assert next_run("*/15 * * * *", dt(2021, 5, 1, 12, 3)) == dt(2021, 5, 1, 12, 15)
    assert next_run("0 0 * * *", dt(2021, 5, 1, 0, 0)) == dt(2021, 5, 2, 0, 0)
    assert next_run("0 0 29 2 *", dt(2021, 3, 1)) == dt(2024, 2, 29)
    assert next_run("0 0 29 2 *", dt(2024, 3, 1)) == dt(2028, 2, 29)
    assert next_run("0 0 * * 7", dt(2021, 1, 1)) == dt(2021, 1, 3)      # Sunday
    assert next_run("0 0 * * 0", dt(2021, 1, 1)) == dt(2021, 1, 3)      # Sunday
    # dom and dow both restricted -> either may match (Mon 4 Jan 2021)
    assert next_run("0 0 1 * mon", dt(2021, 1, 1)) == dt(2021, 1, 4)
    assert next_run("0 9-17 * * mon-fri", dt(2021, 5, 1, 18, 0)) == dt(2021, 5, 3, 9, 0)
    assert next_run("0 0 1 jan-mar", dt(2021, 6, 1)) == dt(2022, 1, 1)
    assert next_run("0 0 1-10/3 * *", dt(2021, 1, 1)) == dt(2021, 1, 4)

    bad = ("", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * 32 * *",
           "* * * 13 *", "* * * * 8", "a * * * *", "5-1 * * * *",
           "* * * jan-mon", "*/", "*/0 * * * *", "*/a * * * *",
           "* * * *", "* * * * *", "* * 1, * * *", "1-2-3 * * * *")
    for expression in bad:
        try:
            next_run(expression, dt(2021, 1, 1))
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError for %r" % expression)

    try:
        next_run("0 0 30 2 *", dt(2021, 1, 1))          # February never has 30 days
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for impossible expression")


if __name__ == "__main__":
    _self_test()
    print("all self tests passed")
