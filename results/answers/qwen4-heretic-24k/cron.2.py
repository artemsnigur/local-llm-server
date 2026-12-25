"""Standard-library cron helper: next_run(expr, after) -> datetime.

Expression syntax (5 whitespace separated fields)::

    minute      0-59
    hour        0-23
    day-of-month 1-31
    month       1-12  (or jan..dec, case-insensitive)
    day-of-week  0-7  (0 and 7 both mean Sunday; sun..sat allowed)

Each field accepts: ``*``, ``*/n``, ``a``, ``a-b``, ``a/b``, ``a-b/n``
and comma separated lists of those (``1,15,30``).  Ranges may use
month/weekday names.

Day matching rule: if *both* day-of-month and day-of-week are restricted
(i.e. the field does not start with ``*``) a date matches when **either**
matches; otherwise **both** must match.

Search is done at day/hour granularity (never minute by minute over years),
so it is effectively O(years * months * days) with a tiny constant.
"""

from bisect import bisect_left
from calendar import monthrange
from datetime import datetime, timedelta

__all__ = ["next_run"]

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}

_FIELD_DEFS = (
    ("minute", 0, 59, None, None),
    ("hour", 0, 23, None, None),
    ("day-of-month", 1, 31, None, None),
    ("month", 1, 12, _MONTH_NAMES, None),
    ("day-of-week", 0, 7, _DOW_NAMES, lambda v: 0 if v == 7 else v),
)

_MAX_YEAR_SPAN = 8


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _parse_atom(text, lo, hi, names, field):
    """Parse one numeric or named value -> int in [lo, hi]."""
    tok = text.strip()
    if not tok:
        raise ValueError("empty value in %s field" % field)
    low = tok.lower()
    if names is not None and low in names:
        return names[low]
    if low.isdigit():
        val = int(low)
        if not (lo <= val <= hi):
            raise ValueError(
                "%s value %d out of range %d-%d" % (field, val, lo, hi))
        return val
    raise ValueError("invalid %s value %r" % (field, tok))


def _parse_bounds(body, lo, hi, names, field):
    """Return (start, end) for '*' / 'a' / 'a-b' bodies (end None for 'a')."""
    if "-" in body:
        left, _sep, right = body.partition("-")
        if "-" in right:
            raise ValueError("too many '-' in %s range %r" % (field, body))
        start = _parse_atom(left, lo, hi, names, field)
        end = _parse_atom(right, lo, hi, names, field)
        if start > end:
            raise ValueError("reversed %s range %r" % (field, body))
        return start, end
    return _parse_atom(body, lo, hi, names, field), None


def _parse_field(raw, lo, hi, names, field, normalize=None):
    """Parse one cron field -> (set_of_ints, restricted_flag)."""
    raw = raw.strip()
    if not raw:
        raise ValueError("empty %s field" % field)
    restricted = not raw.startswith("*")
    values = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            raise ValueError("empty element in %s field %r" % (field, raw))

        body = part
        step = 1
        if "/" in part:
            body, _slash, step_text = part.partition("/")
            if "/" in body:
                raise ValueError(
                    "multiple '/' in %s element %r" % (field, part))
            step_text = step_text.strip()
            if not step_text.isdigit():
                raise ValueError("bad step %r in %s field" % (step_text, field))
            step = int(step_text)
            if step < 1:
                raise ValueError("step in %s field must be >= 1" % field)

        body = body.strip()
        if not body:
            raise ValueError("missing range in %s element %r" % (field, part))

        if body == "*":
            start, end = lo, hi
        else:
            start, end = _parse_bounds(body, lo, hi, names, field)
            if end is None:
                end = hi if step > 1 else start

        for value in range(start, end + 1, step):
            values.add(normalize(value) if normalize else value)

    if not values:
        raise ValueError("no values produced by %s field %r" % (field, raw))
    return values, restricted


def _compile(expr):
    """Validate and pre-compute everything needed for matching."""
    if not isinstance(expr, str):
        raise ValueError("cron expression must be a string, got %r" % (expr,))
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(
            "cron expression needs exactly 5 fields, got %d in %r"
            % (len(fields), expr))

    minutes, hours = set(), set()
    dom_set, dow_set = set(), set()
    months = set()
    dom_restricted = dow_restricted = False

    for index, (name, lo, hi, names, normalize) in enumerate(_FIELD_DEFS):
        values, restricted = _parse_field(
            fields[index], lo, hi, names, name, normalize)
        if name == "minute":
            minutes = values
        elif name == "hour":
            hours = values
        elif name == "month":
            months = values
        elif name == "day-of-month":
            dom_set, dom_restricted = values, restricted
        else:
            dow_set, dow_restricted = values, restricted

    return {
        "minutes": sorted(minutes),
        "hours": sorted(hours),
        "months": sorted(months),
        "doms": sorted(dom_set),
        "dom_set": dom_set,
        "dow_set": dow_set,
        "dom_restricted": dom_restricted,
        "dow_restricted": dow_restricted,
    }


