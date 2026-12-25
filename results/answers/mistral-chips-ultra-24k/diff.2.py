import sys


def _lcs_dp_ops(a, b):
    """LCS dynamic programming, used when the matrix is small."""
    n, m = len(a), len(b)
    # Make the second dimension the shorter one.
    if m > n:
        # This branch is not needed for correctness; keeping a and b fixed
        # makes reconstruction simpler.
        pass
    widths = m + 1
    # A full matrix is useful here because these cases are small.  Unsigned
    # shorts are sufficient until a length exceeds 65535.
    from array import array
    if max(n, m) < 65535:
        rows = [array('H', [0]) * widths for _ in range(n + 1)]
    else:
        rows = [[0] * widths for _ in range(n + 1)]

    for i in range(1, n + 1):
        ai = a[i - 1]
        prev = rows[i - 1]
        cur = rows[i]
        for j in range(1, m + 1):
            if ai == b[j - 1]:
                cur[j] = prev[j - 1] + 1
            else:
                x = prev[j]
                y = cur[j - 1]
                cur[j] = x if x >= y else y

    ops = []
    i, j = n, m
    while i and j:
        if a[i - 1] == b[j - 1] and rows[i][j] == rows[i - 1][j - 1] + 1:
            ops.append((' ', a[i - 1]))
            i -= 1
            j -= 1
        elif rows[i - 1][j] >= rows[i][j - 1]:
            ops.append(('-', a[i - 1]))
            i -= 1
        else:
            ops.append(('+', b[j - 1]))
            j -= 1
    while i:
        i -= 1
        ops.append(('-', a[i]))
    while j:
        j -= 1
        ops.append(('+', b[j])))
    ops.reverse()
    return ops


def _myers_ops(a, b):
    """Return a shortest edit path using Myers' O((N+M)D) algorithm."""
    n, m = len(a), len(b)
    if n == 0:
        return [('+', line) for line in b]
    if m == 0:
        return [('-', line) for line in a]
    if a == b:
        return [(' ', line) for line in a]

    # DP is quicker and simpler for small inputs, and avoids a large trace
    # for inputs with a large edit distance.
    if n * m <= 1000000:
        return _lcs_dp_ops(a, b)

    max_d = n + m
    v = {1: 0}
    trace = []
    neg_inf = float('-inf')

    for d in range(max_d + 1):
        # trace[d] is V_(d-1), which is what backtracking needs.
        trace.append(v.copy())
        for k in range(-d, d + 1, 2):
            if (k == -d or
                    (k != d and v.get(k - 1, neg_inf) <
                     v.get(k + 1, neg_inf))):
                x = v.get(k + 1, 0)
            else:
                x = v.get(k - 1, neg_inf) + 1
            y = x - k

            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            v[k] = x

            if x >= n and y >= m:
                # Backtrack from the end of the shortest path.
                x, y = n, m
                ops = []
                for dd in range(len(trace) - 1, 0, -1):
                    vd = trace[dd]
                    k = x - y
                    if (k == -dd or
                            (k != dd and vd.get(k - 1, neg_inf) <
                             vd.get(k + 1, neg_inf))):
                        prev_k = k + 1
                    else:
                        prev_k = k - 1
                    prev_x = vd[prev_k]
                    prev_y = prev_x - prev_k

                    while x > prev_x and y > prev_y:
                        x -= 1
                        y -= 1
                        ops.append((' ', a[x]))
                    if x == prev_x:
                        y -= 1
                        ops.append(('+', b[y]))
                    else:
                        x -= 1
                        ops.append(('-', a[x]))
                    x, y = prev_x, prev_y

                while x > 0 and y > 0:
                    x -= 1
                    y -= 1
                    ops.append((' ', a[x]))
                while x > 0:
                    x -= 1
                    ops.append(('-', a[x]))
                while y > 0:
                    y -= 1
                    ops.append(('+', b[y])))
                ops.reverse()
                return ops
            # For very large edit distances the quadratic DP is a better
            # choice than keeping an increasingly large Myers trace.
            if d == 80 and n * m <= 25000000:
                return _lcs_dp_ops(a, b)
    return []


