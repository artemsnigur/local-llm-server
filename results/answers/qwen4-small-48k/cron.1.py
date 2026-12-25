"""
next_run -- the next minute matching a classic 5-field cron expression.

The dialect implemented is the traditional Unix one::

    field  value      allowed values
    -----  -----      --------------
    minute        0-59
    hour          0-23
    day-of-month  1-31
    month         1-12  (jan .. dec)
    day-of-week   0-7   (0 and 7 are sunday, sun .. sat)

Every field may be ``*``, a single number ``n``, a range ``a-b``, a list of
any of those (``a,b,c``), or any of those with a step (``*/n``, ``a-b/n``).
Month and day-of-week bounds may be written as names (``mon-fri``,
``dec,mar``, ``jan-mar/2``) case-insensitively.

As in real cron, when *both* day-of-month and day-of-week are restricted
(i.e. neither field starts with ``*``) a day matches when *either* matches;
otherwise every restricted field must match.

Only the standard library is used.
"""

from __future__ import annotations

import calendar
import re
from bisect import bisect_left
from datetime import datetime, timedelta

__all__ = ["next_run"]

# --------------------------------------------------------------------------- #
# vocabulary
# --------------------------------------------------------------------------- #

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6,
    "july": 7, "august": 8, "sept": 9, "september": 9, "october": 10,
    "november": 11, "december": 12,
}

_DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
    "sunday": 0, "monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4,
    "friday": 5, "saturday": 6,
}

# (field name, low, high, name->number mapping or None)
_FIELDS = (
    ("minute", 0, 59, None),
    ("hour", 0, 23, None),
    ("day-of-month", 1, 31, None),
    ("month", 1, 12, _MONTH_NAMES),
    ("day-of-week", 0, 7, _DOW_NAMES),
)

_INTEGER = re.compile(r"[0-9]+")

#: how far ahead of ``after`` a match is looked for before giving up
SEARCH_YEARS = 8


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #

class _Spec:
    """Compiled cron expression."""

    __slots__ = ("minutes", "hours", "months", "doms", "dows",
                 "dom_star", "dow_star")

    def __init__(self, minutes, hours, months, doms, dows, dom_star, dow_star):
        self.minutes = minutes      # sorted tuple of ints
        self.hours = hours          # sorted tuple of ints
        self.months = months        # sorted tuple of ints
        self.doms = doms            # frozenset of ints 1..31
        self.dows = dows            # frozenset of ints 0..6 (0 = sunday)
        self.dom_star = dom_star    # day-of-month field starts with '*'
        self.dow_star = dow_star    # day-of-week field starts with '*'


def _number(token, names, field, item):
    """Convert one numeric/name token to an int, or raise ValueError."""
    text = token.strip()
    if not text:
        raise ValueError("%s: empty value in %r" % (field, item))
    if names is not None:
        value = names.get(text.lower())
        if value is not None:
            return value
    if _INTEGER.fullmatch(text):
        return int(text)
    raise ValueError("%s: bad value %r in %r" % (field, token, item))


def _bounds(*values, low, high, field, item):
    for value in values:
        if not low <= value <= high:
            raise ValueError("%s: %d out of range (%d-%d) in %r"
                             % (field, value, low, high, item))


def _parse_field(field, name, low, high, names):
    """Parse one cron field into a set of integers."""
    values = set()
    for item in field.split(","):
        parts = item.split("/")
        if len(parts) > 2:
            raise ValueError("%s: bad element %r" % (name, item))

        base = parts[0].strip()
        step = 1
        if len(parts) == 2:
            text = parts[1].strip()
            if not _INTEGER.fullmatch(text):
                raise ValueError("%s: bad step %r in %r" % (name, text, item))
            step = int(text)
            if not 1 <= step <= high:
                raise ValueError("%s: step %d out of range (1-%d) in %r"
                                 % (name, step, high, item))

        if base == "*":
            first, last = low, high
        elif "-" in base:
            ends = base.split("-")
            if len(ends) != 2:
                raise ValueError("%s: bad range %r" % (name, item))
            first = _number(ends[0], names, name, item)
            last = _number(ends[1], names, name, item)
            _bounds(first, last, low=low, high=high, field=name, item=item)
        else:
            first = _number(base, names, name, item)
            _bounds(first, low=low, high=high, field=name, item=item)
            last = high if len(parts) == 2 else first   # "n" or "n/step"

        if first <= last:
            values.update(range(first, last + 1, step))
        else:                       # wrap-around range, e.g. fri-mon
            values.update(range(first, high + 1, step))
            values.update(range(low, last + 1, step))

    if not values:
        raise ValueError("%s: %r selects nothing" % (name, field))
    return values


def _compile(expr):
    if not isinstance(expr, str):
        raise TypeError("expr must be a string, got %s"
                        % type(expr).__name__)
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression needs exactly 5 fields, got %d: %r"
                         % (len(fields), expr))

    sets = [_parse_field(f, n, lo, hi, names)
            for (n, lo, hi, names), f in zip(_FIELDS, fields)]
    minutes, hours, doms, months, dows = sets

    return _Spec(
        tuple(sorted(minutes)),
        tuple(sorted(hours)),
        tuple(sorted(months)),
        frozenset(doms),
        frozenset(0 if d == 7 else d for d in dows),   # 7 == 0 == sunday
        fields[2].startswith("*"),
        fields[4].startswith("*"),
    )


@lru_cache_placeholder = None  # (see _compiled below)


def _compiled(expr):
    """Parse *expr*, caching the result (expressions are immutable)."""
    cache = _compiled.__dict__.setdefault("cache", {})
    spec = cache.get(expr)
    if spec is None:
        spec = _compile(expr)
        if len(cache) < 512:
            cache[expr] = spec
    return spec


