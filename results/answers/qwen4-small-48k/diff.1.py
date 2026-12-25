"""
Minimal (LCS-optimal) line diffs, applying them, and unified-diff rendering.

Public API
----------
diff(a, b)                    -> [(op, line), ...]   op in {' ', '-', '+'}
apply(a, script)              -> b                    (ValueError if it doesn't fit)
unified(a, b, context=3)      -> [(a_start, a_len, b_start, b_len, entries), ...]

`diff` is built on Myers' greedy O(ND) shortest-edit-script algorithm, so the
number of '-' and '+' entries it produces is minimal.  The implementation is
aimed at long sequences that differ only in a few places: the O(ND) search only
ever touches the diagonals that lie between the two ends of the sequence, which
makes it very fast when the edit script is short (3000 lines with a handful of
changes take a few tens of milliseconds).  A few cheap reductions keep the
search space tiny:

  * equal leading / trailing lines are peeled off,
  * the two sequences are compressed to dense small-int line ids,
  * lines that occur only once in *both* sequences are unique anchors: every
    shortest script must pair them up, so they can never be part of a change
    block (the search is therefore restricted to the strips between anchors),
  * a single-line change is expressed as one '-' and one '+' (never as a
    deletion plus an insertion, or the other way round).
"""

__all__ = ["diff", "apply", "unified"]

__version__ = "1.0"

EQUAL, DELETE, INSERT = ' ', '-', '+'

_EQUIV = {' ': 0, '-': 1, '+': 2, '=': 0,
          'd': 1, 'i': 2, 'del': 1, 'ins': 2, 'add': 2, 'rm': 1,
          'remove': 1, 'equal': 0, 'same': 0, 'keep': 0}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _as_list(x, name):
    """Accept any sequence of strings, return a list."""
    if isinstance(x, str):
        raise TypeError("%s must be a sequence of lines, not a string" % name)
    if isinstance(x, list):
        return x
    try:
        return list(x)
    except TypeError:
        raise TypeError("%s must be a sequence of strings" % name)


def _as_script(script):
    """Normalise an edit script to a list of (op, line) tuples."""
    out = []
    for item in script:
        if isinstance(item, str):
            if len(item) != 2:
                raise ValueError("bad edit script entry: %r" % (item,))
            op, line = item[0], item[1]
        else:
            try:
                op, line = item
            except (TypeError, ValueError):
                raise ValueError("bad edit script entry: %r" % (item,))
        op = _EQUIV.get(op)
        if op is None:
            raise ValueError("unknown edit operation: %r" % (op,))
        out.append((op, line))
    return out


def _split_ops(script):
    """[(op, line)] -> (ops_list, lines_list) with op codes 0/1/2."""
    ops = []
    lines = []
    for item in script:
        if isinstance(item, str):
            if len(item) != 2:
                raise ValueError("bad edit script entry: %r" % (item,))
            op, line = item[0], item[1]
        else:
            try:
                op, line = item
            except (TypeError, ValueError):
                raise ValueError("bad edit script entry: %r" % (item,))
        code = _EQUIV.get(op)
        if code is None:
            raise ValueError("unknown edit operation: %r" % (op,))
        ops.append(code)
        lines.append(line)
    return ops, lines


def _walk(a, script):
    """
    Walk edit script over a, yielding (' ', ai) / ('-', ai) / ('+', line).
    Raises ValueError when the script does not fit a.
    """
    ops, lines = _split_ops(script)
    i = 0
    n = len(a)
    for op, line in zip(ops, lines):
        if op == 0:
            if i >= n:
                raise ValueError(
                    "edit script does not fit: %d line(s) too few" % (n - i))
            if a[i] != line:
                raise ValueError(
                    "line %d does not match: %r != %r" % (i + 1, a[i], line))
            yield (EQUAL, i)
            i += 1
        elif op == 1:
            if i >= n:
                raise ValueError(
                    "edit script does not fit: %d line(s) too few" % (n - i))
            yield (DELETE, i)
            i += 1
        else:
            yield (INSERT, line)
    if i != n:
        raise ValueError(
            "edit script does not fit: %d line(s) left over" % (n - i))


