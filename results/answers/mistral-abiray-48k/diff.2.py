__all__ = ["diff", "apply", "unified"]


def diff(a, b):
    """Return a minimal insert/delete edit script between a and b."""
    n, m = len(a), len(b)

    if n == 0:
        return [("+", line) for line in b]
    if m == 0:
        return [("-", line) for line in a]
    if a == b:
        return [(" ", line) for line in a]

    # Myers' greedy algorithm.  trace[d] contains the furthest-reaching
    # positions after d edits; keeping the trace permits backtracking.
    previous = {1: 0}
    trace = []
    finished = False

    for d in range(n + m + 1):
        current = {}
        for k in range(-d, d + 1, 2):
            if k == -d or (
                k != d
                and previous.get(k - 1, -1) < previous.get(k + 1, -1)
            ):
                x = previous[k + 1]       # insertion
            else:
                x = previous[k - 1] + 1   # deletion
            y = x - k

            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1

            current[k] = x
            if x >= n and y >= m:
                finished = True
                break

        trace.append(current)
        if finished:
            break
        previous = current

    # Backtrack, producing the script in reverse order.
    x, y = n, m
    reversed_script = []
    for d in range(len(trace) - 1, 0, -1):
        previous = trace[d - 1]
        k = x - y
        if k == -d or (
            k != d
            and previous.get(k - 1, -1) < previous.get(k + 1, -1)
        ):
            previous_k = k + 1
        else:
            previous_k = k - 1

        previous_x = previous[previous_k]
        previous_y = previous_x - previous_k

        # Consume the diagonal (unchanged) part.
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

    # The remaining part is the initial unchanged prefix.
    while x > 0:
        x -= 1
        y -= 1
        reversed_script.append((" ", a[x]))

    script = list(reversed(reversed_script))

    # Put every run of changes in canonical '-' before '+' order.
    normalized = []
    i = 0
    while i < len(script):
        if script[i][0] == " ":
            normalized.append(script[i])
            i += 1
            continue

        deletions = []
        insertions = []
        while i < len(script) and script[i][0] != " ":
            op, line = script[i]
            if op == "-":
                deletions.append((op, line))
            else:
                insertions.append((op, line))
            i += 1
        normalized.extend(deletions)
        normalized.extend(insertions)

    return normalized


def apply(a, script):
    """Apply an edit script to a, raising ValueError if it does not fit."""
    result = []
    i = 0
    n = len(a)

    for entry in script:
        try:
            op, line = entry
        except (TypeError, ValueError):
            raise ValueError("invalid edit script") from None

        if op == " ":
            if i >= n or a[i] != line:
                raise ValueError("edit script does not fit a")
            result.append(line)
            i += 1
        elif op == "-":
            if i >= n or a[i] != line:
                raise ValueError("edit script does not fit a")
            i += 1
        elif op == "+":
            result.append(line)
        else:
            raise ValueError("invalid edit script")

    if i != n:
        raise ValueError("edit script does not fit a")
    return result


def unified(a, b, context=3):
    """Return unified-diff-style hunks for a and b."""
    if context < 0:
        raise ValueError("context must be non-negative")

    script = diff(a, b)

    # Locate maximal runs of changes, separated by unchanged lines.
    blocks = []
    i = 0
    while i < len(script):
        if script[i][0] == " ":
            i += 1
            continue
        start = i
        while i < len(script) and script[i][0] != " ":
            i += 1
        blocks.append((start, i))

    if not blocks:
        return []

    # Merge change blocks whose separating unchanged gap is small enough.
    clusters = []
    first = 0
    for j in range(1, len(blocks)):
        gap = blocks[j][0] - blocks[j - 1][1]
        if gap > 2 * context:
            clusters.append((first, j - 1))
            first = j
    clusters.append((first, len(blocks) - 1))

    # old_at[i] and new_at[i] are the numbers of lines consumed before
    # script position i.
    old_at = [0] * (len(script) + 1)
    new_at = [0] * (len(script) + 1)
    for i, (op, _line) in enumerate(script):
        old_at[i + 1] = old_at[i] + (op != "+")
        new_at[i + 1] = new_at[i] + (op != "-")

    hunks = []
    for first, last in clusters:
        start = max(0, blocks[first][0] - context)
        end = min(len(script), blocks[last][1] + context)

        a_len = old_at[end] - old_at[start]
        b_len = new_at[end] - new_at[start]

        # Empty ranges use the line number immediately before the hunk.
        a_start = old_at[start] + 1 if a_len else old_at[start]
        b_start = new_at[start] + 1 if b_len else new_at[start]

        hunks.append(
            (a_start, a_len, b_start, b_len, script[start:end])
        )

    return hunks