# --------------------------------------------------------------------------- #
# matching
# --------------------------------------------------------------------------- #

def _cron_dow(year, month, day):
    """Cron day-of-week (0 = sunday) for a calendar date."""
    return (datetime(year, month, day).weekday() + 1) % 7


def _always(year, month, day):
    return True


def _date_matcher(spec):
    """Return a callable (year, month, day) -> bool for the date part."""
    doms, dows = spec.doms, spec.dows
    dom_full = len(doms) == 31
    dow_full = len(dows) == 7
    both_restricted = (not spec.dom_star) and (not spec.dow_star)

    if both_restricted:                      # cron rule: EITHER day matches
        if dom_full or dow_full:
            return _always

        def match(year, month, day):
            return day in doms or _cron_dow(year, month, day) in dows

    else:                                    # BOTH must match
        if dom_full and dow_full:
            return _always
        if dom_full:
            def match(year, month, day):
                return _cron_dow(year, month, day) in dows
        elif dow_full:
            def match(year, month, day):
                return day in doms
        else:
            def match(year, month, day):
                return day in doms and _cron_dow(year, month, day) in dows

    return match


def _no_match(expr, years):
    return ValueError("no minute matching %r within %d years" % (expr, years))


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #

def next_run(expr: str, after: datetime) -> datetime:
    """
    Return the first minute strictly after *after* that matches *expr*.

    ``expr`` is a 5-field cron expression (minute hour day-of-month month
    day-of-week); see the module docstring for the supported syntax.  The
    returned ``datetime`` has seconds and microseconds equal to zero and is
    strictly greater than ``after`` (so a minute equal to the minute of
    *after* never counts, even if ``after`` has seconds == 0).

    Day-of-month/day-of-week follow cron's usual rule: if both are
    restricted the day matches when *either* matches, otherwise every
    restricted field must match.

    Raises ``ValueError`` for a malformed or out-of-range expression, or when
    no matching minute exists within ``SEARCH_YEARS`` (8) years.
    """
    spec = _compiled(expr)

    if not isinstance(after, datetime):
        raise TypeError("after must be a datetime, got %s"
                        % type(after).__name__)

    tz = after.tzinfo
    try:
        start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    except OverflowError:
        raise ValueError("after is too large") from None

    try:
        limit = start.replace(year=start.year + SEARCH_YEARS)
    except ValueError:                      # 29 Feb -> non-leap target year
        limit = datetime(start.year + SEARCH_YEARS, 2, 28, 23, 59)

    hours, months = spec.hours, spec.months
    minutes = spec.minutes
    n_hours, n_months, n_minutes = len(hours), len(months), len(minutes)
    date_ok = _date_matcher(spec)

    year = start.year
    m_lo = start.month        # lowest acceptable month in `year`
    d_lo = start.day          # lowest acceptable day of that month
    h_lo = start.hour         # lowest acceptable hour of that day
    n_lo = start.minute       # lowest acceptable minute of that hour

    while True:
        if year > limit.year:
            raise _no_match(expr, SEARCH_YEARS)

        i = bisect_left(months, m_lo)
        if i >= n_months:                    # no month left this year
            year += 1
            m_lo, d_lo, h_lo, n_lo = 1, 1, 0, 0
            continue

        month = months[i]
        last_day = calendar.monthrange(year, month)[1]

        day = d_lo
        while day <= last_day:
            if date_ok(year, month, day):
                j = bisect_left(hours, h_lo)
                while j < n_hours:
                    k = bisect_left(minutes, n_lo)
                    if k < n_minutes:
                        candidate = datetime(year, month, day,
                                             hours[j], minutes[k], tzinfo=tz)
                        if candidate <= limit:
                            return candidate
                        raise _no_match(expr, SEARCH_YEARS)
                    j += 1
                # this day is fully before the time we started from
                h_lo = 0
                n_lo = 0
            day += 1

        # whole month exhausted
        m_lo = month + 1
        d_lo, h_lo, n_lo = 1, 0, 0


# --------------------------------------------------------------------------- #
# tiny demonstration / self check
# --------------------------------------------------------------------------- #

if __name__ == "__main__":  # pragma: no cover
    checks = [
        ("* * * * *", datetime(2021, 1, 1, 0, 0, 0), datetime(2021, 1, 1, 0, 1)),
        ("* * * * *", datetime(2021, 1, 1, 23, 59, 30), datetime(2021, 1, 2, 0, 0)),
        ("0 0 * * 0", datetime(2021, 1, 1), datetime(2021, 1, 3)),
        ("0 0 * * 7", datetime(2021, 1, 1), datetime(2021, 1, 3)),
        ("*/15 * * * *", datetime(2021, 1, 1, 0, 0), datetime(2021, 1, 1, 0, 15)),
        ("30 4 * jan-mar", datetime(2021, 1, 1), datetime(2021, 1, 1, 4, 30)),
        ("0 0 15 * fri", datetime(2021, 1, 15, 0, 1), datetime(2021, 1, 22)),
        ("0 0 29 2 *", datetime(2021, 1, 1), datetime(2024, 2, 29)),
    ]
    for expression, moment, expected in checks:
        got = next_run(expression, moment)
        assert got == expected, (expression, moment, got, expected)
        print("%-16s after %s -> %s" % (expression, moment, got))

    for bad in ("", "* * * *", "* * * * * *", "60 * * * *", "* * 32 * *",
                "* * * 13 *", "* * * * 8", "*/0 * * * *", "a * * * *",
                "1-2-3 * * * *", "1,,2 * * * *", "0 0 30 2 *"):
        try:
            next_run(bad, datetime(2021, 1, 1))
        except ValueError as exc:
            print("%-16r ValueError: %s" % (bad, exc))
        else:
            raise AssertionError(bad)

    print("all checks passed")
