"""next_run -- find the first cron match strictly after a given moment.

Standard library only.  The search never walks minute-by-minute across years:
it walks years -> months -> matching days -> hours -> minutes, skipping
everything that is not strictly after the reference timestamp, so the cost is
bounded by roughly 8 years * 12 months * 31 days * 24 hours * 60 minutes worst
case (and in practice only a handful of iterations).

Cron syntax supported (5 fields: minute hour day-of-month month day-of-week):
    *            every value
    n             single value
    a-b           inclusive range
    a,b,c          list of the above
    */n            step over the whole field range
    a-b/n           step over a range
    n/k             step from n to the field maximum
    jan..dec / sun..sat (case-insensitive, including inside ranges/lists)
    day-of-week 0 and 7 both mean Sunday
If both day-of-month and day-of-week are restricted (field does not start
with '*'), a date matches when EITHER matches; otherwise both must match.
"""

from __future__ import annotations

import calendar
from datetime import datetime
from functools import lru_cache

__all__ = ["next_run"]


_MONTH_NAMES = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_DOW_NAMES = {
    "sun": 0, "sunday": 0,
    "mon": 1, "monday": 1,
    "tue": 2, "tues": 2, "tuesday": 2,
    "wed": 3, "wednesday": 3,
    "thu": 4, "thur": 4, "thurs": 4, "thursday": 4,
    "fri": 5, "friday": 5,
    "sat": 6, "saturday": 6,
}


def _cron_dow(v: int) -> int:
    """Normalise a day-of-week value: 0 and 7 both mean Sunday."""
    return v % 7


# name, low, high, names-map, normaliser
_FIELDS = (
    ("minute", 0, 59, None, None),
    ("hour", 0, 23, None, None),
    ("day-of-month", 1, 31, None, None),
    ("month", 1, 12, _MONTH_NAMES, None),
    ("day-of-week", 0, 7, _DOW_NAMES, _cron_dow),
)


def _parse_endpoint(token: str, lo: int, hi: int, names, field: str) -> int:
    """Parse one endpoint of a range (a number or a name) with bounds check."""
    tok = token.strip()
    if not tok:
        raise ValueError(f"empty value in {field} field")
    key = tok.lower()
    if names is not None and key in names:
        return names[key]
    try:
        value = int(tok, 10)
    except ValueError:
        raise ValueError(f"invalid value {token!r} in {field} field") from None
    if not lo <= value <= hi:
        raise ValueError(f"{value} out of range {lo}-{hi} in {field} field")
    return value


def _parse_field(name: str, text: str, lo: int, hi: int, names, norm):
    """Return (frozenset_of_values, restricted) for one cron field."""
    text = text.strip()
    if not text:
        raise ValueError(f"empty {name} field")
    restricted = not text.startswith("*")
    values = set()

    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"empty list item in {name} field {text!r}")

        step = None
        base = part
        if "/" in part:
            base, _, step_text = part.partition("/")
            base = base.strip()
            step_text = step_text.strip()
            if not step_text:
                raise ValueError(f"missing step size in {name} field {text!r}")
            try:
                step = int(step_text, 10)
            except ValueError:
                raise ValueError(f"invalid step {step_text!r} in {name} field") from None
            if step < 1:
                raise ValueError(f"step size must be >= 1 in {name} field")
        if not base:
            raise ValueError(f"empty range bound in {name} field {text!r}")

        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            left, _, right = base.partition("-")
            start = _parse_endpoint(left, lo, hi, names, name)
            end = _parse_endpoint(right, lo, hi, names, name)
            if start > end:
                raise ValueError(f"reversed range {base!r} in {name} field")
        else:
            start = _parse_endpoint(base, lo, hi, names, name)
            # "n/k" means "from n to the field maximum, every k"
            end = hi if step is not None else start

        stride = step if step is not None else 1
        for value in range(start, end + 1, stride):
            values.add(norm(value) if norm is not None else value)

    return frozenset(values), restricted


class _Cron:
    """Pre-parsed, immutable cron expression."""

    __slots__ = ("minutes", "hours", "months", "doms", "dows", "or_days")

    def __init__(self, minutes, hours, months, doms, dows, or_days):
        self.minutes = minutes        # sorted tuple, iterate ascending
        self.hours = hours            # sorted tuple
        self.months = months          # sorted tuple
        self.doms = doms              # frozenset (day-of-month values)
        self.dows = dows              # frozenset (cron day-of-week, 0=Sun)
        self.or_days = or_days        # True -> dom OR dow, False -> dom AND dow

    def days_in(self, year: int, month: int):
        """Sorted list of days of the given month that satisfy dom/dow."""
        last = calendar.monthrange(year, month)[1]
        # cron dow of day 1 of the month (0 = Sunday)
        first = (datetime(year, month, 1).weekday() + 1) % 7
        doms, dows = self.doms, self.dows
        if self.or_days:
            return [d for d in range(1, last + 1)
                    if d in doms or (first + d - 1) % 7 in dows]
        return [d for d in range(1, last + 1)
                if d in doms and (first + d - 1) % 7 in dows]


