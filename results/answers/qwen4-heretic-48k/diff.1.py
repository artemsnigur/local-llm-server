"""Minimal line-based diff utilities (Python standard library only).

Three public functions work on lists of strings (lines):

``diff(a, b)``
    Return a *minimal* edit script: a list of ``(op, line)`` tuples with
    ``op`` in ``{' ', '-', '+'}``.  The count of ``'-'`` and ``'+'`` entries is
    the smallest possible (the script is built from a longest common
    subsequence).  Within a run of consecutive changes all ``'-'`` entries
    are emitted before the ``'+'`` ones.

``apply(a, script)``
    Rebuild ``b`` from ``a`` and the script; raise ``ValueError`` if the
    script does not fit ``a``.

``unified(a, b, context=3)``
    Return the unified-diff hunks as ``(a_start, a_len, b_start, b_len,
    entries)`` tuples with 1-based starts (when a side has length 0 the start
    is the line number *before* the hunk, i.e. ``0`` for an empty file).
    Changes separated by at most ``2 * context`` unchanged lines share a
    hunk; ``a == b`` yields no hunks at all.

The diff is computed with Myers' greedy O(ND) algorithm which is very fast for
inputs that differ by a handful of lines (3000 lines with few differences is
instantaneous); a difflib based fallback kicks in for pathological inputs.
"""

from array import array
from difflib import SequenceMatcher

__all__ = ["diff", "apply", "unified"]

# Above this edit distance we abandon Myers and fall back to difflib.
_MAX_MYERS_D = 900


# --------------------------------------------------------------------------- #
# internals
# --------------------------------------------------------------------------- #
def _myers_script(a, b):
    """Myers' O(ND) shortest edit script; returns a list of single-op entries.

    ``None`` is returned when the edit distance exceeds ``_MAX_MYERS_D``.
    """
    n, m = len(a), len(b)
    if n == 0:
        return [("+", line) for line in b]
    if m == 0:
        return [("-", line) for line in a]

    off = n + m + 1                     # diagonal k lives at index off + k
    size = 2 * off + 1
    v = array("i", bytes(4 * size))     # furthest x reached on each diagonal
    trace = []                          # per-stage window around diagonals 0
    limit = min(n + m, _MAX_MYERS_D)
    d_end = -1

    for d in range(limit + 1):
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v[off + k - 1] < v[off + k + 1]):
                x = v[off + k + 1]      # vertical move: insertion from b
            else:
                x = v[off + k - 1] + 1  # horizontal move: deletion from a
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1                  # follow the diagonal (free match)
                y += 1
            v[off + k] = x
            if x >= n and y >= m:
                d_end = d
                break
        trace.append(v[off - d - 1: off + d + 2])
        if d_end >= 0:
            break

    if d_end < 0:
        return None

    # Backtrack through the recorded stages.
    rev = []
    x = y = n
    for d in range(d_end, 0, -1):
        k = x - y
        vp = trace[d - 1]               # value on diagonal k' is vp[k' + d]
        if k == -d or (k != d and vp[k - 1 + d] < vp[k + 1 + d]):
            px = vp[k + 1 + d]          # came from diagonal k+1 (insertion)
            py = px - (k + 1)
            rev.append(("+", b[py]))
            sx = px
        else:
            px = vp[k - 1 + d]          # came from diagonal k-1 (deletion)
            py = px - (k - 1)
            rev.append(("-", a[px]))
            sx = px + 1
        sy = sx - k
        while x > sx:                   # undo the diagonal run
            x -= 1
            y -= 1
            rev.append((" ", a[x]))
        assert y == sy
        x, y = px, py
    while x > 0:                        # initial diagonal run (stage 0)
        x -= 1
        y -= 1
        rev.append((" ", a[x]))
    rev.reverse()
    return rev


def _difflib_script(a, b):
    """Fallback edit script built from difflib opcodes."""
    sm = SequenceMatcher(None, a, b, autojunk=False)
    ops = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for i in range(i1, i2):
                ops.append((" ", a[i]))
        elif tag == "delete":
            for i in range(i1, i2):
                ops.append(("-", a[i]))
        elif tag == "insert":
            for j in range(j1, j2):
                ops.append(("+", b[j]))
        else:  # replace
            for i in range(i1, i2):
                ops.append(("-", a[i]))
            for j in range(j1, j2):
                ops.append(("+", b[j]))
    return ops