def _ordered_script(ops):
    """Put all deletions before insertions in each change region."""
    result = []
    p = 0
    total = len(ops)
    while p < total:
        op, line = ops[p]
        if op == ' ':
            result.append((op, line))
            p += 1
            continue
        deletions = []
        insertions = []
        while p < total and ops[p][0] != ' ':
            op, line = ops[p]
            if op == '-':
                deletions.append((op, line))
            else:
                insertions.append((op, line))
            p += 1
        result.extend(deletions)
        result.extend(insertions)
    return result


def diff(a, b):
    """Return a minimal edit script transforming list a into list b."""
    if a == b:
        return [(' ', line) for line in a]
    return _ordered_script(_myers_ops(a, b))


def apply(a, script):
    """Apply an edit script, raising ValueError when it does not fit a."""
    source = 0
    output = []
    for op, line in script:
        if op == '+':
            output.append(line)
        elif op == ' ' or op == '-':
            if source >= len(a) or a[source] != line:
                raise ValueError('edit script does not fit')
            source += 1
            if op == ' ':
                output.append(line)
        else:
            raise ValueError('unknown edit operation')
    if source != len(a):
        raise ValueError('edit script does not fit')
    return output


def _blocks(script):
    """Split a script into equal and change blocks, retaining coordinates."""
    blocks = []
    i = j = 0
    p = 0
    total = len(script)
    while p < total:
        op = script[p][0]
        start = p
        i1, j1 = i, j
        if op == ' ':
            while p < total and script[p][0] == ' ':
                i += 1
                j += 1
                p += 1
            blocks.append(['equal', i1, i, j1, j, start, p])
        else:
            while p < total and script[p][0] != ' ':
                op = script[p][0]
                if op == '-':
                    i += 1
                elif op == '+':
                    j += 1
                else:
                    raise ValueError('unknown edit operation')
                p += 1
            blocks.append(['change', i1, i, j1, j, start, p])
    return blocks


def unified(a, b, context=3):
    """Return unified-diff-style hunks for the minimal script from a to b."""
    if a == b:
        return []
    if context < 0:
        context = 0

    script = diff(a, b)
    blocks = _blocks(script)
    changes = [p for p, block in enumerate(blocks)
               if block[0] == 'change']
    if not changes:
        return []

    # Partition change blocks into groups.  An equal block no longer than
    # 2*context lines belongs to the same group.
    groups = []
    group = [changes[0]]
    for previous, current in zip(changes, changes[1:]):
        between = blocks[previous + 1:current]
        unchanged = 0
        for block in between:
            if block[0] == 'equal':
                unchanged += block[2] - block[1]
        if unchanged <= 2 * context:
            group.append(current)
        else:
            groups.append(group)
            group = [current]
    groups.append(group)

    hunks = []
    for group in groups:
        first_change = blocks[group[0]]
        last_change = blocks[group[-1]]
        first_index = group[0]
        last_index = group[-1]

        # Leading context is the last `context` lines of the immediately
        # preceding equal block (or all of it when it is shorter).
        entry_start = first_change[5]
        start_i, start_j = first_change[1], first_change[3]
        if first_index > 0 and blocks[first_index - 1][0] == 'equal':
            left = blocks[first_index - 1]
            length = left[2] - left[1]
            take = min(context, length)
            if take:
                entry_start = left[6] - take
                start_i = left[2] - take
                start_j = left[4] - take

        # Trailing context is the first `context` lines of the immediately
        # following equal block.
        entry_end = last_change[6]
        if (last_index + 1 < len(blocks) and
                blocks[last_index + 1][0] == 'equal'):
            right = blocks[last_index + 1]
            length = right[2] - right[1]
            take = min(context, length)
            if take:
                entry_end = right[5] + take

        # The included entries are contiguous in the script.  Count the
        # original-file lines they consume to obtain the two range lengths.
        end_i, end_j = start_i, start_j
        for op, line in script[entry_start:entry_end]:
            if op == ' ':
                end_i += 1
                end_j += 1
            elif op == '-':
                end_i += 1
            elif op == '+':
                end_j += 1
            else:
                raise ValueError('unknown edit operation')

        a_len = end_i - start_i
        b_len = end_j - start_j
        a_start = start_i + 1 if a_len else start_i
        b_start = start_j + 1 if b_len else start_j
        hunks.append((a_start, a_len, b_start, b_len,
                      script[entry_start:entry_end]))

    return hunks
