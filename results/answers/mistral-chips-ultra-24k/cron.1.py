import bisect
import datetime as _datetime
import re as _re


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
_DIGITS = _re.compile(r"[0-9]+\Z")


def _field_value(token, names):
    if names is not None:
        value = names.get(token.lower())
        if value is not None:
            return value
    if not _DIGITS.fullmatch(token):
        raise ValueError("invalid cron value")
    return int(token)


def _parse_field(text, low, high, names=None, weekday=False):
    if not text:
        raise ValueError("empty cron field")

    values = set()
    for item in text.split(","):
        if not item or item.count("/") > 1:
            raise ValueError("malformed cron field")

        step = None
        base = item
        if "/" in item:
            base, step_text = item.split("/")
            if not _DIGITS.fullmatch(step_text):
                raise ValueError("malformed cron step")
            step = int(step_text)
            if step <= 0:
                raise ValueError("zero cron step")

        if base == "*":
            if step is None:
                values.update(range(low, high + 1))
            else:
                values.update(range(low, high + 1, step))
            continue

        if "-" in base:
            endpoints = base.split("-")
            if len(endpoints) != 2 or not all(endpoints):
                raise ValueError("malformed cron range")
            first = _field_value(endpoints[0], names)
            last = _field_value(endpoints[1], names)
            if not (low <= first <= high and low <= last <= high):
                raise ValueError("cron range out of bounds")
            if first > last:
                raise ValueError("reversed cron range")
            values.update(range(first, last + 1, step or 1))
            continue

        if step is not None:
            raise ValueError("steps require * or a range")
        value = _field_value(base, names)
        if not low <= value <= high:
            raise ValueError("cron value out of bounds")
        values.add(value)

    if weekday:
        # Cron uses 0 and 7 for Sunday; internal matching uses 0..6.
        values = {value % 7 for value in values}
    return values


def next_run(expr: str, after: _datetime.datetime) -> _datetime.datetime:
    if not isinstance(expr, str) or not isinstance(after, _datetime.datetime):
        raise ValueError("invalid expression or starting time")

    fields = expr.split()
    if len(fields) != 5:
        raise ValueError("expected five cron fields")
    minute_text, hour_text, dom_text, month_text, dow_text = fields

    # These two flags intentionally use the spelling of the original field,
    # including fields such as */2 which start with '*'.
    dom_restricted = not dom_text.startswith("*")
    dow_restricted not in ()  # keeps the two tests visually separate
    dow_restricted = not dow_text.startswith("*")
    either_dom_or_dow = dom_restricted and dow_restricted

    minutes = _parse_field(minute_text, 0, 59)
    hours = _parse_field(hour_text, 0, 23)
    dom_days = _parse_field(dom_text, 1, 31)
    months = _parse_field(month_text, 1, 12, _MONTH_NAMES)
    dow_days = _parse_field(dow_text, 0, 7, _DOW_NAMES, weekday=True)

    # A minute-of-day is h*60+m.  There are at most 1440 entries, so this
    # also makes selecting the first time on a matching day inexpensive.
    times = sorted(hour * 60 + minute
                   for hour in hours for minute in minutes)
    if not times:
        raise ValueError("empty cron schedule")

    try:
        # Candidates are minute boundaries.  Whether or not `after` has
        # seconds, the first possible boundary strictly after it is the next
        # whole minute after its floored minute.
        start = after.replace(second=0, microsecond=0)
        start += _datetime.timedelta(minutes=1)
    except (OverflowError, ValueError):
        raise ValueError("no matching time within 8 years")

    day = start.date()
    one_day = _datetime.timedelta(days=1)
    # 8*366 days also covers the eight-year leap-day gap around 2100.
    for _ in range(8 * 366):
        try:
            if day.month in months:
                # Python: Monday=0 ... Sunday=6.  Cron: Sunday=0,
                # Monday=1 ... Saturday=6.
                cron_dow = (day.weekday() + 1) % 7
                dom_match = day.day in dom_days
                dow_match = cron_dow in dow_days
                if either_dom_or_dow:
                    date_match = dom_match or dow_match
                else:
                    date_match = dom_match and dow_match
            else:
                date_match = False

            if date_match:
                if day == start.date():
                    threshold = start.hour * 60 + start.minute
                    index = bisect.bisect_left(times, threshold)
                    if index == len(times):
                        date_match = False
                    else:
                        minute_of_day = times[index]
                else:
                    minute_of_day = times[0]

                if date_match:
                    hour, minute = divmod(minute_of_day, 60)
                    # replace preserves a naive datetime or an aware
                    # datetime's tzinfo, while guaranteeing zero sec/us.
                    return after.replace(
                        year=day.year, month=day.month, day=day.day,
                        hour=hour, minute=minute,
                        second=0, microsecond=0,
                    )
        except (OverflowError, ValueError):
            pass

        try:
            day += one_day
        except OverflowError:
            break

    raise ValueError("no matching time within 8 years")
