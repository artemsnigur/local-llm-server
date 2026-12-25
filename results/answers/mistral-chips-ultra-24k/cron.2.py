from bisect import bisect_left
from datetime import datetime, timedelta


_MONTH_NAMES = {
    name: number
    for number, name in enumerate(
        "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1
    )
}
_DOW_NAMES = {
    name: number
    for number, name in enumerate("sun mon tue wed thu fri sat".split())
}


def _field_value(token, low, high, names):
    token = token.lower()
    if token in names:
        value = names[token]
    else:
        if not token or not token.isdigit():
            raise ValueError("malformed cron field")
        value = int(token)
    if not low <= value <= high:
        raise ValueError("cron field value out of range")
    return value


def _parse_field(field, low, high, names=None, weekday=False):
    names = names or {}
    values = set()

    for item in field.split(","):
        if not item:
            raise ValueError("malformed cron list")

        stepped = False
        step = 1
        if "/" in item:
            if item.count("/") != 1:
                raise ValueError("malformed cron step")
            item, step_text = item.split("/")
            stepped = True
            if not step_text or not step_text.isdigit():
                raise ValueError("malformed cron step")
            step = int(step_text)
            if step == 0:
                raise ValueError("zero cron step")

        if item == "*":
            first, last = low, high
        elif "-" in item:
            if item.count("-") != 1:
                raise ValueError("malformed cron range")
            first_text, last_text = item.split("-")
            first = _field_value(first_text, low, high, names)
            last = _field_value(last_text, low, high, names)
            if first > last:
                raise ValueError("reversed cron range")
        else:
            if stepped:
                raise ValueError("step requires '*' or a range")
            first = last = _field_value(item, low, high, names)

        if first < low or last > high:
            raise ValueError("cron field value out of range")

        if stepped:
            values.update(range(first, last + 1, step))
        else:
            values.update(range(first, last + 1))

    if weekday:
        # Both 0 and 7 denote Sunday; internally use 0.
        values = {0 if value == 7 else value for value in values}
    return values


def next_run(expr: str, after: datetime) -> datetime:
    try:
        fields = expr.split()
    except AttributeError:
        raise ValueError("cron expression must be a string") from None
    if len(fields) != 5:
        raise ValueError("cron expression must have five fields")

    minute_field, hour_field, dom_field, month_field, dow_field = fields

    # The startswith('*') test is part of the cron DOM/DOW OR rule.
    dom_restricted = not dom_field.startswith("*")
    dow_restricted = not dow_field.startswith("*")

    minutes = _parse_field(minute_field, 0, 59)
    hours = _parse_field(hour_field, 0, 23)
    dom_values = _parse_field(dom_field, 1, 31)
    months = _parse_field(month_field, 1, 12, _MONTH_NAMES)
    dow_values = _parse_field(dow_field, 0, 7, _DOW_NAMES, weekday=True)

    # At most 24 * 60 entries; sorting once makes each matching day O(log n).
    minute_of_day_values = sorted(
        hour * 60 + minute
        for hour in hours
        for minute in minutes
    )

    # The result is on a whole-minute boundary and is strictly after `after`.
    start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    start_date = start.date()
    start_minute = start.hour * 60 + start.minute
    one_day = timedelta(days=1)

    # Eight 366-day years also covers the long leap-year gaps (e.g. 2096->2104).
    # Iterating days, rather than minutes, keeps even impossible expressions fast.
    for offset in range(8 * 366 + 1):
        try:
            current_date = start_date + timedelta(days=offset)
        except OverflowError:
            break

        if current_date.month in months:
            dom_matches = current_date.day in dom_values
            cron_dow = (current_date.weekday() + 1) % 7
            dow_matches = cron_dow in dow_values

            if dom_restricted and dow_restricted:
                date_matches = dom_matches or dow_matches
            else:
                date_matches = dom_matches and dow_matches

            if date_matches and minute_of_day_values:
                if current_date == start_date:
                    index = bisect_left(
                        minute_of_day_values, start_minute
                    )
                else:
                    index = 0

                if index < len(minute_of_day_values):
                    minute_of_day = minute_of_day_values[index]
                    candidate = after.replace(
                        year=current_date.year,
                        month=current_date.month,
                        day=current_date.day,
                        hour=minute_of_day // 60,
                        minute=minute_of_day % 60,
                        second=0,
                        microsecond=0,
                    )
                    if candidate > after:
                        return candidate

    raise ValueError("no matching cron time within eight years")
