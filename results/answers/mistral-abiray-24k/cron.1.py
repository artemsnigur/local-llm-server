import re
from bisect import bisect_left
from datetime import datetime, timedelta

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4,
    "may": 5, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_DOW_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3,
    "thu": 4, "fri": 5, "sat": 6,
}


def _parse_value(text, low, high, names):
    if names is not None and text.lower() in names:
        return names[text.lower()]
    if re.fullmatch(r"[0-9]+", text) is None:
        raise ValueError("invalid cron value: %r" % text)
    value = int(text)
    if not low <= value <= high:
        raise ValueError("cron value out of range: %r" % text)
    return value


def _parse_field(text, low, high, names=None):
    values = set()
    for item in text.split(","):
        if not item:
            raise ValueError("empty cron list item")

        base = item
        step = 1
        has_step = False
        if "/" in item:
            if item.count("/") != 1:
                raise ValueError("malformed cron step")
            base, step_text = item.split("/")
            if re.fullmatch(r"[0-9]+", step_text) is None:
                raise ValueError("malformed cron step")
            step = int(step_text)
            if step == 0:
                raise ValueError("cron step must be positive")
            has_step = True

        if base == "*":
            first, last = low, high
        elif "-" in base:
            if base.count("-") != 1:
                raise ValueError("malformed cron range")
            first_text, last_text = base.split("-")
            first = _parse_value(first_text, low, high, names)
            last = _parse_value(last_text, low, high, names)
            if first > last:
                raise ValueError("reversed cron range")
        else:
            if has_step:
                raise ValueError("steps require '*' or a range")
            first = last = _parse_value(base, low, high, names)

        values.update(range(first, last + 1, step))

    if not values:
        raise ValueError("empty cron field")
    return values


def _eight_years_later(value):
    year = value.year + 8
    if year > 9999:
        return datetime.max.replace(tzinfo=value.tzinfo)
    try:
        return value.replace(year=year)
    except ValueError:
        # February 29 in a non-leap target year.
        return value.replace(year=year, month=2, day=28)


def next_run(expr: str, after: datetime) -> datetime:
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression must have five fields")

    minute_text, hour_text, dom_text, month_text, dow_text = fields
    minutes = _parse_field(minute_text, 0, 59)
    hours = _parse_field(hour_text, 0, 23)
    days_of_month = _parse_field(dom_text, 1, 31)
    months = _parse_field(month_text, 1, 12, _MONTH_NAMES)
    days_of_week = {
        0 if value == 7 else value
        for value in _parse_field(dow_text, 0, 7, _DOW_NAMES)
    }

    dom_restricted = not dom_text.startswith("*")
    dow_restricted = not dow_text.startswith("*")

    # Every possible time of day, in order, for bisect-based lookup.
    times = sorted(hour * 60 + minute for hour in hours for minute in minutes)

    try:
        # The next possible minute boundary, always strictly after `after`.
        start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = _eight_years_later(after)
    except (OverflowError, ValueError):
        raise ValueError("no matching run within 8 years") from None

    first_day = start.date()
    day = first_day
    last_day = limit.date()

    # At most about 2,923 days are examined; minutes are handled by bisect.
    while day <= last_day:
        if day.month in months:
            dom_match = day.day in days_of_month
            cron_dow = (day.weekday() + 1) % 7  # Sunday is 0.
            dow_match = cron_dow in days_of_week

            if dom_restricted and dow_restricted:
                date_match = dom_match or dow_match
            else:
                date_match = dom_match and dow_match

            if date_match:
                if day == first_day:
                    threshold = start.hour * 60 + start.minute
                    index = bisect_left(times, threshold)
                else:
                    index = 0

                if index < len(times):
                    minute_of_day = times[index]
                    candidate = datetime(
                        day.year, day.month, day.day,
                        minute_of_day // 60, minute_of_day % 60,
                        tzinfo=after.tzinfo,
                    )
                    if after < candidate <= limit:
                        return candidate

        if day == last_day:
            break
        day += timedelta(days=1)

    raise ValueError("no matching run within 8 years")
