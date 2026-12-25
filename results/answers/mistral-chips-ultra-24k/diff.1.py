"""Minimal line diffs and unified-diff hunks, using only the standard library."""

import sys


def _lcs_dp(a, b):
    """Return matching index pairs for a small LCS problem."""
    n, m = len(a), len(b)
    # A bytearray per row keeps even moderately sized problems inexpensive.
    widths = m + 1
    rows = [bytearray(widths) for _ in range(n + 1)]
    for i in range(1, n + 1):
        previous = rows[i - 1]
        current = rows[i]
        ai = a[i - 1]
        for j in range(1, m + 1):
            if ai == b[j - 1]:
                current[j] = previous[j - 1] + 1
            else:
                x = previous[j]
                y = current[j - 1]
                current[j] = x if x >= y else y
    pairs = []
    i, j = n, m
    while i and j:
        if a[i - 1] == b[j - 1] and rows[i][j] == rows[i - 1][j - 1] + 1:
            pairs.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif rows[i - 1][j] >= rows[i][j - 1]:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return pairs


def _myers_pairs(a, b):
    """Myers' shortest-edit-path algorithm, returning matched index pairs."""
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return []
    if n == m and a == b:
        return [(i, i) for i in range(n)]

    # For small problems the DP version is both simpler and avoids storing
    # all of Myers' diagonal states.
    if n * m <= 250000:
        return _lcs_dp(a, b)

    negative_infinity = -10 ** 9
    v = {1: 0}
    trace = []
    final_d = None
    max_d = n + m

    for d in range(max_d + 1):
        # trace[d] is the diagonal state before iteration d.  It is exactly
        # the state needed when backtracking the edit made at iteration d.
        trace.append(v.copy())
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and
                           v.get(k - 1, negative_infinity) >
                           v.get(k + 1, negative_infinity)):
                # The condition above is equivalent to the usual < choice,
                # with the inequality reversed below for clarity.
                pass
            # Use the standard choice explicitly.  Keeping it here (rather
            # than in a helper) also avoids repeated dictionary lookups in
            # the common, small-D case.
            if k == -d or (k != d and
                           v.get(k - 1, negative_infinity) <
                           v.get(k + 1, negative_infinity)):
                x = v.get(k + 1, 0)
            else:
                x = v.get(k - 1, negative_infinity) + 1
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            v[k] = x
            if x >= n and y >= m:
                final_d = d
                break
        if final_d is not None:
            break

    # Backtrack the snakes and edit operations.  Operations are collected
    # backwards and reversed at the end.
    x, y = n, m
    reversed_path = []
    for d in range(final_d, 0, -1):
        old_v = trace[d]
        k = x - y
        if k == -d or (k != d and
                       old_v.get(k - 1, negative_infinity) <
                       old_v.get(k + 1, negative_infinity)):
            previous_k = k + 1
        else:
            previous_k = k - 1
        previous_x = old_v.get(previous_k, 0)
        previous_y = previous_x - previous_k

        while x > previous_x and y > previous_y:
            # This is a snake: the two lines are equal.
            reversed_path.append((' ', a[x - 1]))
            x -= 1
            y -= 1
        if x == previous_x:
            reversed_path.append(('+', b[y - 1]))
            y -= 1
        else:
            reversed_path.append(('-', a[x - 1]))
            x -= 1
        x, y = previous_x, previous_y

    # What remains is the initial snake on diagonal zero.
    while x > 0 and y > 0:
        reversed_path.append((' ', a[x - 1]))
        x -= 1
        y -= 1
    reversed_path.reverse()

    # Convert the path to matched pairs.  Change runs are dealt with by
    # diff(), which also puts all deletions before insertions.
    pairs = []
    i = j = 0
    for op, line in reversed_path:
        if op == ' ':
            pairs.append((i, j))
            i += 1
            j += 1
        elif op == '-':
            i += 1
        else:
            j += 1
    return pairs


