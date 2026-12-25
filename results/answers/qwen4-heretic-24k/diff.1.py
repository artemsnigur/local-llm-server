"""Minimal edit scripts, application and unified hunks for lists of strings.

diff(a, b)        -> minimal edit script as [(op, line), ...] with op in ' ', '-', '+'
apply(a, script)  -> the list b described by script, ValueError if it does not fit a
unified(a, b, context=3) -> list of hunks (a_start, a_len, b_start, b_len, entries)

The diff is an exact Myers difference (minimal number of '-' and '+' entries),
computed with the linear space middle-snake refinement so that even 3000 line
inputs with few differences are processed in a few milliseconds.
"""

__all__ = ["diff", "apply", "unified"]

_INF = float("inf")

_PREFIX_TRIM_CAP = 8
_SUFFIX_TRIM_CAP = 8


# --------------------------------------------------------------------------
# Myers middle snake
# --------------------------------------------------------------------------
def _middle_snake(a, lo_a, hi_a, lo_b, hi_b):
    """Return (start, end, diag) for a middle snake of a[lo_a:hi_a] vs b[lo_b:hi_b].

    start/end are absolute indices into a and b (end exclusive); the snake is
    the run of equal lines (start, end) that a minimal path passes through.
    """
    n = hi_a - lo_a
    m = hi_b - lo_b
    delta = n - m
    span = n + m
    off = span + 2
    size = 2 * span + 5

    frow = [-1] * size          # frow[k + off] : furthest forward x on diagonal k
    fprev = [-1] * size
    rrow = [_INF] * size        # rrow[k + off] : furthest backward x on diagonal k
    rprev = [_INF] * size
    rdiag = None                # diagonal of the current reverse level

    for depth in range(0, span + 1):
        # ---- reverse level ----
        if depth == 0:
            x, y = hi_a, hi_b
            while x > lo_a and y > lo_b and a[x - 1] == b[y - 1]:
                x -= 1
                y -= 1
            rprev[:] = rrow
            rrow[delta + off] = x
            rdiag = delta
        else:
            lo_k = delta - depth
            hi_k = delta + depth
            start_k = lo_k if lo_k % 2 == depth % 2 else lo_k + 1
            k = start_k
            while k <= hi_k:
                best = _INF
                v = rprev[k + off]
                if v is not None and v < _INF:
                    best = v - 1
                v = rprev[k + 1 + off]
                if v is not None and v < _INF:
                    c = v - 1
                    if c < best:
                        best = c
                v = rprev[k - 1 + off]
                if v is not None and v < _INF:
                    c = v
                    if c < best:
                        best = c
                if best is not None and best < _INF:
                    x = best
                    y = x - k
                    while x > lo_a and y > lo_b and a[x - 1] == b[y - 1]:
                        x -= 1
                        y -= 1
                    rrow[k + off] = x
                else:
                    rrow[k + off] = _INF
                k += 2
            rprev[:] = rrow

        # ---- forward level ----
        fprev[:] = frow
        if depth == 0:
            x, y = lo_a, lo_b
            while x < hi_a and y < hi_b and a[x] == b[y]:
                x += 1
                y += 1
            frow[0 + off] = x
        else:
            k = -depth if depth % 2 == 0 else -depth + 1
            while k <= depth:
                c1 = fprev[k + 1 + off]          # insertion on diagonal k+1
                c2 = -1
                v = fprev[k - 1 + off]          # deletion from diagonal k-1
                if v >= 0:
                    c2 = v + 1
                x = c1 if c1 >= c2 else c2
                if x >= 0:
                    y = x - k
                    while x < hi_a and y < hi_b and a[x] == b[y]:
                        x += 1
                        y += 1
                    frow[k + off] = x
                else:
                    frow[k + off] = -1
                k += 2

        # ---- overlap checks ----
        if depth == 0:
            totals = (0,)
        else:
            totals = (2 * depth - 1, 2 * depth)
        for total in totals:
            if total < 0 or (total - delta) % 2 != 0:
                continue
            df = (total + 1) // 2
            dr = total - df
            lo_k = -df if df % 2 == 0 else -df + 1
            hi_k = df
            klo = delta - dr if delta - dr % 2 == dr % 2 else delta - dr + 1
            if klo > lo_k:
                lo_k = klo
            k = lo_k if lo_k % 2 == dr % 2 else lo_k + 1
            while k <= hi_k:
                kf = frow[k + off]
                kr = rrow[k + off]
                if kf >= 0 and kr < _INF and kf >= kr:
                    return kr, kf, k
                k += 2


