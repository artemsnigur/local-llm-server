from datetime import datetime, timedelta

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4,
    "may": 5, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_WEEKDAYS = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3,
    "thu": 4, "fri": 5, "sat": 6,
}
_DAY = timedelta(days=1)
_NO_MATCH = "no matching run within eight years"


def _cron_value(token, names, low, high):
    key = token.lower()
    if key in names:
        return names[key]
    if not token.isdigit():
        raise ValueError(f"invalid cron value {token!r}")
    value = int(token)
    if not low <= value <= high:
        raise ValueError(f"cron value out of range {token!r}")
    return value


def _cron_field(text, low, high, names=None, sunday=False):
    if not text:
        raise ValueError("empty cron field")
    names = names or {}
    values = set()

    for item in text.split(","):
        if not item:
            raise ValueError("empty item in cron field")

        base, slash, step_text = item.partition("/")
        if slash:
            if not step_text.isdigit() or "/" in step_text:
                raise ValueError(f"invalid step in {item!r}")
            step = int(step_text)
            if step == 0:
                raise ValueError("cron step must be positive")
        else:
            step = 1

        if base == "*":
            first, last = low, high
        elif "-" in base:
            if base.count("-") != 1:
                raise ValueError(f"invalid range {base!r}")
            left, right = base.split("-")
            first = _cron_value(left, names, low, high)
            last = _cron_value(right, names, low, high)
            if first > last:
                raise ValueError(f"reversed range {base!r}")
        else:
            if slash:
                raise ValueError("a step requires '*' or a range")
            first = last = _cron_value(base, names, low, high)

        values.update(range(first, last + 1, step))

    if sunday:
        values = {0 if value == 7 else value for value in values}
    return frozenset(values)


def _parse_expression(expr):
    if not isinstance(expr, str):
        raise ValueError("cron expression must be a string")
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression must have five fields")

    minutes = _cron_field(fields[0], 0, 59)
    hours = _cron_field(fields[1], 0, 23)
    dom = _cron_field(fields[2], 1, 31)
    months = _cron_field(fields[3], 1, 12, _MONTHS)
    dow = _cron_field(fields[4], 0, 7, _WEEKDAYS, sunday=True)

    both_restricted = (
        not fields[2].startswith("*") and not fields[4].startswith("*")
    )
    return minutes, hours, dom, months, dow, both_restricted


def next_run(expr: str, after: datetime) -> datetime:
    minutes, hours, dom, months, dow, both_restricted = _parse_expression(expr)

    try:
        candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    except (OverflowError, ValueError) as exc:
        raise ValueError(_NO_MATCH) from exc

    try:
        deadline = candidate.replace(year=candidate.year + 8)
    except ValueError:
        if (
            candidate.year + 8 <= 9999
            and candidate.month == 2
            and candidate.day == 29
        ):
            deadline = candidate.replace(year=candidate.year + 8, day=28)
        else:
            deadline = None

    first_day = candidate.date()
    day = first_day
    last_day = deadline.date() if deadline is not None else datetime.max.date()
    times = [
        (hour, minute)
        for hour in sorted(hours)
        for minute in sorted(minutes)
    ]
    candidate_time = (candidate.hour, candidate.minute)

    # Iterate at most about 8 years of days, never minutes over the whole span.
    while day <= last_day:
        if day.month in months:
            dom_match = day.day in dom
            dow_match = ((day.weekday() + 1) % 7) in dow

            if both_restricted:
                date_matches = dom_match or dow_match
            else:
                date_matches = dom_match and dow_match

            if date_matches:
                for hour, minute in times:
                    if day == first_day and (hour, minute) < candidate_time:
                        continue
                    result = datetime(
                        day.year, day.month, day.day, hour, minute,
                        tzinfo=candidate.tzinfo,
                    )
                    if deadline is not None and result > deadline:
                        raise ValueError(_NO_MATCH)
                    return result

        try:
            day += _DAY
        except OverflowError:
            break

    raise ValueError(_NO_MATCH)