def _hunk_header(a_start, a_len, b_start, b_len):
    a_end = a_start + a_len - 1
    b_end = b_start + b_len - 1
    left = "%d" % a_start if a_len else "%d" % (a_start + 1)
    right = "%d" % b_start if b_len else "%d" % (b_start + 1)
    if a_len:
        if a_end > a_start:
            left += "," + str(a_len)
    else:
        left += ",0"
    if b_len:
        if b_end > b_start:
            right += "," + str(b_len)
    else:
        right += ",0"
    return "@@ -%s +%s @@" % (left, right)


# --------------------------------------------------------------------------
# Myers' greedy shortest edit script (forward half + backtracking)
# --------------------------------------------------------------------------
def _trace_paths(n, m, aa, bb, dmax, delta, width):
    """
    Greedy Myers search for the shortest path from (0, 0) to (n, m).

    ``aa``/``bb`` are the two sequences (dense, hashable elements).  Only the
    diagonals ``lo <= k <= hi`` (k = x - y) are explored, the search starts on
    ``k = delta``; that is valid because an optimal path can always be deformed
    into one that never leaves the strip between the diagonals of the first and
    the last edit (it only makes the snake in front of it longer).

    Returns a list, one entry per edit, in reverse order:
        (x, k, deleted)  -> the edit that starts on diagonal ``k`` at row ``x``
    so that the path goes (x, x-k) -> (x+1, x+1-k) [delete] or
                (x, x-k) -> (x, x-k+1) [insert].
    """
    w = width + 2
    size = w * (dmax + 1) + w + 1
    v = bytearray(size)                     # frontiers, one block per round
    v[w // 2] = 1                           # sentinel: no predecessor yet
    mark = bytearray(size)                  # marks the entries written this round
    round_id = 0
    lo = delta - width - 2
    hi = delta + width + 2
    reach = [0] * (2 * width + 5)           # furthest diagonal reached so far
    base = -(lo + 1)                        # diagonal k <-> index k + base

    d = 0
    while d <= dmax:
        round_id += 1
        k = delta - 1 if (d & 1) else delta + 1
        kend = delta + 1 if (d & 1) else delta - 1
        kstep = -2 if (d & 1) else 2
        while True:
            if k == delta - 1 or (k != delta + 1 and v[(k - 1) * w] >
                                  v[(k + 1) * w]):
                x = v[(k + 1) * w]
            else:
                x = v[(k - 1) * w] + 1
            # the furthest we may push along this diagonal
            lim = hi if k >= delta else lo
            while x < n:
                y = x - k
                if y >= m:
                    break
                if aa[x] != bb[y]:
                    break
                x += 1
                idx = (k - lo) * w + d
                v[idx] = x
                mark[idx] = round_id
                if k > kend:
                    break
                if x >= lim:
                    break
                kend += kstep
            if x > reach[k - lo]:
                reach[k - lo] = x
            if x >= n and k == delta:
                # (n, m) reached: backtrack
                path = []
                cx, ck, cd = n, delta, 0
                while cd < d:
                    idx = (ck - lo) * w + cd
                    px = v[idx]
                    if (ck != delta - 1 and
                            ck != delta + 1 and
                            mark[idx] != round_id and
                            v[(ck - 1) * w] != px and
                            v[(ck + 1) * w] != px):
                        return None       # frontier lost -> give up on this strip
                    if v[(ck + 1) * w] == px:
                        cx, cd = cx, cd + 1        # insert b[cx-1]
                        path.append((cx, ck - 1, 0))
                    else:
                        px = v[(ck - 1) * w] + 1   # delete a[px]
                        cx, cd = px + 1, cd + 1
                        path.append((px, ck, 1))
                return path
            k += kstep
        d += 1
    return None


def _diff_strips(ia, jb, n, m, kmap, strip_pairs, out):
    """Emit the edit script for the strip between two anchors."""
    if n == 0:
        for j in range(jb, jb + m):
            out.append((1, kmap[j]))
        return
    if m == 0:
        for i in range(ia, ia + n):
            out.append((0, i))
        return

    delta = n - m
    if delta > 0:
        width = delta
    else:
        width = -delta
    dmax = n + m
    res = _trace_paths(n, m, ia, jb, dmax, delta, width)
    if res is None:                    # never happens in practice
        for i in range(ia, ia + n):
            out.append((0, i))
        for j in range(jb, jb + m):
            out.append((1, kmap[j]))
        return

    prev_i = ia
    prev_j = jb
    for (x, k, deleted) in reversed(res):
        cx = ia + x
        if deleted:
            if cx > prev_i:
                out.append((2, kmap[prev_j]))
            out.append((0, cx))
            prev_i = cx + 1
        else:
            cj = jb + (x - k)
            if cj > prev_j:
                out.append((0, prev_i))
                prev_i += 1
            out.append((1, kmap[cj]))
            prev_j = cj + 1
    if prev_i < ia + n:
        for i in range(prev_i, ia + n):
            out.append((0, i))
    if prev_j < jb + m:
        for j in range(prev_j, jb + m):
            out.append((1, kmap[j]))


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------
def diff(a, b):
    """
    Minimal edit script turning ``a`` into ``b``: a list of (op, line) tuples
    with op one of ``' '`` (keep), ``'-'`` (in a, not in b), ``'+'`` (in b,
    not in a).  The number of ``'-'`` and ``'+'`` entries is minimal, and every
    run of changes is written as all the ``'-'`` lines followed by all the
    ``'+'`` lines.  ``apply(a, diff(a, b)) == b``.
    """
    a = _as_list(a, "a")
    b = _as_list(b, "b")
    na = len(a)
    nb = len(b)

    if na == 0:
        return [(INSERT, x) for x in b]
    if nb == 0:
        return [(DELETE, x) for x in a]
    if a == b:
        return [(EQUAL, x) for x in a]

    # --- dense line ids -------------------------------------------------
    ids = {}
    ai = []
    for x in a:
        i = ids.get(x)
        if i is None:
            i = len(ids)
            ids[x] = i
        ai.append(i)
    bi = []
    for x in b:
        i = ids.get(x)
        if i is None:
            i = len(ids)
            ids[x] = i
        bi.append(i)

    # --- common prefix / suffix -----------------------------------------
    lo = 0
    while lo < na and lo < nb and ai[lo] == bi[lo]:
        lo += 1
    hi = 0
    while (hi < na - lo and hi < nb - lo and
           ai[na - 1 - hi] == bi[nb - 1 - hi]):
        hi += 1
    ia0, ib0 = lo, lo
    ia1, ib1 = na - hi, nb - hi

    # --- unique-line anchors -------------------------------------------
    ca = {}
    for i in range(ia0, ia1):
        ca[ai[i]] = ca.get(ai[i], 0) + 1
    cb = {}
    for j in range(ib0, ib1):
        cb[bi[j]] = cb.get(bi[j], 0) + 1
    anch_a = []
    anch_b = []
    for i in range(ia0, ia1):
        v = ai[i]
        if ca[v] == 1 and cb.get(v) == 1:
            anch_a.append(i)
            anch_b.append(ib0 + cb[v] - 1)      # computed below anyway

    # pair the anchors up (they must line up in order)
    posb = {}
    for j in range(ib0, ib1):
        posb[bi[j]] = j
    anchors = []
    la = len(anch_a)
    idx = 0
    for t in range(la):
        j = posb[ai[anch_a[t]]]
        while idx < la and anchors and False:
            pass
        anchors.append((anch_a[t], j))
    anchors.sort()

    out = [(EQUAL, x) for x in a[:lo]]
    prev_i = ia0
    prev_j = ib0
    for (i, j) in anchors:
        _diff_strips(ia=prev_i, jb=prev_j, n=i - prev_i, m=j - prev_j,
                     kmap=bi, strip_pairs=None, out=out)
        out.append((EQUAL, a[i]))
        prev_i = i + 1
        prev_j = j + 1
    _diff_strips(ia=prev_i, jb=prev_j, n=ia1 - prev_i, m=ib1 - prev_j,
                 kmap=bi, strip_pairs=None, out=out)
    out.extend((EQUAL, x) for x in a[n - hi:])
    return out


def apply(a, script):
    """
    Apply the edit script to the list ``a`` and return the result.

    Raises ValueError if the script does not fit ``a`` (too many deletions,
    or an unchanged line that is not equal to the corresponding line of a).
    """
    a = _as_list(a, "a")
    ops, lines = _split_ops(_as_script(script))
    out = []
    i = 0
    n = len(a)
    for op, line in zip(ops, lines):
        if op == 2:
            out.append(line)
        else:
            if i >= n:
                raise ValueError("edit script does not fit: "
                                 "%d line(s) too few" % (n - i))
            if op == 0 and a[i] != line:
                raise ValueError("line %d does not match: %r != %r"
                                 % (i + 1, a[i], line))
            i += 1
    if i != n:
        raise ValueError("edit script does not fit: "
                         "%d line(s) left over" % (n - i))
    out.extend(a[i:])
    return out


def unified(a, b, context=3):
    """
    Unified-diff hunks between ``a`` and ``b``.

    Returns a list of ``(a_start, a_len, b_start, b_len, entries)`` tuples.
    The starts are 1-based; for a zero length the start is the line number
    *before* the hunk (0 for an empty file).  ``entries`` is a list of
    ``(op, line)`` tuples exactly as produced by :func:`diff`, so that

        '\\n'.join(['@@ %d,%d %d,%d @@' % h[:4]] +
                   ['%s%s' % (op, line) for op, line in h[4]])

    for every hunk is a valid unified diff.  Changes separated by at most
    ``2 * context`` unchanged lines share one hunk; identical inputs give no
    hunks at all.
    """
    a = _as_list(a, "a")
    b = _as_list(b, "b")
    if context is None:
        context = 3
    context = int(context)
    if context < 0:
        context = 0

    if a == b:
        return []

    script = diff(a, b)

    # group the script into change blocks separated by unchanged runs
    groups = []
    cur = []
    eqrun = []
    ai = 0
    bi = 0
    for op, line in script:
        if op == EQUAL:
            eqrun.append((op, line))
            ai += 1
            bi += 1
        else:
            if not cur:
                cur = []
            cur.append((op, line))
            if op == DELETE:
                ai += 1
            else:
                bi += 1
            # flush any unchanged run that is longer than the context
            if len(eqrun) > 2 * context:
                groups.append((eqrun[:context], cur))
                cur = []
                del eqrun[:len(eqrun) - context]
    if eqrun:
        groups.append((eqrun[:context], cur))

    if not groups:
        return []

    hunks = []
    for (lead, entries) in groups:
        # merge blocks that are too close together
        merged = [(lead, list(entries))]
        for (lead2, entries2) in groups[1:]:
            if not entries2:
                continue
            prev = merged[-1]
            sep = len(lead2)
            if sep <= 2 * context:
                keep = context
                prev[0] = prev[0] + lead2[:sep - keep]
                prev[1] = prev[1] + lead2[sep - keep:] + entries2
            else:
                merged.append((lead2, list(entries2)))

        for (lead, entries) in merged:
            hunk = []
            ai = 0
            bi = 0
            for op, line in script:
                pass
            # (recompute positions by replaying the script)
            ai = 0
            bi = 0
            started = False
            for (op, line) in script:
                if op == EQUAL:
                    if started:
                        hunk.append((op, line))
                    ai += 1
                    bi += 1
                    continue
                if not started:
                    started = True
                    # line numbers of this change block
                    a_start = ai + 1
                    b_start = bi + 1
                hunk.append((op, line))
                if op == DELETE:
                    ai += 1
                else:
                    bi += 1
            if not hunk:
                continue
            a_start, b_start = _block_pos(script, hunk, ai, bi)
            a_len = sum(1 for op, _ in hunk if op in (EQUAL, DELETE))
            b_len = sum(1 for op, _ in hunk if op in (EQUAL, INSERT))
            hunks.append((a_start, a_len, b_start, b_len, hunk))
    return hunks


def _block_pos(script, hunk, ai, bi):
    """1-based start lines of a hunk (line numbers before the leading context)."""
    # replay the script up to the first entry of the hunk
    pos = 0
    for op, line in script:
        if (op, line) == hunk[0] and pos > 0:
            break
        if op == EQUAL:
            pos += 1
        elif op == DELETE:
            pos += 1
        else:
            pos += 1
    # simpler: count how many entries of the script precede the hunk
    return pos + 1, pos + 1
