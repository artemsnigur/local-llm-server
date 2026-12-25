"""Minimal edit scripts, patch application and unified diff hunks.

The module provides three public functions working on lists of strings:

``diff(a, b)``
    Return a *minimal* edit script turning ``a`` into ``b`` as a list of
    ``(op, line)`` tuples with ``op`` in ``' '``, ``'-'`` or ``'+'``.
    The number of ``'-'`` and ``'+'`` entries is minimal, and every run of
    consecutive changes lists all deletions before all insertions.

``apply(a, script)``
    Apply such a script to ``a`` and return the resulting list; a script that
    does not fit ``a`` raises ``ValueError``.

``unified(a, b, context=3)``
    Return the hunks of the unified diff of ``a`` and ``b`` as tuples
    ``(a_start, a_len, b_start, b_len, entries)`` with 1-based starts.
"""

import difflib

__all__ = ["diff", "apply", "unified"]


# Safety valve for pathological input: above this many edit steps the greedy
# Myers search hands over to a difflib based fallback.  Inputs of 3000 lines
# with only a few differences need far fewer steps than this.
_MAX_D = 2000


# ---------------------------------------------------------------------------
# internal helpers: minimal edit scripts with positions
# ---------------------------------------------------------------------------

def _fallback_ops(a, b):
    """Edit script for huge edit distances (rarely used, keeps runtime sane)."""
    ops = []
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "replace":
            for i in range(i1, i2):
                ops.append(("-", i, None))
            for j in range(j1, j2):
                ops.append(("+", None, j))
        elif tag == "delete":
            for i in range(i1, i2):
                ops.append(("-", i, None))
        elif tag == "insert":
            for j in range(j1, j2):
                ops.append(("+", None, j))
        else:
            for t in range(i2 - i1):
                ops.append((" ", i1 + t, j1 + t))
    return ops


def _middle_ops(a, b):
    """Minimal edit script between ``a`` and ``b`` (Myers' greedy algorithm).

    Entries are ``(op, i, j)`` tuples where ``i`` is the index into ``a``
    (``None`` for insertions) and ``j`` the index into ``b`` (``None`` for
    deletions).
    """
    n = len(a)
    m = len(b)
    if n == 0:
        return [("+", None, j) for j in range(m)]
    if m == 0:
        return [("-", i, None) for i in range(n)]

    # Forward greedy search.  snaps[d] holds the furthest reaching x value for
    # every diagonal k in [-d, d] (index k + d) after d non-diagonal steps.
    snaps = []
    best = -1
    for d in range(n + m + 1):
        cur = [0] * (2 * d + 1)
        prev = snaps[d - 1] if d else None
        poff = d - 1
        reached = False
        for k in range(-d, d + 1, 2):
            if d == 0:
                xk = 0
            elif k == -d:
                xk = prev[k + 1 + poff]          # insertion
            elif k == d:
                xk = prev[k - 1 + poff] + 1      # deletion
            else:
                left = prev[k - 1 + poff] + 1
                right = prev[k + 1 + poff]
                xk = left if left > right else right
            yk = xk - k
            while xk < n and yk < m and a[xk] == b[yk]:
                xk += 1
                yk += 1
            cur[k + d] = xk
            if xk >= n and yk >= m:
                reached = True
                break
        snaps.append(cur)
        if reached:
            best = d
            break
        if d >= _MAX_D:
            break
    if best < 0:
        return _fallback_ops(a, b)
    if best == 0:                               # the two parts are identical
        return [(" ", t, t) for t in range(n)]

    # Walk the recorded frontiers back from the end point (n, m).
    ops = []
    x = n
    y = m
    k = n - m
    for d in range(best, 0, -1):
        prev = snaps[d - 1]
        poff = d - 1
        if k == -d:
            pk = k + 1
        elif k == d:
            pk = k - 1
        else:
            left = prev[k - 1 + poff] + 1
            right = prev[k + 1 + poff]
            pk = k - 1 if left > right else k + 1
        px = prev[pk + poff]
        py = px - pk
        if pk == k - 1:                         # horizontal move: deletion
            ops.append(("-", px, None))
            mx = px + 1
            my = py
        else:                                   # vertical move: insertion
            ops.append(("+", None, py))
            mx = px
            my = py + 1
        while mx < x and my < y:                # the snake (unchanged lines)
            ops.append((" ", mx, my))
            mx += 1
            my += 1
        x = px
        y = py
        k = pk
    ops.reverse()
    return ops


