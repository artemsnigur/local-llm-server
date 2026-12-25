from array import array


def _backtrack(a, b, trace, distance):
    """Reconstruct a Myers path from compact per-distance V tables."""
    n, m = len(a), len(b)
    x, y = n, m
    reversed_script = []

    for level in range(distance, 0, -1):
        previous = trace[level - 1]

        def value(k):
            # At level-1, valid k values are -(level-1), ..., level-1.
            return previous[(k + level - 1) // 2]

        k = x - y
        if k == -level or (
            k != level and value(k - 1) < value(k + 1)
        ):
            previous_k = k + 1       # insertion
        else:
            previous_k = k - 1       # deletion

        previous_x = value(previous_k)
        previous_y = previous_x - previous_k

        # Backtrack over the following diagonal (equal) snake.
        while x > previous_x and y > previous_y:
            reversed_script.append((" ", a[x - 1]))
            x -= 1
            y -= 1

        if x == previous_x:
            reversed_script.append(("+", b[y - 1]))
            y -= 1
        else:
            reversed_script.append(("-", a[x - 1]))
            x -= 1

    # The distance-zero snake.
    while x > 0 and y > 0:
        reversed_script.append((" ", a[x - 1]))
        x -= 1
        y -= 1

    reversed_script.reverse()
    return reversed_script


def _myers(a, b):
    """Return a minimum insertion/deletion script for two nonempty-core lists."""
    n, m = len(a), len(b)
    if n == 0:
        return [("+", line) for line in b]
    if m == 0:
        return [("-", line) for line in a]

    # V is the usual Myers furthest-reaching table.  trace[d] stores the
    # values for k=-d,-d+2,...,d in a compact array.
    v = {1: 0}
    trace = []

    for distance in range(n + m + 1):
        current = {}
        for k in range(-distance, distance + 1, 2):
            if k == -distance or (
                k != distance and v[k - 1] < v[k + 1]
            ):
                x = v[k + 1]
            else:
                x = v[k - 1] + 1

            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            current[k] = x

            if x == n and y == m:
                return _backtrack(a, b, trace, distance)

        trace.append(
            array("i", (current[k] for k in range(-distance, distance + 1, 2)))
        )
        v = current

    raise RuntimeError("Myers algorithm failed to find an edit path")


def _normalize_changes(script):
    """Put all deletions before insertions in each contiguous change run."""
    result = []
    i = 0
    while i < len(script):
        if script[i][0] == " ":
            result.append(script[i])
            i += 1
            continue

        j = i + 1
        while j < len(script) and script[j][0] != " ":
            j += 1

        block = script[i:j]
        result.extend(entry for entry in block if entry[0] == "-")
        result.extend(entry for entry in block if entry[0] == "+")
        i = j
    return result


def diff(a, b):
    """Return a minimum edit script transforming list a into list b."""
    n, m = len(a), len(b)

    # Removing common prefixes and suffixes keeps the Myers search small when
    # large files have only a few differences.
    prefix = 0
    while prefix < n and prefix < m and a[prefix] == b[prefix]:
        prefix += 1

    suffix = 0
    while (
        suffix < n - prefix
        and suffix < m - prefix
        and a[n - 1 - suffix] == b[m - 1 - suffix]
    ):
        suffix += 1

    core_a = a[prefix:n - suffix]
    core_b = b[prefix:m - suffix]
    core_script = _myers(core_a, core_b)

    script = [(" ", line) for line in a[:prefix]]
    script.extend(core_script)
    script.extend((" ", line) for line in a[n - suffix:])
    return _normalize_changes(script)


def apply(a, script):
    """Apply an edit script to a, raising ValueError if it does not fit."""
    result = []
    position = 0

    for op, line in script:
        if op == " ":
            if position >= len(a) or a[position] != line:
                raise ValueError("script does not fit a")
            result.append(line)
            position += 1
        elif op == "-":
            if position >= len(a) or a[position] != line:
                raise ValueError("script does not fit a")
            position += 1
        elif op == "+":
            result.append(line)
        else:
            raise ValueError("invalid edit operation")

    if position != len(a):
        raise ValueError("script does not fit a")
    return result


def unified(a, b, context=3):
    """Return unified-diff-style hunks for the edit script from a to b."""
    if context < 0:
        raise ValueError("context must be non-negative")

    script = diff(a, b)
    length = len(script)

    # Locate contiguous runs of changes.
    blocks = []
    i = 0
    while i < length:
        if script[i][0] == " ":
            i += 1
            continue
        j = i + 1
        while j < length and script[j][0] != " ":
            j += 1
        blocks.append((i, j - 1))  # inclusive script indexes
        i = j

    if not blocks:
        return []

    # Group changes when the unchanged gap is at most 2*context.
    groups = []
    first_block = 0
    for i in range(1, len(blocks)):
        gap = blocks[i][0] - blocks[i - 1][1] - 1
        if gap > 2 * context:
            groups.append((first_block, i - 1))
            first_block = i
    groups.append((first_block, len(blocks) - 1))

    # Number of a and b lines consumed before and after each script entry.
    a_positions = [0] * (length + 1)
    b_positions = [0] * (length + 1)
    for i, (op, _) in enumerate(script):
        a_positions[i + 1] = a_positions[i] + (op != "+")
        b_positions[i + 1] = b_positions[i] + (op != "-")

    hunks = []
    for first, last in groups:
        start = max(0, blocks[first][0] - context)
        stop = min(length, blocks[last][1] + context + 1)  # exclusive
        entries = script[start:stop]

        a_len = a_positions[stop] - a_positions[start]
        b_len = b_positions[stop] - b_positions[start]

        # A zero-length range uses the line number immediately before it.
        a_start = (
            a_positions[start] + 1 if a_len else a_positions[start]
        )
        b_start = (
            b_positions[start] + 1 if b_len else b_positions[start]
        )
        hunks.append((a_start, a_len, b_start, b_len, entries))

    return hunks