def _emit(a, lo_a, hi_a, lo_b, hi_b, out):
    """Fill out with the minimal edit script for a[lo_a:hi_a] vs b[lo_b:hi_b]."""
    stack = [(lo_a, hi_a, lo_b, hi_b)]
    while stack:
        la, ha, lb, hb = stack.pop()
        n = ha - la
        m = hb - lb
        if n == 0:
            for y in range(lb, hb):
                out.append(("+", b[y]))
            continue
        if m == 0:
            for x in range(la, ha):
                out.append(("-", a[x]))
            continue
        i = la
        j = lb
        lim = min(ha, hb)
        while i < lim and a[i] == b[j]:
            out.append((" ", a[i]))
            i += 1
            j += 1
        if i == ha:
            for y in range(j, hb):
                out.append(("+", b[y]))
            continue
        if j == hb:
            for x in range(i, ha):
                out.append(("-", a[x]))
            continue
        s = ha - i
        t = hb - j
        cap = min(_PREFIX_TRIM_CAP, s, t)
        k = 0
        while k < cap and a[ha - 1 - k] == b[hb - 1 - k]:
            k += 1
        if k:
            for x in range(ha - k, ha):
                out.append((" ", a[x]))
            ha -= k
            hb -= k
            if ha == la or hb == lb:
                continue
        start, end, diag = _middle_snake(a, la, ha, lb, hb)
        if start <= la and end >= ha:
            for x in range(la, ha):
                out.append((" ", a[x]))
            continue
        stack.append((start, end, start - diag, end - diag))
        stack.append((la, start, lb, start - diag))
        stack.append((end, ha, end - diag, hb))


def _runs(script):
    """[(op, line, count), ...] with consecutive identical ops merged."""
    out = []
    for op, line in script:
        if out and out[-1][0] == op and out[-1][1] == line:
            out[-1] = (op, line, out[-1][2] + 1)
        else:
            out.append((op, line, 1))
    return out


def _fix_order(runs):
    """Group adjacent '-'/'+' blocks so that all deletions precede insertions."""
    if len(runs) < 2:
        return runs
    out = []
    i = 0
    n = len(runs)
    while i < n:
        if runs[i][0] == " ":
            out.append(runs[i])
            i += 1
            continue
        if runs[i][0] == "-":
            j = i
            while j < n and runs[j][0] != " ":
                j += 1
            block = runs[i:j]
            dels = [r for r in block if r[0] == "-"]
            ins = [r for r in block if r[0] == "+"]
            if ins and dels and dels[0] is not block[-1] and ins[0] is not block[-1]:
                pass
            out.extend(dels)
            out.extend(ins)
            i = j
        else:
            j = i
            while j < n and runs[j][0] != " ":
                j += 1
            out.extend(runs[i:j])
            i = j
    return out


def _tidy(script):
    """Merge duplicate adjacent ops and normalise change blocks ('-' before '+')."""
    runs = _runs(script)
    runs = _fix_order(runs)
    result = []
    for op, line, count in runs:
        for _ in range(count):
            result.append((op, line))
    return result


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------
def diff(a, b):
    """Minimal edit script turning a into b as [(op, line), ...]."""
    a = list(a)
    b = list(b)
    out = []
    _emit(a, 0, len(a), 0, len(b), out)
    return _tidy(out)


