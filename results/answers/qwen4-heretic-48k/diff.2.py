"""Minimal edit scripts over lists of strings plus unified-diff hunks.

Standard library only.

``diff(a, b)`` returns the classic ``(op, line)`` script with ``op`` in
``{' ', '-', '+'}``.  It is minimal: the number of ``'-'`` plus ``'+'`` entries
equals ``len(a) + len(b) - 2 * len(LCS(a, b))`` (Myers' O(ND) algorithm, exact
for the usual "few differences" case, with a banded difflib fallback so that
pathological inputs still finish quickly).  Inside a run of changes every
``'-'`` precedes every ``'+'``.

``apply(a, script)`` rebuilds ``b`` from ``a`` and the script.

``unified(a, b, context=3)`` returns hunks
``(a_start, a_len, b_start, b_len, entries)`` with 1-based starts (a zero
length uses the line number *before* the hunk, 0 for an empty file); ``entries``
is the list of ``(op, line)`` tuples of the hunk, context included.  Changes
separated by at most ``2 * context`` unchanged lines end up in the same hunk.
"""

from difflib import SequenceMatcher

__all__ = ['diff', 'apply', 'unified']

# Rough ceiling on the number of inner steps spent by the exact Myers scan
# before giving up and falling back on difflib's anchors.
_WORK_LIMIT = 2_500_000


def _myers_core(ca, cb):
    """Exact minimal script between two lists; None if the scan is too big."""
    n, m = len(ca), len(cb)
    if n == 0:
        return [('+', x) for x in cb]
    if m == 0:
        return [('-', x) for x in ca]

    V = {1: 0}                 # V[k] = furthest x on diagonal k = x - y
    snaps = []                  # snaps[d] = dict(V) after round d
    d_found = -1
    work = 0
    for d in range(n + m + 1):
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and V.get(k - 1, 0) < V.get(k + 1, 0)):
                x = V.get(k + 1, 0)      # insertion: y += 1
            else:
                x = V.get(k - 1, 0) + 1  # deletion:  x += 1
            y = x - k
            x0 = x
            while x < n and y < m and ca[x] == cb[y]:
                x += 1
                y += 1
            work += (x - x0) + 1
            V[k] = x
            if x >= n and y >= m:
                d_found = d
                break
        snaps.append(dict(V))
        if d_found >= 0 or work > _WORK_LIMIT:
            break
    if d_found < 0:
        return None

    rev = []
    x, y = n, m
    for d in range(d_found, 0, -1):
        k = x - y
        vp = snaps[d - 1]
        if k == -d:
            pk = k + 1
        elif k == d:
            pk = k - 1
        elif vp.get(k - 1, 0) < vp.get(k + 1, 0):
            pk = k + 1
        else:
            pk = k - 1
        px = vp[pk]
        py = px - pk
        if pk == k - 1:                       # deletion of ca[px]
            rev.append(('-', ca[px]))
            sx, sy = px + 1, py
        else:                                 # insertion of cb[py]
            rev.append(('+', cb[py]))
            sx, sy = px, py + 1
        while x > sx and y > sy:              # the trailing snake
            rev.append((' ', ca[x - 1]))
            x -= 1
            y -= 1
        x, y = px, py
    while x > 0 and y > 0 and ca[x - 1] == cb[y - 1]:
        rev.append((' ', ca[x - 1]))
        x -= 1
        y -= 1
    rev.reverse()
    return rev


