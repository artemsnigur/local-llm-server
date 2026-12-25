"""Minimal line diffs and unified-diff hunks, using only the standard library."""

__all__ = ["diff", "apply", "unified"]


def _lcs_row(a, b):
    """LCS lengths of all of a against every prefix of b."""
    row = [0] * (len(b) + 1)
    for x in a:
        diagonal = 0
        for j, y in enumerate(b, 1):
            old = row[j]
            if x == y:
                row[j] = diagonal + 1
            else:
                left = row[j - 1]
                row[j] = left if left > old else old
            diagonal = old
    return row


def _hirschberg(a, b):
    """Return an LCS as pairs of indices, using linear auxiliary memory."""
    if not a or not b:
        return []
    if len(a) == 1:
        try:
            return [(0, b.index(a[0]))]
        except ValueError:
            return []
    if len(b) == 1:
        try:
            return [(a.index(b[0]), 0)]
        except ValueError:
            return []

    mid = len(a) // 2
    left = _lcs_row(a[:mid], b)
    right = _lcs_row(a[mid:][::-1], b[::-1])

    best_score = -1
    best_k = 0
    for k in range(len(b) + 1):
        score = left[k] + right[len(b) - k]
        if score > best_score:
            best_score = score
            best_k = k

    left_matches = _hirschberg(a[:mid], b[:best_k])
    right_matches = _hirschberg(a[mid:], b[best_k:])
    return left_matches + [
        (i + mid, j + best_k) for i, j in right_matches
    ]


def _myers_matches(a, b, limit=512):
    """Myers' algorithm; None requests the linear-space fallback."""
    n, m = len(a), len(b)
    if not a or not b:
        return []
    if a == b:
        return [(i, i) for i in range(n)]

    # v[k] is the furthest x coordinate on diagonal k = x - y.
    v = {1: 0}
    trace = []
    neg_inf = float("-inf")

    for d in range(n + m + 1):
        if d > limit:
            return None

        for k in range(-d, d + 1, 2):
            if k == -d or (
                k != d and v.get(k - 1, neg_inf) < v.get(k + 1, neg_inf)
            ):
                x = v[k + 1]
            else:
                x = v[k - 1] + 1
            y = x - k

            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            v[k] = x

            if x == n and y == m:
                trace.append(v.copy())
                return _myers_backtrack(trace, d, n, m)

        trace.append(v.copy())

    return None


def _myers_backtrack(trace, distance, n, m):
    x, y = n, m
    matches = []
    neg_inf = float("-inf")

    for d in range(distance, 0, -1):
        v = trace[d - 1]
        k = x - y
        if k == -d or (
            k != d and v.get(k - 1, neg_inf) < v.get(k + 1, neg_inf)
        ):
            previous_k = k + 1
        else:
            previous_k = k - 1

        previous_x = v[previous_k]
        previous_y = previous_x - previous_k

        while x > previous_x and y > previous_y:
            x -= 1
            y -= 1
            matches.append((x, y))

        if x == previous_x:       # insertion
            y -= 1
        else:                     # deletion
            x -= 1

    while x > 0 and y > 0:
        x -= 1
        y -= 1
        matches.append((x, y))

    matches.reverse()
    return matches


def _script_from_matches(a, b, matches):
    script = []
    i = j = 0

    for p, q in matches:
        for line in a[i:p]:
            script.append(("-", line))
        for line in b[j:q]:
            script.append(("+", line))
        script.append((" ", a[p]))
        i = p + 1
        j = q + 1

    for line in a[i:]:
        script.append(("-", line))
    for line in b[j:]:
        script.append(("+", line))
    return script


def diff(a, b):
    """Return a minimal edit script; each change block has '-' before '+'."""
    a = list(a)
    b = list(b)
    if a == b:
        return [(" ", line) for line in a]

    matches = _myers_matches(a, b)
    if matches is None:
        matches = _hirschberg(a, b)
    return _script_from_matches(a, b, matches)


def apply(a, script):
    """Apply an edit script to a, raising ValueError if it does not fit."""
    a = list(a)
    result = []
    i = 0

    for entry in script:
        try:
            op, line = entry
        except (TypeError, ValueError):
            raise ValueError("invalid edit-script entry") from None

        if op not in (" ", "-", "+"):
            raise ValueError("invalid edit operation")

        if op == "+":
            result.append(line)
            continue

        if i >= len(a) or a[i] != line:
            raise ValueError("edit script does not fit the input")
        if op == " ":
            result.append(line)
        i += 1

    if i != len(a):
        raise ValueError("edit script does not consume the input")
    return result


def unified(a, b, context=3):
    """Return unified-diff hunks as (a_start, a_len, b_start, b_len, entries)."""
    if context < 0:
        raise ValueError("context must be non-negative")

    a = list(a)
    b = list(b)
    script = diff(a, b)

    runs = []
    i = 0
    while i < len(script):
        if script[i][0] == " ":
            i += 1
            continue
        start = i
        while i < len(script) and script[i][0] != " ":
            i += 1
        runs.append((start, i))

    if not runs:
        return []

    groups = []
    group = [runs[0]]
    for run in runs[1:]:
        unchanged_between = run[0] - group[-1][1]
        if unchanged_between <= 2 * context:
            group.append(run)
        else:
            groups.append(group)
            group = [run]
    groups.append(group)

    # Prefixes let each hunk's coordinates be computed without rescanning.
    old_prefix = [0]
    new_prefix = [0]
    for op, _ in script:
        old_prefix.append(old_prefix[-1] + (op != "+"))
        new_prefix.append(new_prefix[-1] + (op != "-"))

    hunks = []
    for group in groups:
        start = max(0, group[0][0] - context)
        end = min(len(script), group[-1][1] + context)
        entries = script[start:end]

        old_before = old_prefix[start]
        new_before = new_prefix[start]
        old_len = old_prefix[end] - old_before
        new_len = new_prefix[end] - new_before

        a_start = old_before + 1 if old_len else old_before
        b_start = new_before + 1 if new_len else new_before
        hunks.append((a_start, old_len, b_start, new_len, entries))

    return hunks
