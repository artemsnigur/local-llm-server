"""Minimal diff (Myers O(ND) linear-space), script application and unified hunks.

Public API
----------
diff(a, b)                  -> list of (op, line) with op in ' ', '-', '+'
apply(a, script)             -> b  (ValueError if the script does not fit a)
unified(a, b, context=3)     -> list of (a_start, a_len, b_start, b_len, entries)
"""

import difflib

__all__ = ["diff", "apply", "unified"]

_EQ = (" ", None)
_MAX_MID_PROBE = 4096


# --------------------------------------------------------------------------
# Myers O(ND) difference (linear space divide & conquer)
# --------------------------------------------------------------------------

def _run_snakes(a, b, ai, bi, x, y, na, nb):
    """Extend along the diagonal while the lines are equal."""
    while x < na and y < nb and a[ai + x] == b[bi + y]:
        x += 1
        y += 1
    return x, y


def _find_middle(a, b, ai, bi, na, nb):
    """Return (x, y) splitting point of a[ai:ai+na] / b[bi:bi+nb]."""
    if na == 0:
        return 0, 0
    if nb == 0:
        return na, 0

    k0 = na - nb
    off = na + nb + 2
    size = 2 * off + 1
    fwd = [0] * size
    bwd = [off + k0]          # backward snake already taken at d' = 0
    bwd_by_d = [None]
    limit = min(off, _MAX_MID_PROBE)
    total = na + nb

    for d in range(0, limit + 1):
        lo = off - min(d, off)
        hi = off + min(d, off)
        if lo % 2:
            lo += 1
        x = fwd[off] if d == 0 else 0
        for k in range(lo - off, hi - off + 1, 2):
            if k == lo - off:
                x = fwd[k + 1 + off]
            elif k == hi - off:
                x = fwd[k - 1 + off] + 1
            else:
                up = fwd[k + 1 + off]
                left = fwd[k - 1 + off] + 1
                x = left if left > up else up
            y = x - k
            if x < na and y < nb:
                x, y = _run_snakes(a, b, ai, bi, x, y, na, nb)
            fwd[k + off] = x
        if fwd[off + k0] >= na:
            return off + k0 - off, fwd[off + k0] - k0

        if d > 0:
            blo = off + k0 - min(d, off)
            bhi = off + k0 + min(d, off)
            if blo % 2:
                blo += 1
            if d % 2 == 0:
                for k in range(bhi - off - k0, blo - off - k0 + 1, -2):
                    y = bwd[off + k + off]
                    if y > nb:
                        y = nb
                    x = k + y
                    if x > na:
                        x = na
                    if x > 0 and y > 0:
                        while x > 0 and y > 0 and a[ai + x - 1] == b[bi + y - 1]:
                            x -= 1
                            y -= 1
                    bwd[off + k + off] = y
            else:
                for k in range(blo - off - k0, bhi - off - k0 + 1, 2):
                    y = bwd[off + k + off]
                    if y > nb:
                        y = nb
                    x = k + y
                    if x > na:
                        x = na
                    if x > 0 and y > 0:
                        while x > 0 and y > 0 and a[ai + x - 1] == b[bi + y - 1]:
                            x -= 1
                            y -= 1
                    bwd[off + k + off] = y
            bwd_by_d.append(list(bwd))

        if d:
            best = None
            base = off + k0
            for k in range(lo - off, hi - off + 1, 2):
                xf = fwd[k + off]
                yf = xf - k
                if yf < 0 or yf > nb:
                    continue
                step = abs(k - k0)
                if step > d or step > off:
                    continue
                row = bwd_by_d[step] if step < len(bwd_by_d) else bwd
                yb = row[base + k]
                if yb > nb:
                    yb = nb
                xb = k + yb
                if xb > na:
                    xb = na
                if xb < 0:
                    xb = 0
                if xb <= xf:
                    tot = d + step
                    if best is None or tot < best[0]:
                        best = (tot, xb, yb)
            if best is not None:
                return best[1], best[2]
            if d >= total:
                break

    return na, 0