# --------------------------------------------------------------------------
# matching
# --------------------------------------------------------------------------

def next_run(expr: str, after: datetime) -> datetime:
    """First minute strictly after ``after`` matching cron ``expr``.

    The returned datetime always has ``second == 0`` and ``microsecond == 0``.
    Raises ``ValueError`` for malformed expressions or when no match exists
    within the next 8 years.
    """
    if not isinstance(after, datetime):
        raise ValueError("after must be a datetime, got %r" % (after,))

    spec = _compile(expr)

    # first candidate minute, strictly after `after`
    base = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    b_year, b_month, b_day = base.year, base.month, base.day
    b_hour, b_min = base.hour, base.minute

    minutes = spec["minutes"]
    hours = spec["hours"]
    first_min = minutes[0]
    months = spec["months"]
    doms = spec["doms"]
    dom_set = spec["dom_set"]
    dow_set = spec["dow_set"]
    both_restricted = spec["dom_restricted"] and spec["dow_restricted"]

    for year in range(b_year, b_year + _MAX_YEAR_SPAN + 1):
        for month in months:
            if year < b_year or (year == b_year and month < b_month):
                continue
            last_day = monthrange(year, month)[1]
            for dom in doms:
                if dom > last_day:
                    break
                if year == b_year and month == b_month and dom < b_day:
                    continue

                # cron day-of-week: 0 = Sunday
                cron_dow = (datetime(year, month, dom).weekday() + 1) % 7
                in_dom = dom in dom_set
                in_dow = cron_dow in dow_set
                if in_dom and in_dow:
                    matched = True
                elif both_restricted and (in_dom or in_dow):
                    matched = True
                else:
                    matched = False
                if not matched:
                    continue

                same_day = (year == b_year and month == b_month and dom == b_day)
                for hour in hours:
                    if same_day and hour < b_hour:
                        continue
                    if same_day and hour == b_hour:
                        idx = bisect_left(minutes, b_min)
                        if idx >= len(minutes):
                            break  # today is exhausted
                        minute = minutes[idx]
                    else:
                        minute = first_min
                    return after.replace(
                        year=year, month=month, day=dom,
                        hour=hour, minute=minute,
                        second=0, microsecond=0)

    raise ValueError(
        "cron expression %r has no match within %d years of %s"
        % (expr, _MAX_YEAR_SPAN, after))


# --------------------------------------------------------------------------
# demo / smoke test
# --------------------------------------------------------------------------

if __name__ == "__main__":
    tests = [
        ("* * * * *", datetime(2024, 5, 15, 10, 30, 15),
         datetime(2024, 5, 15, 10, 31)),
        ("0 9 * * *", datetime(2024, 5, 15, 9, 0),
         datetime(2024, 5, 16, 9, 0)),
        ("*/15 * * * *", datetime(2024, 5, 15, 10, 7),
         datetime(2024, 5, 15, 10, 15)),
        ("30 14 1 * *", datetime(2024, 6, 1, 14, 30),
         datetime(2024, 7, 1, 14, 30)),
        ("0 12 MON-FRI", datetime(2024, 5, 17, 12, 0),   # Friday
         datetime(2024, 5, 20, 12, 0)),                 # Monday
        ("0 12 * jan-mar", datetime(2024, 4, 1, 0, 0),
         datetime(2025, 1, 1, 12, 0)),
        ("0 0 13 * fri", datetime(2024, 2, 1, 0, 0),
         datetime(2024, 2, 13, 0, 0)),
        ("0 8 1-7,15-21 * 1", datetime(2024, 3, 9, 8, 0),
         datetime(2024, 4, 15, 8, 0)),
    ]
    for expr, when, expected in tests:
        got = next_run(expr, when)
        assert got == expected, (expr, when, got, expected)
    print("all demo checks passed")
    try:
        next_run("0 0 30 2 *", datetime(2024, 1, 1))
    except ValueError as exc:
        print("expected failure:", exc)
