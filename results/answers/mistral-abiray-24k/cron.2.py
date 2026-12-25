from datetime import datetime, time, timedelta

_MONTH_NAMES = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun",
         "jul", "aug", "sep", "oct", "nov", "dec"),
        1,
    )
}
_DOW_NAMES = {
    name: number
    for number, name in enumerate(
        ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
    )
}


def _parse_value(token, low, high, names):
    if names is not None:
        named_value = names.get(token.lower())
        if named_value is not None:
            return named_value
    if not token.isdigit():
        raise ValueError(f"invalid cron value: {token!r}")
    value = int(token)
    if not low <= value <= high:
        raise ValueError(f"cron value out of range: {token!r}")
    return value


def _parse_field(text, low, high, names=None, sunday=False):
    if not text:
        raise ValueError("empty cron field")
    parts = text.split(",")
    if any(not part for part in parts):
        raise ValueError(f"invalid cron field: {text!r}")

    values = set()
    for part in parts:
        slash_count = part.count("/")
        step = 1
        if slash_count:
            if slash_count != 1:
                raise ValueError(f"invalid cron field item: {part!r}")
            base, step_text = part.split("/")
            if not step_text.isdigit():
                raise ValueError(f"invalid cron step: {part!r}")
            step = int(step_text)
            if step <= 0:
                raise ValueError(f"invalid cron step: {part!r}")
        else:
            base = part

        if base == "*":
            # A wildcard is a standalone field item, not part of a list.
            if len(parts) != 1:
                raise ValueError(f"invalid cron field: {text!r}")
            first, last = low, high
        elif base.count("-") == 1:
            left, right = base.split("-")
            first = _parse_value(left, low, high, names)
            last = _parse_value(right, low, high, names)
            if first > last:
                raise ValueError(f"invalid cron range: {part!r}")
        elif "-" in base:
            raise ValueError(f"invalid cron range: {part!r}")
        else:
            # The supported step forms are */n and a-b/n.
            if slash_count:
                raise ValueError(f"invalid cron step: {part!r}")
            first = last = _parse_value(base, low, high, names)

        for value in range(first, last + 1, step):
            if sunday and value == 7:
                value = 0
            values.add(value)

    return values


def _eight_year_limit(value):
    target_year = value.year + 8
    if target_year > 9999:
        return datetime.max.replace(tzinfo=value.tzinfo)
    try:
        return value.replace(year=target_year)
    except ValueError:
        # February 29 in a non-leap target year.
        return value.replace(year=target_year, day=28)


def next_run(expr: str, after: datetime) -> datetime:
    if not isinstance(expr, str):
        raise ValueError("cron expression must be a string")
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression must have five fields")

    minute_text, hour_text, dom_text, month_text, dow_text = fields
    minutes = _parse_field(minute_text, 0, 59)
    hours = _parse_field(hour_text, 0, 23)
    days_of_month = _parse_field(dom_text, 1, 31)
    months = _parse_field(month_text, 1, 12, _MONTH_NAMES)
    days_of_week = _parse_field(
        dow_text, 0, 7, _DOW_NAMES, sunday=True
    )

    dom_restricted = not dom_text.startswith("*")
    dow_restricted = not dow_text.startswith("*")
    either_day_matches = dom_restricted and dow_restricted

    # Precompute times so the search iterates days, not minutes.
    times = [
        (hour, minute)
        for hour in sorted(hours)
        for minute in sorted(minutes)
    ]

    try:
        # This is the first minute boundary strictly after `after`.
        start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    except (OverflowError, ValueError):
        raise ValueError("no matching run within 8 years") from None

    limit = _eight_year_limit(after)
    last_day = limit.date()
    day = start.date()
    tzinfo = start.tzinfo
    one_day = timedelta(days=1)

    while day <= last_day:
        if day.month in months:
            dom_match = day.day in days_of_month
            cron_dow = (day.weekday() + 1) % 7  # Sunday is 0.
            dow_match = cron_dow in days_of_week
            if either_day_matches:
                day_matches = dom_match or dow_match
            else:
                day_matches = dom_match and dow_match

            if day_matches:
                for hour, minute in times:
                    candidate = datetime.combine(
                        day, time(hour, minute), tzinfo=tzinfo
                    )
                    if after < candidate <= limit:
                        return candidate

        if day == last_day:
            break
        day += one_day

    raise ValueError("no matching run within 8 years")
