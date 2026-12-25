"""Next-run calculation for five-field cron expressions."""

from datetime import datetime, timedelta

_MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4,
    "may": 5, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_WEEKDAY_NAMES = {
    "sun": 0, "mon": 1, "tue": 2, "wed": 3,
    "thu": 4, "fri": 5, "sat": 6,
}


def _parse_value(text, low, high, names):
    if names is not None:
        value = names.get(text.lower())
        if value is not None:
            return value
    if not text.isdigit():
        raise ValueError(f"invalid cron value: {text!r}")
    value = int(text)
    if not low <= value <= high:
        raise ValueError(f"cron value out of range: {text!r}")
    return value


def _parse_field(text, low, high, names=None, modulo=None):
    if not text:
        raise ValueError("empty cron field")
    values = set()
    for item in text.split(","):
        if not item or item.count("/") > 1:
            raise ValueError(f"malformed cron field item: {item!r}")

        if "/" in item:
            base, step_text = item.split("/", 1)
            if not step_text.isdigit():
                raise ValueError(f"invalid cron step: {step_text!r}")
            step = int(step_text)
            if step == 0:
                raise ValueError("cron step must be positive")
        else:
            base, step = item, 1

        if base == "*":
            first, last = low, high
        elif "-" in base:
            if base.count("-") != 1:
                raise ValueError(f"malformed cron range: {base!r}")
            first_text, last_text = base.split("-")
            first = _parse_value(first_text, low, high, names)
            last = _parse_value(last_text, low, high, names)
            if first > last:
                raise ValueError(f"reversed cron range: {base!r}")
        else:
            if "/" in item:
                raise ValueError("steps require '*' or a range")
            first = last = _parse_value(base, low, high, names)

        for value in range(first, last + 1, step):
            values.add(value if modulo is None else value % modulo)
    return values


def next_run(expr: str, after: datetime) -> datetime:
    if not isinstance(expr, str):
        raise ValueError("cron expression must be a string")
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("cron expression must have five fields")

    minutes = _parse_field(fields[0], 0, 59)
    hours = _parse_field(fields[1], 0, 23)
    dom_values = _parse_field(fields[2], 1, 31)
    months = _parse_field(fields[3], 1, 12, _MONTH_NAMES)
    dow_values = _parse_field(fields[4], 0, 7, _WEEKDAY_NAMES, modulo=7)

    dom_restricted = not fields[2].startswith("*")
    dow_restricted = not fields[4].startswith("*")
    times = sorted((hour, minute) for hour in hours for minute in minutes)

    try:
        start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    except OverflowError as exc:
        raise ValueError("no matching time within 8 years") from exc

    try:
        end = after.replace(year=after.year + 8)
    except (ValueError, OverflowError):
        end = datetime.max.replace(tzinfo=after.tzinfo)

    day = start.date()
    last_day = end.date()
    one_day = timedelta(days=1)

    while day <= last_day:
        if day.month in months:
            dom_match = day.day in dom_values
            cron_dow = (day.weekday() + 1) % 7
            dow_match = cron_dow in dow_values

            if dom_restricted and dow_restricted:
                day_matches = dom_match or dow_match
            else:
                day_matches = dom_match and dow_match

            if day_matches:
                for hour, minute in times:
                    candidate = datetime(
                        day.year, day.month, day.day,
                        hour, minute, tzinfo=after.tzinfo,
                    )
                    if candidate < start or candidate > end:
                        continue
                    return candidate

        if day == last_day:
            break
        day += one_day

    raise ValueError("no matching time within 8 years")