def _collect(a, b, ai, bi, na, nb, out):
    """Emit matching blocks for the region a[ai:ai+na] / b[bi:bi+nb]."""
    if na == 0 or nb == 0:
        return
    lo = 0
    hi = min(na, nb)
    while lo < hi and a[ai + lo] == b[bi + lo]:
        lo += 1
    if lo:
        out.append((ai, bi, lo))
        ai += lo
        bi += lo
        na -= lo
        nb -= lo
    if na == 0 or nb == 0:
        return
    end = min(na, nb)
    while end > 0 and a[ai + na - 1] == b[bi + nb - 1]:
        end -= 1
    if end:
        ai += na - end
        bi += nb - end
        na -= end
        nb -= end
    if na == 0 or nb == 0:
        return
    mx, my = _find_middle(a, b, ai, bi, na, nb)
    if mx == na and my == nb:
        _collect(a, b, ai, bi, na, nb - 1, out)
        _collect(a, b, ai + na - 1, bi + nb - 1, 1, 1, out)
        return
    if mx == 0 and my == 0:
        _collect(a, b, ai, bi, na - 1, nb - 1, out)
        _collect(a, b, ai + na - 1, bi + nb - 1, 1, 1, out)
        return
    if mx:
        _collect(a, b, ai, bi, mx, my, out)
    if mx < na and my < nb:
        _collect(a, b, ai + mx, bi + my, na - mx, nb - my, out)


def _matching_blocks(a, b):
    blocks = []
    _collect(a, b, 0, 0, len(a), len(b), blocks)
    blocks.sort()
    return blocks


def _script_from_blocks(blocks, n, m):
    out = []
    ai = bi = 0
    for x0, y0, ln in blocks:
        if x0 > ai:
            for i in range(ai, x0):
                out.append(('-', a[i]))
        if y0 > bi:
            for j in range(bi, y0):
                out.append(('+', b[j]))
        for t in range(ln):
            out.append((a[x0 + t], b[y0 + t]))
        ai = x0 + ln
        bi = y0 + ln
    if ai < n:
        for i in range(ai, n):
            out.append(('-', a[i]))
    if bi < m:
        for j in range(bi, m):
            out.append(('+', b[j]))
    return out


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------

def diff(a, b):
    """Minimal edit script (Myers) turning list a into list b."""
    a = list(a)
    b = list(b)
    n, m = len(a), len(b)
    if n == 0 and m == 0:
        return []
    if n == 0:
        return [('+', line) for line in b]
    if m == 0:
        return [('-', line) for line in a]
    return _script_from_blocks(_matching_blocks(a, b), n, m)


def apply(a, script):
    """Rebuild b from a and the script produced by diff()."""
    out = []
    ai = 0
    for item in script:
        try:
            op, line = item
        except (TypeError, ValueError):
            raise ValueError("malformed script entry: %r" % (item,))
        if op == ' ':
            if ai >= len(a) or a[ai] != line:
                raise ValueError("script does not fit a at position %d" % ai)
            out.append(line)
            ai += 1
        elif op == '-':
            if ai >= len(a) or a[ai] != line:
                raise ValueError("script does not fit a at position %d" % ai)
            ai += 1
        elif op == '+':
            out.append(line)
        else:
            raise ValueError("unknown operation %r" % (op,))
    if ai != len(a):
        raise ValueError("script does not cover all of a")
    return out


def unified(a, b, context=3):
    """List of hunks (a_start, a_len, b_start, b_len, entries), 1-based."""
    a = list(a)
    b = list(b)
    n, m = len(a), len(b)
    if n == m and a == b:
        return []
    script = diff(a, b)

    changes = []
    i = 0
    ns = len(script)
    while i < ns:
        if script[i][0] != ' ':
            j = i
            while j < ns and script[j][0] != ' ':
                j += 1
            changes.append((i, j))
            i = j
        else:
            i += 1
    if not changes:
        return []

    context = max(0, int(context))
    groups = []
    cur = list(changes[0])
    for ch in changes[1:]:
        start, end = cur[0], cur[1]
        eq = sum(1 for k in range(end, ch[0]) if script[k][0] == ' ')
        if eq <= 2 * context:
            cur[1] = ch[1]
        else:
            groups.append(cur)
            cur = list(ch)
    groups.append(cur)

    hunks = []
    for gs, ge in groups:
        hstart = max(0, gs - context)
        hend = min(ns, ge + context)
        entries = script[hstart:hend]
        a_pos = sum(1 for k in range(0, hstart) if script[k][0] in (' ', '-'))
        b_pos = sum(1 for k in range(0, hstart) if script[k][0] in (' ', '+'))
        a_len = sum(1 for op, _ in entries if op in (' ', '-'))
        b_len = sum(1 for op, _ in entries if op in (' ', '+'))
        a_start = a_pos + 1 if a_len else a_pos
        b_start = b_pos + 1 if b_len else b_pos
        hunks.append((a_start, a_len, b_start, b_len, entries))
    return hunks