def _script_from_pairs(a, b, pairs):
    script = []
    i = j = 0
    for match_i, match_j in pairs:
        # Everything between two matched lines is one change block.  Emitting
        # deletions first gives the requested canonical ordering.
        for line in a[i:match_i]:
            script.append(('-', line))
        for line in b[j:match_j]:
            script.append(('+', line))
        script.append((' ', a[match_i]))
        i = match_i + 1
        j = match_j + 1
    for line in a[i:]:
        script.append(('-', line))
    for line in b[j:]:
        script.append(('+', line))
    return script


def diff(a, b):
    """Return a minimal edit script transforming list *a* into list *b*."""
    if a == b:
        return [(' ', line) for line in a]
    if not a:
        return [('+', line) for line in b]
    if not b:
        return [('-', line) for line in a]

    # DP is quick for small inputs.  For large inputs Myers' algorithm is
    # proportional to the number of changes rather than to n*m.
    if len(a) * len(b) <= 250000:
        pairs = _lcs_dp(a, b)
    else:
        pairs = _myers_pairs(a, b)
    return _script_from_pairs(a, b, pairs)


def apply(a, script):
    """Apply an edit script to *a*, returning the resulting list."""
    result = []
    position = 0
    size = len(a)
    for operation in script:
        try:
            op, line = operation
        except (TypeError, ValueError):
            raise ValueError('malformed edit script entry')
        if op == '+':
            result.append(line)
        elif op == ' ' or op == '-':
            if position >= size or a[position] != line:
                raise ValueError('edit script does not fit input')
            if op == ' ':
                result.append(line)
            position += 1
        else:
            raise ValueError('unknown edit operation')
    if position != size:
        raise ValueError('edit script does not consume the input')
    return result


def unified(a, b, context=3):
    """Return unified-diff-style hunks as coordinate/entry tuples."""
    if context < 0:
        raise ValueError('context must be non-negative')
    script = diff(a, b)

    # Locate maximal runs of non-context entries.  Each run is one change
    # block; runs separated by at most 2*context context lines are combined.
    blocks = []
    p = 0
    total = len(script)
    while p < total:
        if script[p][0] == ' ':
            p += 1
            continue
        start = p
        while p < total and script[p][0] != ' ':
            p += 1
        blocks.append([start, p])

    if not blocks:
        return []

    # Prefix coordinates let us obtain the old/new positions at any script
    # boundary without rescanning the script for each hunk.
    old_positions = [0] * (total + 1)
    new_positions = [0] * (total + 1)
    old_position = new_position = 0
    for p, (op, line) in enumerate(script):
        old_positions[p] = old_position
        new_positions[p] = new_position
        if op == ' ':
            old_position += 1
            new_position += 1
        elif op == '-':
            old_position += 1
        elif op == '+':
            new_position += 1
        else:
            raise ValueError('unknown edit operation')
    old_positions[total] = old_position
    new_positions[total] = new_position

    # Group blocks.  A gap of at most 2*context unchanged lines is included
    # in the shared hunk; a larger gap leaves an omitted middle portion.
    groups = []
    group_start = 0
    for q in range(1, len(blocks)):
        previous_end = blocks[q - 1][1]
        next_start = blocks[q][0]
        gap = 0
        for op, line in script[previous_end:next_start]:
            if op == ' ':
                gap += 1
        if gap > 2 * context:
            groups.append((group_start, q - 1))
            group_start = q
    groups.append((group_start, len(blocks) - 1))

    hunks = []
    for first, last in groups:
        core_start = blocks[first][0]
        core_end = blocks[last][1]

        # Include at most context unchanged entries on either outside of the
        # group.  Between grouped blocks all entries are already included.
        left = core_start
        count = 0
        while left > 0 and count < context and script[left - 1][0] == ' ':
            left -= 1
            count += 1

        right = core_end
        count = 0
        while right < total and count < context and script[right][0] == ' ':
            right += 1
            count += 1

        entries = script[left:right]
        old_before = old_positions[left]
        new_before = new_positions[left]
        old_count = old_positions[right] - old_before
        new_count = new_positions[right] - new_before

        # Unified-diff coordinates are one-based for non-empty ranges.  An
        # empty range instead names the line immediately before the hunk.
        a_start = old_before + 1 if old_count else old_before
        b_start = new_before + 1 if new_count else new_before
        hunks.append((a_start, old_count, b_start, new_count, entries))
    return hunks
