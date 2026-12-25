"""next_run -- find the next minute that matches a 5-field cron expression.

Supported expression syntax (whitespace separated, exactly 5 fields):

    minute hour day-of-month month day-of-week

    minute       0-59
    hour         0-23
    day-of-month 1-31
    month        1-12  or jan..dec (case-insensitive)
    day-of-week  0-7   (0 and 7 both mean Sunday) or sun..sat (case-insensitive)

Each field accepts: "*", "n", "a-b", "a,b,c" and the stepped forms "*/n"
and "a-b/n" (a single value with "/n" means "n..max/n").  Names work inside
ranges too ("mon-fri", "jan-mar").  Reversed ranges ("fri-mon", "22-2")
wrap around.

Classic cron day matching rules: when BOTH day-of-month and day-of-week are
restricted (field does not start with "*"), a date matches if EITHER matches;
otherwise both must match.

The search never walks minute by minute: it steps year -> month -> day and
picks the first matching hour/minute directly, so at most ~9 years of days
are examined.  ValueError is raised for malformed / out-of-range expressions
and when nothing matches within 8 years.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta

__all__ = ["next_run", "parse_cron", "CronSpec"]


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

_WEEKDAY_NAMES = {
    "sun": 0, "sunday": 0,
    "mon": 1, "monday": 1,
    "tue": 2, "tues": 2, "tuesday": 2,
    "wed": 3, "wednesday": 3,
    "thu": 4, "thur": 4, "thurs": 4, "thursday": 4,
    "fri": 5, "friday": 5,
    "sat": 6, "saturday": 6,
}

# (name, low, high, names-map)
_FIELDS = (
    ("minute", 0, 59, None),
    ("hour", 0, 23, None),
    ("day-of-month", 1, 31, None),
    ("month", 1, 12, _MONTH_NAMES),
    ("day-of-week", 0, 7, _WEEKDAY_NAMES),
)


class CronSpec:
    """Parsed cron expression."""

    __slots__ = (
        "minutes", "hours", "days_of_month", "months", "days_of_week",
        "dom_restricted", "dow_restricted", "raw",
    )

    def __init__(self, raw, minutes, hours, days_of_month, months, days_of_week,
                 dom_restricted, dow_restricted):
        self.raw = raw
        self.minutes = minutes
        self.hours = hours
        self.days_of_month = days_of_month
        self.months = months
        self.days_of_week = days_of_week
        self.dom_restricted = dom_restricted
        self.dow_restricted = dow_restricted

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (f"CronSpec({self.raw!r}, minutes={sorted(self.minutes)}, "
                f"hours={sorted(self.hours)}, dom={sorted(self.days_of_month)}, "
                f"months={sorted(self.months)}, dow={sorted(self.days_of_week)}, "
                f"dom_restricted={self.dom_restricted}, "
                f"dow_restricted={self.dow_restricted})")


def _endpoint(token: str, lo: int, hi: int, names, field: str) -> int:
    text = token.strip().lower()
    if not text:
        raise ValueError(f"empty value in {field} field")
    if names is not None and text in names:
        return names[text]
    try:
        value = int(text, 10)
    except ValueError:
        raise ValueError(f"invalid {field} value {token.strip()!r}") from None
    if not lo <= value <= hi:
        raise ValueError(
            f"{field} value {value} out of range {lo}-{hi}")
    return value


def _parse_field(raw: str, lo: int, hi: int, names, field: str):
    """Return (frozenset of values, starts_with_star)."""
    raw = raw.strip()
    if not raw:
        raise ValueError(f"empty {field} field")
    star = raw.startswith("*")
    values = set()

    for part in raw.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"empty list item in {field} field: {raw!r}")

        if "/" in part:
            base, _, step_text = part.partition("/")
            step_text = step_text.strip()
            try:
                step = int(step_text, 10)
            except ValueError:
                raise ValueError(
                    f"invalid step {step_text!r} in {field} field") from None
            if step < 1:
                raise ValueError(f"step must be >= 1 in {field} field: {raw!r}")

            base = base.strip()
            if base == "*":
                a, b = lo, hi
            elif "-" in base:
                left, _, right = base.partition("-")
                a = _endpoint(left, lo, hi, names, field)
                b = _endpoint(right, lo, hi, names, field)
            else:
                a = _endpoint(base, lo, hi, names, field)
                b = hi

            if a <= b:
                v = a
                while v <= b:
                    values.add(v)
                    v += step
            else:  # wrap-around range
                v = a
                while v <= hi:
                    values.add(v)
                    v += step
                v = lo
                while v <= b:
                    values.add(v)
                    v += step
        elif part == "*":
            values.update(range(lo, hi + 1))
        elif "-" in part:
            left, _, right = part.partition("-")
            a = _endpoint(left, lo, hi, names, field)
            b = _endpoint(right, lo, hi, names, field)
            if a <= b:
                values.update(range(a, b + 1))
            else:  # wrap-around range
                values.update(range(a, hi + 1))
                values.update(range(lo, b + 1))
        else:
            values.add(_endpoint(part, lo, hi, names, field))

    return frozenset(values), star


def parse_cron(expr: str) -> CronSpec:
    """Parse a 5-field cron expression, raising ValueError when malformed."""
    if not isinstance(expr, str):
        raise TypeError("cron expression must be a string")
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(
            f"cron expression needs exactly 5 fields, got {len(fields)}: {expr!r}")

    parsed = [_parse_field(raw, lo, hi, names, name)
              for raw, (name, lo, hi, names) in zip(fields, _FIELDS)]

    minutes, _ = parsed[0]
    hours, _ = parsed[1]
    days_of_month, dom_star = parsed[2]
    months, _ = parsed[3]
    dow_raw, dow_star = parsed[4]
    days_of_week = frozenset(v % 7 for v in dow_raw)  # 7 -> 0 (Sunday)

    return CronSpec(expr, minutes, hours, days_of_month, months, days_of_week,
                    not dom_star and False or (not dom_star), dow_star) if False else \
        CronSpec(expr, minutes, hours, days_of_month, months, days_of_week,
                 not dom_star, dow_star)


def next_run(expr: str, after: datetime) -> datetime:
    """First minute strictly after ``after`` matching cron ``expr``.

    The returned datetime has seconds and microseconds equal to 0 and is
    strictly greater than ``after``.  Raises ValueError for bad expressions
    or if no matching minute exists within 8 years.
    """
    spec = parse_cron(expr)
    if not isinstance(after, datetime):
        raise TypeError("after must be a datetime")

    # First candidate minute boundary strictly after `after`.
    start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)

    minutes = sorted(spec.minutes)
    hours = sorted(spec.hours)
    months = sorted(spec.months)
    months_set = spec.months
    doms = spec.days_of_month
    dows = spec.days_of_week
    dom_star = spec.dom_restricted is False and not spec.dom_restricted  # placeholder
    dom_star = not spec.dom_restricted
    dow_star = not spec.dow_restricted
    both_restricted = spec.dom_restricted and spec.dow_restricted

    first_minute = minutes[0]
    first_hour = hours[0]
    start_year, start_month, start_day = start.year, start.month, start.day
    start_hour, start_minute = start.hour, start.minute

    for year in range(start_year, start_year + 9):
        if year not in months_set:
            continue
        for month in months:
            n_days = calendar.monthrange(year, month)[1]
            w0 = calendar.weekday(year, month, 1)  # Monday == 0
            same_day = (year == start_year and month == start_month)
            for day in range(1, n_days + 1):
                if dom_star and dow_star:
                    ok = True
                elif dom_star:
                    ok = ((w0 + day) % 7) in dows
                elif dow_star:
                    ok = day in doms
                elif both_restricted:
                    ok = day in doms or ((w0 + day) % 7) in dows
                else:
                    ok = False
                if not ok:
                    continue

                if same_day and day == start_day:
                    for h in hours:
                        if h > start_hour:
                            return datetime(year, month, day, h, first_minute)
                        if h == start_hour:
                            for m in minutes:
                                if m > start_minute:
                                    return datetime(year, month, day, h, m)
                    continue
                return datetime(year, month, day, first_hour, first_minute)

    raise ValueError(
        f"no minute matching {expr!r} within 8 years after {after!r}")


if __name__ == "__main__":  # minimal self-test
    dt = datetime

    assert next_run("* * * * *", dt(2024, 1, 15, 10, 30, 45)) == dt(2024, 1, 15, 10, 31)
    assert next_run("* * * * *", dt(2024, 1, 15, 10, 30, 0)) == dt(2024, 1, 15, 10, 31)
    assert next_run("0 9 * * 1-5", dt(2024, 1, 13, 12, 0)) == dt(2024, 1, 15, 9, 0)
    assert next_run("*/15 * * * *", dt(2024, 1, 1, 0, 5)) == dt(2024, 1, 1, 0, 15)
    assert next_run("*/15 * * * *", dt(2024, 1, 1, 0, 45)) == dt(2024, 1, 1, 1, 0)
    assert next_run("30 4 * jan-mar mon-fri", dt(2024, 3, 10, 8, 0)) == dt(2024, 3, 11, 4, 30)
    # dom OR dow when both restricted
    assert next_run("* * 13 * 5", dt(2024, 1, 1, 12, 0)) == dt(2024, 1, 5, 0, 0)
    assert next_run("0 12 13 * 5", dt(2024, 1, 1, 12, 30)) == dt(2024, 1, 5, 12, 0)
    # both restricted, dom matches first
    assert next_run("0 12 3 * 5", dt(2024, 1, 1, 12, 30)) == dt(2024, 1, 3, 12, 0)
    # Sunday as 0 and 7
    assert next_run("0 0 * * 0", dt(2024, 1, 6, 1, 0)) == dt(2024, 1, 7, 0, 0)
    assert next_run("0 0 * * 7", dt(2024, 1, 6, 1, 0)) == dt(2024, 1, 7, 0, 0)
    # leap day, within 8 years
    assert next_run("0 0 29 2 *", dt(2024, 3, 1, 0, 0)) == dt(2028, 2, 29, 0, 0)
    # wrap-around ranges
    assert next_run("0 22-2 * * *", dt(2024, 1, 1, 12, 0)) == dt(2024, 1, 1, 22, 0)
    assert next_run("0 22-2 * * *", dt(2024, 1, 1, 23, 30)) == dt(2024, 1, 2, 0, 0)
    # mixed names in ranges and steps
    assert next_run("0 0 1-jan/2 * *", dt(2024, 6, 1, 0, 0)) == dt(2025, 1, 1, 0, 0)

    def _bad(expr, when=dt(2024, 1, 1, 0, 0)):
        try:
            next_run(expr, when)
        except ValueError:
            return True
        return False

    for bad in ("* * * *", "* * * * * *", "61 * * * *", "* 24 * * *",
                "* * 32 * *", "* * 0 * *", "* * * 13 *", "* * * * 8",
                "*/0 * * * *", "5-2-9 * * * *", "* * * jan *", "* * * * monX",
                "*/ * * * *", "* * * * 1-", ",* * * * *"):
        assert _bad(bad), bad

    # nothing matches ever -> ValueError
    assert _bad("0 0 30 2 *")

    print("all self-tests passed")
