"""Minimal line-based edit scripts and unified hunks."""

def _backtrack(a, b, trace):
    x, y = len(a), len(b)
    reversed_script = []

    for d in range(len(trace) - 1, 0, -1):
        v = trace[d - 1]
        k = x - y
        if k == -d or (k != d and v[k - 1] < v[k + 1]):
            previous_k = k + 1
        else:
            previous_k = k - 1

        previous_x = v[previous_k]
        previous_y = previous_x - previous_k

        while x > previous_x and y > previous_y:
            x -= 1
            y -= 1
            reversed_script.append((" ", a[x]))

        if x == previous_x:
            y -= 1
            reversed_script.append(("+", b[y]))
        else:
            x -= 1
            reversed_script.append(("-", a[x]))

    while x > 0 and y > 0:
        x -= 1
        y -= 1
        reversed_script.append((" ", a[x]))

    reversed_script.reverse()
    return reversed_script


def diff(a, b):
    """Return a minimal edit script; within each change run, '-' precedes '+'."""
    if a == b:
        return [(" ", line) for line in a]

    n, m = len(a), len(b)
    v = {1: 0}
    trace = []

    # Myers' O((n + m) * D) algorithm, where D is the edit distance.
    for d in range(n + m + 1):
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v[k - 1] < v[k + 1]):
                x = v[k + 1]
            else:
                x = v[k - 1] + 1
            y = x - k

            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1

            v[k] = x
            if x >= n and y >= m:
                trace.append(v.copy())
                raw = _backtrack(a, b, trace)

                # Reorder each maximal run of changes without changing its
                # effect: all deletions first, then all insertions.
                script = []
                i = 0
                while i < len(raw):
                    if raw[i][0] == " ":
                        script.append(raw[i])
                        i += 1
                        continue

                    j = i
                    deletions = []
                    insertions = []
                    while j < len(raw) and raw[j][0] != " ":
                        if raw[j][0] == "-":
                            deletions.append(raw[j])
                        else:
                            insertions.append(raw[j])
                        j += 1
                    script.extend(deletions)
                    script.extend(insertions)
                    i = j
                return script

        trace.append(v.copy())

    raise AssertionError("Myers diff failed")


def apply(a, script):
    """Apply an edit script to a, or raise ValueError if it does not fit."""
    result = []
    position = 0

    for entry in script:
        try:
            op, line = entry
        except (TypeError, ValueError):
            raise ValueError("invalid edit script entry") from None

        if op == " ":
            if position >= len(a) or a[position] != line:
                raise ValueError("unchanged line does not match a")
            result.append(a[position])
            position += 1
        elif op == "-":
            if position >= len(a) or a[position] != line:
                raise ValueError("deleted line does not match a")
            position += 1
        elif op == "+":
            result.append(line)
        else:
            raise ValueError("invalid edit operation")

    if position != len(a):
        raise ValueError("script does not consume all of a")
    return result


def unified(a, b, context=3):
    """Return unified-diff hunks, including the requested context lines."""
    if context < 0:
        raise ValueError("context must be non-negative")

    script = diff(a, b)

    # Locate maximal runs of non-unchanged operations.
    blocks = []
    i = 0
    while i < len(script):
        if script[i][0] == " ":
            i += 1
            continue
        j = i + 1
        while j < len(script) and script[j][0] != " ":
            j += 1
        blocks.append((i, j))
        i = j

    if not blocks:
        return []

    # Merge changes whose intervening unchanged runs are at most 2*context.
    groups = []
    group = [blocks[0]]
    for block in blocks[1:]:
        gap = block[0] - group[-1][1]
        if gap <= 2 * context:
            group.append(block)
        else:
            groups.append(group)
            group = [block]
    groups.append(group)

    # Prefix counts let each hunk's coordinates be computed directly.
    a_before = [0] * (len(script) + 1)
    b_before = [0] * (len(script) + 1)
    for i, (op, _) in enumerate(script):
        a_before[i + 1] = a_before[i] + (op == " " or op == "-")
        b_before[i + 1] = b_before[i] + (op == " " or op == "+")

    hunks = []
    for group in groups:
        start = group[0][0]
        end = group[-1][1]

        used = 0
        while start > 0 and used < context and script[start - 1][0] == " ":
            start -= 1
            used += 1

        used = 0
        while end < len(script) and used < context and script[end][0] == " ":
            end += 1
            used += 1

        entries = script[start:end]
        a0 = a_before[start]
        b0 = b_before[start]
        a_len = a_before[end] - a0
        b_len = b_before[end] - b0

        a_start = a0 + 1 if a_len else a0
        b_start = b0 + 1 if b_len else b0
        hunks.append((a_start, a_len, b_start, b_len, entries))

    return hunks