def _group(ops):
    """Put every run of consecutive changes as all '-' before all '+'."""
    out = []
    i, n = 0, len(ops)
    while i < n:
        if ops[i][0] == " ":
            out.append(ops[i])
            i += 1
            continue
        minus, plus = [], []
        while i < n and ops[i][0] != " ":
            if ops[i][0] == "-":
                minus.append(ops[i][1])
            else:
                plus.append(ops[i][1])
            i += 1
        for line in minus:
            out.append(("-", line))
        for line in plus:
            out.append(("+", line))
    return out


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def diff(a, b):
    """Minimal edit script turning ``a`` into ``b``.

    >>> diff(['x', 'y'], ['x', 'z', 'y'])
    [(' ', 'x'), ('+', 'z'), (' ', 'y')]
    """
    a = list(a)
    b = list(b)
    ops = _myers_script(a, b)
    if ops is None:
        ops = _difflib_script(a, b)
    return _group(ops)


def apply(a, script):
    """Apply an edit script to ``a`` and return the resulting list ``b``.

    Raises ``ValueError`` when the script does not match ``a``.
    """
    a = list(a)
    out = []
    i = 0
    na = len(a)
    for entry in script:
        try:
            op, line = entry
        except (TypeError, ValueError):
            raise ValueError("malformed script entry: %r" % (entry,))
        if op == "+":
            out.append(line)
        elif op == "-":
            if i >= na or a[i] != line:
                raise ValueError(
                    "deletion of %r at position %d does not match a" % (line, i))
            i += 1
        elif op == " ":
            if i >= na or a[i] != line:
                raise ValueError(
                    "context %r at position %d does not match a" % (line, i))
            out.append(line)
            i += 1
        else:
            raise ValueError("unknown operation %r" % (op,))
    if i != na:
        raise ValueError("script left %d unprocessed line(s) of a" % (na - i))
    return out


def unified(a, b, context=3):
    """Unified diff hunks of ``a`` -> ``b``.

    Each hunk is ``(a_start, a_len, b_start, b_len, entries)`` with 1-based
    starts (a start of 0 means "before the first line", e.g. empty file) and
    ``entries`` the ``(op, line)`` tuples of the hunk including context.
    """
    script = diff(a, b)
    context = max(0, int(context))

    changed = [i for i, (op, _) in enumerate(script) if op != " "]
    if not changed:
        return []

    # group changes separated by at most 2*context unchanged lines
    groups = []
    g0 = g1 = changed[0]
    for idx in changed[1:]:
        if idx - g1 - 1 > 2 * context:
            groups.append((g0, g1))
            g0 = idx
        g1 = idx
    groups.append((g0, g1))

    total = len(script)
    hunks = []
    for lo_c, hi_c in groups:
        lo = max(0, lo_c - context)
        hi = min(total - 1, hi_c + context)
        entries = script[lo:hi + 1]

        a_idx = b_idx = 0
        for op, _ in script[:lo]:
            if op in (" ", "-"):
                a_idx += 1
            if op in (" ", "+"):
                b_idx += 1
        a_len = b_len = 0
        for op, _ in entries:
            if op in (" ", "-"):
                a_len += 1
            if op in (" ", "+"):
                b_len += 1

        a_start = a_idx + 1 if a_len else a_idx
        b_start = b_idx + 1 if b_len else b_idx
        hunks.append((a_start, a_len, b_start, b_len, list(entries)))
    return hunks


if __name__ == "__main__":
    a = ["l%d" % i for i in range(3000)]
    b = list(a)
    b[100] = "CHANGED"
    b.insert(2000, "INSERTED")
    del b[2900]
    s = diff(a, b)
    assert apply(a, s) == b
    hunks = unified(a, b)
    assert len(hunks) == 3
    assert hunks[0] == (98, 3, 98, 3, s[97:100])
    a2 = ["x"]
    b2 = ["y"]
    assert diff(a2, b2) == [("-", "x"), ("+", "y")]
    assert unified([], ["n"]) == [(0, 0, 1, 1, [("+", "n")])]
    assert unified(["n"], []) == [(1, 1, 0, 0, [("-", "n")])]
    assert unified(["a", "b"], ["a", "b"]) == []
    print("self-check OK")