@lru_cache(maxsize=128)
def _parse(expr: str) -> _Cron:
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(
            f"cron expression must have 5 fields, got {len(parts)}: {expr!r}")

    parsed = [_parse_field(name, parts[i], lo, hi, names, norm)
              for i, (name, lo, hi, names, norm) in enumerate(_FIELDS)]
    (minutes, _m_any), (hours, _h_any), (doms, dom_restr), \
        (months, _mo_any), (dows, dow_restr) = parsed

    return _Cron(
        minutes=tuple(sorted(minutes)),
        hours=tuple(sorted(hours)),
        months=tuple(sorted(months)),
        doms=doms,
        dows=dows,
        or_days=dom_restr and dow_restr,
    )


def next_run(expr: str, after: datetime) -> datetime:
    """First minute STRICTLY after ``after`` matching cron ``expr``.

    The returned datetime always has ``second=0`` and ``microsecond=0``.

    Raises ValueError for malformed/out-of-range expressions, and when no
    matching minute exists within the following 8 years.
    """
    if not isinstance(expr, str):
        raise ValueError("cron expression must be a string")
    if not isinstance(after, datetime):
        raise TypeError("after must be a datetime.datetime")

    cron = _parse(expr)

    ref_year, ref_month, ref_day = after.year, after.month, after.day
    ref_hour, ref_minute = after.hour, after.minute

    minutes, hours, months = cron.minutes, cron.hours, cron.months
    last_year = min(ref_year + 8, 9999)

    for year in range(ref_year, last_year + 1):
        for month in months:
            if year == ref_year and month < ref_month:
                continue  # whole month already passed
            same_month = (year == ref_year and month == ref_month)

            for day in cron.days_in(year, month):
                if year == ref_year and day < ref_day:
                    continue  # whole day already passed
                same_day = same_month and day == ref_day

                for hour in hours:
                    if same_day and hour < ref_hour:
                        continue
                    same_hour = same_day and hour == ref_hour

                    for minute in minutes:
                        if same_hour and minute <= ref_minute:
                            continue
                        return datetime(year, month, day, hour, minute)

    raise ValueError(
        f"no minute matching {expr!r} within 8 years after {after}")


if __name__ == "__main__":  # tiny self-check
    assert next_run("* * * * *", datetime(2024, 5, 17, 13, 45, 30)) == datetime(2024, 5, 17, 13, 46)
    assert next_run("*/15 * * * *", datetime(2024, 5, 17, 13, 45)) == datetime(2024, 5, 17, 14, 0)
    assert next_run("0 12 * * mon-fri", datetime(2024, 5, 18, 13, 0)) == datetime(2024, 5, 20, 12, 0)
    assert next_run("30 9 1 * *", datetime(2024, 5, 1, 12, 0)) == datetime(2024, 6, 1, 9, 30)
    assert next_run("0 0 13 * fri", datetime(2024, 1, 1)) == datetime(2024, 1, 5)      # dom OR dow
    assert next_run("0 0 * * sat,sun", datetime(2024, 5, 15, 10, 0)) == datetime(2024, 5, 18, 0, 0)
    assert next_run("0 9 jan-mar mon", datetime(2023, 12, 25)) == datetime(2024, 1, 1, 9, 0)
    assert next_run("0 0 * * 7", datetime(2024, 5, 15)) == datetime(2024, 5, 19, 0, 0)  # 7 == Sunday
    assert next_run("0 0 * * 0", datetime(2024, 5, 15)) == datetime(2024, 5, 19, 0, 0)
    assert next_run("30 8 15 * mon-fri", datetime(2024, 5, 15, 9, 0)) == datetime(2024, 5, 16, 8, 30)
    assert next_run("0 0 31 * *", datetime(2024, 1, 31, 23, 59)) == datetime(2024, 3, 31, 0, 0)
    for bad in ["61 * * * *", "* 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8",
                "1-5/0 * * * *", "1-2-3 * * * *", "* * * jan", "a b c d e", "*/ * * * *"]:
        try:
            next_run(bad, datetime(2024, 1, 1))
        except ValueError:
            pass
        else:
            raise AssertionError(f"should have raised: {bad!r}")
    try:
        next_run("0 0 30 2 *", datetime(2024, 1, 1))
    except ValueError:
        pass
    else:
        raise AssertionError("impossible date should raise")
    print("all checks passed")
