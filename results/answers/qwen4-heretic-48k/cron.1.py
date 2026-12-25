"""Fast "next run" computation for classic 5-field cron expressions.

Field syntax (exactly five whitespace-separated fields):

    minute        0-59
    hour          0-23
    day-of-month  1-31
    month         1-12, or names jan..dec / january..december (any case)
    day-of-week   0-6 (both 0 and 7 mean Sunday), or sun..sat / sunday..saturday

Every field accepts ``*``, a single value ``a``, a range ``a-b``, a comma
separated list of those, and steps ``*/n`` and ``a-b/n`` (a lone ``a/n`` is
treated as ``a-<max>/n``).

Day matching follows the classic cron rule: if BOTH day-of-month and
day-of-week are restricted (field does not start with ``*``) a date matches
when EITHER matches; otherwise both must match.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta

__all__ = ["next_run"]

_NUM = re.compile(r"^[0-9]+$")

# month name (abbr + full, lower-cased) -> 1..12
_MONTH_NAMES = {}
for _i, _n in enumerate(calendar.month_abbr):
    if _n:
        _MONTH_NAMES[_n.lower()] = _i
for _i, _n in enumerate(calendar.month_name):
    if _n:
        _MONTH_NAMES.setdefault(_n.lower(), _i)

# weekday name (abbr + full, lower-cased) -> 0=Sunday .. 6=Saturday
_DAY_NAMES = {}
for _i, _n in enumerate(calendar.day_abbr):
    if _n:
        _DAY_NAMES[_n.lower()] = _i % 7
for _i, _n in enumerate(calendar.day_name):
    if _n:
        _DAY_NAMES.setdefault(_n.lower(), _i % 7)

# (low, high, name mapping) -- day-of-week high is 7 so "7" is accepted
_FIELDS = (
    (0, 59, None),
    (0, 23, None),
    (1, 31, None),
    (1, 12, _MONTH_NAMES),
    (0, 7, _DAY_NAMES),
)
_FIELD_NAMES = ("minute", "hour", "day-of-month", "month", "day-of-week")


def _parse_value(tok: str, lo: int, hi: int, names, what: str) -> int:
    tok = tok.strip()
    if not tok:
        raise ValueError("%s field: empty value" % what)
    if _NUM.match(tok):
        val = int(tok)
    elif names is not None and tok.lower() in names:
        val = names[tok.lower()]
    else:
        raise ValueError("%s field: invalid value %r" % (what, tok))
    if not lo <= val <= hi:
        raise ValueError(
            "%s field: value %d out of range %d-%d" % (what, val, lo, hi)
        )
    return val


def _parse_field(text: str, lo: int, hi: int, names, what: str,
                 dow: bool = False):
    """Return (frozenset of matching values, restricted flag)."""
    text = text.strip()
    if not text:
        raise ValueError("%s field: empty" % what)
    restricted = text[0] == "*"

    values = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError("%s field: empty list element in %r" % (what, text))

        base, sep, step_txt = part.partition("/")
        base = base.strip()
        step = 1
        if sep:
            step_txt = step_txt.strip()
            if not _NUM.match(step_txt):
                raise ValueError("%s field: invalid step %r in %r"
                                 % (what, step_txt, part))
            step = int(step_txt)
            if step < 1:
                raise ValueError("%s field: step must be >= 1 in %r" % (what, part))
        if not base:
            raise ValueError("%s field: missing base in %r" % (what, part))

        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            pieces = base.split("-")
            if len(pieces) != 2:
                raise ValueError("%s field: invalid range %r" % (what, base))
            start = _parse_value(pieces[0], lo, hi, names, what)
            end = _parse_value(pieces[1], lo, hi, names, what)
            if start > end:
                raise ValueError("%s field: reversed range %r" % (what, base))
        else:
            val = _parse_value(base, lo, hi, names, what)
            start = val
            end = hi if step > 1 else val

        for val in range(start, end + 1, step):
            if dow and val == 7:
                val = 0
            values.add(val)

    if not values:
        raise ValueError("%s field: no values produced from %r" % (what, text))
    return frozenset(values), restricted


def _plus_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:      # e.g. Feb 29
        return d.replace(year=d.year + years, day=28)


def next_run(expr: str, after: datetime) -> datetime:
    """First minute strictly after *after* matching the cron *expr*.

    The returned datetime has zero seconds and microseconds and carries the
    same tzinfo (if any) as *after*.  Raises ValueError on a malformed or
    out-of-range expression, or when nothing matches within 8 years.
    """
    if not isinstance(expr, str):
        raise TypeError("expression must be a str")
    if not isinstance(after, datetime):
        raise TypeError("after must be a datetime")

    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression needs exactly 5 fields, got %d: %r"
                         % (len(fields), expr))

    sets = []
    for i, text in enumerate(fields):
        lo, hi, names = _FIELDS[i]
        sets.append(_parse_field(text, lo, hi, names, _FIELD_NAMES[i],
                                  dow=(i == 4)))

    minute_set = sets[0][0]
    hour_set = sets[1][0]
    dom_set, dom_star = sets[2]
    month_set = sets[3][0]
    dow_set, dow_star = sets[4]
    either = (not dom_star) and (not dow_star)

    # All (hour, minute) pairs of a matching day, in chronological order.
    times = sorted((h, m) for h in hour_set for m in minute_set)
    first_time = times[0]

    start = after.date()
    limit = _plus_years(start, 8)
    cur_time = (after.hour, after.minute)
    tz = after.tzinfo
    day = start

    while day <= limit:
        if day.month not in month_set:          # skip whole months quickly
            day = date(day.year + 1, 1, 1) if day.month == 12 \
                else date(day.year, day.month + 1, 1)
            continue

        if either:
            ok = (day.day in dom_set) or ((day.isoweekday() % 7) in dow_set)
        else:
            ok = (day.day in dom_set) and ((day.isoweekday() % 7) in dow_set)

        if ok:
            if day == start:
                for t in times:
                    if t > cur_time:
                        return datetime(day.year, day.month, day.day,
                                         t[0], t[1], 0, 0, tzinfo=tz)
            else:
                return datetime(day.year, day.month, day.day,
                                 first_time[0], first_time[1], 0, 0, tzinfo=tz)
        day += timedelta(days=1)

    raise ValueError("no matching minute within 8 years after %s for %r"
                     % (after, expr))


if __name__ == "__main__":  # tiny smoke test
    from datetime import datetime as _dt

    print(next_run("*/15 * * * *", _dt(2024, 5, 1, 10, 7, 30)))   # 10:15
    print(next_run("0 0 13 * Fri", _dt(2024, 5, 1)))             # Fri the 13th
    print(next_run("0 9 jan-mar * mon-fri", _dt(2024, 12, 31)))  # next Jan..Mar weekday
    print(next_run("30 4 * * 0", _dt(2024, 5, 5, 4, 30)))        # next Sunday 04:30
    try:
        next_run("99 * * * *", _dt(2024, 1, 1))
    except ValueError as exc:
        print("ValueError:", exc)