def _difflib_core(ca, cb):
    """Fallback: difflib anchors, exact (banded-free) Myers inside each gap."""
    sm = SequenceMatcher(None, ca, cb, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            out.extend((' ', x) for x in ca[i1:i2])
        else:
            sub = _myers_core(ca[i1:i2], cb[j1:j2])
            if sub is None:
                out.extend(('-', x) for x in ca[i1:i2])
                out.extend(('+', x) for x in cb[j1:j2])
            else:
                out.extend(sub)
    return out


def _group(script):
    """Within every run of changes, put all '-' before all '+'."""
    out = []
    dels = []
    ins = []
    for op, line in script:
        if op == ' ':
            if dels or ins:
                out.extend(('-', x) for x in dels)
                out.extend(('+', x) for x in ins)
                dels, ins = [], []
            out.append((' ', line))
        elif op == '-':
            dels.append(line)
        else:
            ins.append(line)
    if dels or ins:
        out.extend(('-', x) for x in dels)
        out.extend(('+', x) for x in ins)
    return out


def diff(a, b):
    """Minimal edit script turning list ``a`` into list ``b``."""
    a = list(a)
    b = list(b)
    n, m = len(a), len(b)

    lo = 0
    while lo < n and lo < m and a[lo] == b[lo]:
        lo += 1
    hi = 0
    while hi < n - lo and hi < m - lo and a[n - 1 - hi] == b[m - 1 - hi]:
        hi += 1

    ca = a[lo:n - hi]
    cb = b[lo:m - hi]
    core = _myers_core(ca, cb)
    if core is None:
        core = _difflib_core(ca, cb)

    script = [(' ', x) for x in a[:lo]]
    script.extend(core)
    script.extend((' ', x) for x in a[n - hi:])
    return _group(script)


def apply(a, script):
    """Rebuild ``b`` from ``a`` by replaying ``script``; ValueError on mismatch."""
    out = []
    i = 0
    n = len(a)
    for entry in script:
        op, line = entry
        if op == '+':
            out.append(line)
        elif op == '-':
            if i >= n:
                raise ValueError(
                    "script deletes line %d of a but a only has %d lines"
                    % (i + 1, n))
            if a[i] != line:
                raise ValueError(
                    "script deletes %r at line %d of a, found %r"
                    % (line, i + 1, a[i]))
            i += 1
        elif op == ' ':
            if i >= n:
                raise ValueError(
                    "script keeps line %d of a but a only has %d lines"
                    % (i + 1, n))
            if a[i] != line:
                raise ValueError(
                    "script keeps %r at line %d of a, found %r"
                    % (line, i + 1, a[i]))
            i += 1
            out.append(line)
        else:
            raise ValueError("unknown edit op %r" % (op,))
    if i != n:
        raise ValueError(
            "script accounts for %d of a's %d lines" % (i, n))
    return out


def unified(a, b, context=3):
    """Unified-diff hunks between ``a`` and ``b``."""
    script = diff(a, b)
    if all(op == ' ' for op, _ in script):
        return []
    ctx = int(context)
    if ctx < 0:
        ctx = 0

    n, m = len(a), len(b)
    pos = []                      # (a index, b index) before each entry
    ia = ib = 0
    for op, _ in script:
        pos.append((ia, ib))
        if op == ' ':
            ia += 1
            ib += 1
        elif op == '-':
            ia += 1
        else:
            ib += 1

    # maximal runs of changes, as [start, end) index ranges into script
    blocks = []
    i = 0
    size = len(script)
    while i < size:
        if script[i][0] != ' ':
            j = i
            while j < size and script[j][0] != ' ':
                j += 1
            blocks.append((i, j))
            i = j
        else:
            i += 1

    groups = []
    cur = [blocks[0]]
    for blk in blocks[1:]:
        if blk[0] - cur[-1][1] <= 2 * ctx:
            cur.append(blk)
        else:
            groups.append(cur)
            cur = [blk]
    groups.append(cur)

    hunks = []
    for g in groups:
        s = max(0, g[0][0] - ctx)
        e = min(size, g[-1][1] + ctx)
        a_s, b_s = pos[s]
        a_e, b_e = pos[e] if e < size else (n, m)
        a_len = a_e - a_s
        b_len = b_e - b_s
        a_start = a_s + 1 if a_len > 0 else a_s
        b_start = b_s + 1 if b_len > 0 else b_s
        hunks.append((a_start, a_len, b_start, b_len, script[s:e]))
    return hunks