def _ops(a, b):
    """Complete edit script between ``a`` and ``b`` (indices into both)."""
    n = len(a)
    m = len(b)
    pre = 0
    while pre < n and pre < m and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < n - pre and suf < m - pre and a[n - 1 - suf] == b[m - 1 - suf]:
        suf += 1
    ops = [(" ", i, i) for i in range(pre)]
    if suf:
        for op, i, j in _middle_ops(a[pre:n - suf], b[pre:m - suf]):
            if op == " ":
                ops.append((op, i + pre, j + pre))
            elif op == "-":
                ops.append((op, i + pre, None))
            else:
                ops.append((op, None, j + pre))
    else:
        for op, i, j in _middle_ops(a[pre:], b[pre:]):
            ops.append((op, i, j))
    for t in range(suf):
        ops.append((" ", n - suf + t, m - suf + t))
    return ops


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def diff(a, b):
    """Return the minimal edit script that turns the list ``a`` into ``b``.

    The script is a list of ``(op, line)`` tuples, where ``op`` is ``' '`` for
    an unchanged line, ``'-'`` for a line removed from ``a`` and ``'+'`` for a
    line inserted from ``b``.  The number of ``'-'`` and ``'+'`` entries is as
    small as possible and within a run of consecutive changes all deletions
    come before all insertions.
    """
    a = list(a)
    b = list(b)
    out = []
    deletions = []
    insertions = []
    for op, i, j in _ops(a, b):
        if op == "-":
            deletions.append(("-", a[i]))
        elif op == "+":
            insertions.append(("+", b[j]))
        else:
            if deletions:
                out.extend(deletions)
                del deletions[:]
            if insertions:
                out.extend(insertions)
                del insertions[:]
            out.append((" ", a[i]))
    out.extend(deletions)
    out.extend(insertions)
    return out


def apply(a, script):
    """Apply an edit script to the list ``a`` and return the resulting list.

    Raises ``ValueError`` if the script does not fit ``a`` (it demands more
    unchanged or deleted lines than ``a`` contains, or holds a malformed
    entry).
    """
    result = []
    pos = 0
    limit = len(a)
    for entry in script:
        try:
            op, line = entry
        except (TypeError, ValueError):
            raise ValueError("malformed edit script entry: %r" % (entry,))
        if op == "+":
            result.append(line)
        elif op == "-" or op == " ":
            if pos >= limit:
                raise ValueError(
                    "edit script does not fit a: line %d of the script "
                    "refers to a line beyond the end of a (%d lines)"
                    % (pos + 1, limit)
                )
            if op == " ":
                result.append(line)
            pos += 1
        else:
            raise ValueError("unknown edit operation: %r" % (op,))
    return result


def unified(a, b, context=3):
    """Return the unified diff hunks of ``a`` and ``b``.

    Each hunk is a tuple ``(a_start, a_len, b_start, b_len, entries)`` with
    1-based line starts; when a side is not touched at all its length is 0 and
    its start is the line number *before* the hunk (0 for an empty file).
    ``entries`` is the list of ``(op, line)`` tuples of the hunk.  Changes
    separated by at most ``2 * context`` unchanged lines share one hunk;
    nothing is returned when ``a == b``.
    """
    if context is None:
        context = 3
    context = int(context)
    if context < 0:
        context = 0
    a = list(a)
    b = list(b)

    ops = _ops(a, b)
    total = len(ops)

    # a_lines[k] / b_lines[k] = number of lines of a resp. b before ops[k]
    a_lines = [0] * (total + 1)
    b_lines = [0] * (total + 1)
    na = 0
    nb = 0
    for k in range(total):
        a_lines[k] = na
        b_lines[k] = nb
        op = ops[k][0]
        if op == "+":
            nb += 1
        else:
            na += 1
    a_lines[total] = na
    b_lines[total] = nb

    # maximal runs of changed operations, merging close ones
    groups = []
    k = 0
    while k < total:
        if ops[k][0] != " ":
            start = k
            while k < total and ops[k][0] != " ":
                k += 1
            if groups and start - groups[-1][1] <= 2 * context:
                groups[-1][1] = k
            else:
                groups.append([start, k])
        else:
            k += 1

    hunks = []
    for start, end in groups:
        lo = start - context
        if lo < 0:
            lo = 0
        hi = end + context
        if hi > total:
            hi = total
        entries = []
        a_len = 0
        b_len = 0
        for op, i, j in ops[lo:hi]:
            if op == "-":
                entries.append(("-", a[i]))
                a_len += 1
            elif op == "+":
                entries.append(("+", b[j]))
                b_len += 1
            else:
                entries.append((" ", a[i]))
                a_len += 1
                b_len += 1
        a_start = a_lines[lo] + 1 if a_len else a_lines[lo]
        b_start = b_lines[lo] + 1 if b_len else b_lines[lo]
        hunks.append((a_start, a_len, b_start, b_len, entries))
    return hunks