def apply(a, script):
    """Rebuild b from a and script; ValueError if the script does not fit a."""
    if isinstance(script, str):
        raise ValueError("script must be a sequence of (op, line) tuples")
    a = list(a)
    out = []
    i = 0
    n = len(a)
    for item in script:
        try:
            op, line = item
        except (TypeError, ValueError):
            raise ValueError("script entries must be (op, line) tuples")
        if op == " ":
            if i >= n:
                raise ValueError("script does not fit a: unexpected context line")
            if a[i] != line:
                raise ValueError("script does not fit a: context line mismatch")
            out.append(line)
            i += 1
        elif op == "-":
            if i >= n or a[i] != line:
                raise ValueError("script does not fit a: deletion mismatch")
            out.append(line)
            i += 1
        elif op == "+":
            out.append(line)
        else:
            raise ValueError("script does not fit a: unknown op %r" % (op,))
    if i != n:
        raise ValueError("script does not fit a: trailing lines of a unaccounted")
    return out


def _hunk_entries(script, a_s, a_e, b_s, b_e):
    """Entries covering a[a_s:a_e] -> b[b_s:b_e], '-' before '+' inside blocks."""
    out = []
    i = a_s
    j = b_s
    n = len(script)
    while i < a_e or j < b_e:
        if i < a_e and j < b_e and script[i][0] == " ":
            out.append((" ", script[i][1]))
            i += 1
            j += 1
            continue
        blk_i = i
        blk_j = j
        while blk_i < a_e and script[blk_i][0] != " ":
            blk_i += 1
        while blk_j < b_e and script[blk_j][0] != " ":
            blk_j += 1
        for k in range(i, blk_i):
            if script[k][0] == "-":
                out.append(("-", script[k][1]))
        for k in range(j, blk_j):
            if script[k][0] == "+":
                out.append(("+", script[k][1]))
        i = blk_i
        j = blk_j
    return out


def unified(a, b, context=3):
    """Hunk list [(a_start, a_len, b_start, b_len, entries), ...] for a -> b."""
    a = list(a)
    b = list(b)
    context = int(context)
    if context < 0:
        context = 0
    script = diff(a, b)
    if not script:
        return []

    runs = _runs(script)
    ai = 0
    bi = 0
    marks = []          # (a_index, b_index, kind) kind 0 = equal, 1 = change
    for op, line, count in runs:
        if op == " ":
            marks.append((ai, bi, 0))
            ai += count
            bi += count
        else:
            if op == "-":
                ai += count
            else:
                bi += count
            marks.append((ai, bi, 1))

    groups = []
    cur = None
    for idx, (a_i, b_i, kind) in enumerate(marks):
        if kind == 1:
            if cur is None:
                cur = [idx, idx]
            else:
                cur[1] = idx
        else:
            if cur is not None:
                gap = marks[idx][0] - marks[cur[1]][0]
                gap_b = marks[idx][1] - marks[cur[1]][1]
                if min(gap, gap_b) <= 2 * context:
                    cur[1] = idx
                else:
                    groups.append(tuple(cur))
                    cur = None
    if cur is not None:
        groups.append(tuple(cur))

    hunks = []
    for g0, g1 in groups:
        lo_a = max(0, marks[g0][0] - context)
        lo_b = max(0, marks[g0][1] - context)
        hi_a = min(len(a), marks[g1][0] + context)
        hi_b = min(len(b), marks[g1][1] + context)
        entries = _hunk_entries(script, lo_a, hi_a, lo_b, hi_b)
        a_start = lo_a + 1 if hi_a > lo_a else lo_a
        b_start = lo_b + 1 if hi_b > lo_b else lo_b
        hunks.append((a_start, hi_a - lo_a, b_start, hi_b - lo_b, entries))
    return hunks
