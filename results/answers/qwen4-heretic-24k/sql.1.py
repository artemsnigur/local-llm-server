```python
"""A tiny, dependency-free SQL SELECT engine.

Supported grammar
-----------------
SELECT [DISTINCT] items FROM t [alias]
       [[LEFT [OUTER]] JOIN u [alias] ON cond]...
       [WHERE cond] [GROUP BY exprs] [HAVING cond]
       [ORDER BY expr [ASC|DESC], ...] [LIMIT n [OFFSET m]]

Keywords are case-insensitive.  Unknown tables/columns raise ``KeyError``,
broken SQL raises ``SyntaxError``.
"""

import re
from functools import cmp_to_key

__all__ = ["query"]


_KEYWORDS = frozenset({
    'select', 'distinct', 'from', 'join', 'left', 'outer', 'on', 'where',
    'group', 'by', 'having', 'order', 'asc', 'desc', 'limit', 'offset',
    'and', 'or', 'not', 'in', 'like', 'is', 'null', 'as',
})
_AGGS = frozenset({'count', 'sum', 'avg', 'min', 'max'})
_CMP_OPS = frozenset({'=', '!=', '<>', '<', '<=', '>', '>='})


# --------------------------------------------------------------------------
# tokenizer
# --------------------------------------------------------------------------
def _tokenize(sql):
    toks = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
            continue
        if c == "'":
            buf = []
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            if j >= n:
                raise SyntaxError("unterminated string literal at position %d" % i)
            toks.append(('str', ''.join(buf), i, j + 1))
            i = j + 1
            continue
        if c.isdigit() or (c == '.' and i + 1 < n and sql[i + 1].isdigit()):
            j = i
            is_float = False
            while j < n and sql[j].isdigit():
                j += 1
            if j < n and sql[j] == '.' and not (j + 1 < n and sql[j + 1].isalpha()):
                is_float = True
                j += 1
                while j < n and sql[j].isdigit():
                    j += 1
            text = sql[i:j]
            toks.append(('num', float(text) if is_float else int(text), i, j))
            i = j
            continue
        if c.isalpha() or c == '_':
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == '_'):
                j += 1
            word = sql[i:j]
            low = word.lower()
            if low in _KEYWORDS:
                toks.append(('kw', low, i, j))
            else:
                toks.append(('id', word, i, j))
            i = j
            continue
        two = sql[i:i + 2]
        if two in ('!=', '<>', '<=', '>='):
            toks.append(('op', two, i, i + 2))
            i += 2
            continue
        if c in '=<>+-*/(),.':
            toks.append(('op', c, i, i + 1))
            i += 1
            continue
        raise SyntaxError("unexpected character %r at position %d" % (c, i))
    toks.append(('eof', None, n, n))
    return toks


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------
class _Parser(object):
    def __init__(self, sql, toks):
        self.sql = sql
        self.toks = toks
        self.i = 0

    # -- helpers ----------------------------------------------------------
    def peek(self, k=0):
        idx = self.i + k
        if idx >= len(self.toks):
            idx = len(self.toks) - 1
        return self.toks[idx]

    def at_kw(self, kw):
        t = self.toks[self.i]
        return t[0] == 'kw' and t[1] == kw

    def at_op(self, op):
        t = self.toks[self.i]
        return t[0] == 'op' and t[1] == op

    def advance(self):
        t = self.toks[self.i]
        if t[0] != 'eof':
            self.i += 1
        return t

    def err(self, msg):
        t = self.toks[self.i]
        show = t[1] if t[1] is not None else '<end of input>'
        raise SyntaxError("%s (near %r at offset %d)" % (msg, show, t[2]))

    def expect_kw(self, kw):
        if not self.at_kw(kw):
            self.err("expected %s" % kw.upper())
        return self.advance()

    def expect_op(self, op):
        if not self.at_op(op):
            self.err("expected %r" % op)
        return self.advance()

    def expect_id(self, what):
        t = self.peek()
        if t[0] != 'id':
            self.err("expected %s" % what)
        return self.advance()[1]

    # -- query ------------------------------------------------------------
    def parse_select(self):
        self.expect_kw('select')
        distinct = False
        if self.at_kw('distinct'):
            self.advance()
            distinct = True
        items = self.parse_items()
        self.expect_kw('from')
        base = self.parse_table_ref()
        joins = []
        while True:
            if self.at_kw('join'):
                self.advance()
                joins.append(self.parse_join(False))
            elif self.at_kw('left'):
                self.advance()
                if self.at_kw('outer'):
                    self.advance()
                self.expect_kw('join')
                joins.append(self.parse_join(True))
            else:
                break
        where = None
        if self.at_kw('where'):
            self.advance()
            where, _src = self.parse_expr_src()
        group_by = []
        if self.at_kw('group'):
            self.advance()
            self.expect_kw('by')
            while True:
                node, _s = self.parse_expr_src()
                group_by.append(node)
                if self.at_op(','):
                    self.advance()
                    continue
                break
        having = None
        if self.at_kw('having'):
            self.advance()
            having, _s = self.parse_expr_src()
        order_by = []
        if self.at_kw('order'):
            self.advance()
            self.expect_kw('by')
            while True:
                node, src = self.parse_expr_src()
                desc = False
                if self.at_kw('asc'):
                    self.advance()
                elif self.at_kw('desc'):
                    self.advance()
                    desc = True
                order_by.append((node, src, desc))
                if self.at_op(','):
                    self.advance()
                    continue
                break
        limit = None
        offset = 0
        if self.at_kw('limit'):
            self.advance()
            t = self.peek()
            if t[0] != 'num' or not isinstance(t[1], int):
                self.err("LIMIT expects a non-negative integer")
            limit = self.advance()[1]
            if limit < 0:
                raise SyntaxError("LIMIT must be >= 0")
            if self.at_kw('offset'):
                self.advance()
                t = self.peek()
                if t[0] != 'num' or not isinstance(t[1], int):
                    self.err("OFFSET expects a non-negative integer")
                offset = self.advance()[1]
                if offset < 0:
                    raise SyntaxError("OFFSET must be >= 0")
        if self.toks[self.i][0] != 'eof':
            self.err("trailing input after clause")
        return {
            'distinct': distinct, 'items': items, 'from': base, 'joins': joins,
            'where': where, 'group_by': group_by, 'having': having,
            'order_by': order_by, 'limit': limit, 'offset': offset,
        }

    def parse_table_ref(self):
        name = self.expect_id("table name")
        alias = None
        if self.at_kw('as'):
            self.advance()
            alias = self.expect_id("alias")
        elif self.peek()[0] == 'id':
            alias = self.advance()[1]
        return (name, alias)

    def parse_join(self, is_left):
        name, alias = self.parse_table_ref()
        self.expect_kw('on')
        cond, _src = self.parse_expr_src()
        return (name, alias, is_left, cond)

    def parse_items(self):
        items = []
        while True:
            t0, t1, t2 = self.peek(0), self.peek(1), self.peek(2)
            if t0[0] == 'id' and t1[0] == 'op' and t1[1] == '.' \
                    and t2[0] == 'op' and t2[1] == '*':
                self.advance()
                self.advance()
                self.advance()
                items.append(('star', t0[1], None))
            elif self.at_op('*'):
                self.advance()
                items.append(('star', None, None))
            else:
                node, src = self.parse_expr_src()
                alias = None
                if self.at_kw('as'):
                    self.advance()
                    alias = self.expect_id("alias")
                items.append((node, src, alias))
            if self.at_op(','):
                self.advance()
                continue
            break
        return items

    # -- expressions ------------------------------------------------------
    def parse_expr_src(self):
        start = self.toks[self.i][2]
        node = self.parse_or()
        end = self.toks[self.i - 1][3]
        return node, self.sql[start:end].strip()

    def parse_or(self):
        node = self.parse_and()
        while self.at_kw('or'):
            self.advance()
            node = ('bin', 'or', node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_not()
        while self.at_kw('and'):
            self.advance()
            node = ('bin', 'and', node, self.parse_not())
        return node

    def parse_not(self):
        if self.at_kw('not'):
            self.advance()
            return ('un', 'not', self.parse_not())
        return self.parse_cmp()

    def parse_cmp(self):
        left = self.parse_add()
        t = self.peek()
        if t[0] == 'op' and t[1] in _CMP_OPS:
            op = self.advance()[1]
            return ('cmp', op, left, self.parse_add())
        if self.at_kw('is'):
            self.advance()
            neg = False
            if self.at_kw('not'):
                self.advance()
                neg = True
            self.expect_kw('null')
            return ('isnull', left, neg)
        if self.at_kw('like'):
            self.advance()
            return ('like', left, self.parse_pattern(), False)
        if self.at_kw('not'):
            nxt = self.peek(1)
            if nxt[0] == 'kw' and nxt[1] in ('in', 'like'):
                self.advance()
                if nxt[1] == 'in':
                    return ('in', left, self.parse_expr_list(), True)
                return ('like', left, self.parse_pattern(), True)
        return left

    def parse_pattern(self):
        t = self.peek()
        if t[0] != 'str':
            self.err("expected a string literal after LIKE")
        return self.advance()[1]

    def parse_expr_list(self):
        self.expect_op('(')
        vals = []
        while True:
            node, _src = self.parse_expr_src()
            vals.append(node)
            if self.at_op(','):
                self.advance()
                continue
            break
        self.expect_op(')')
        return vals

    def parse_add(self):
        node = self.parse_mul()
        while self.at_op('+') or self.at_op('-'):
            op = self.advance()[1]
            node = ('bin', op, node, self.parse_mul())
        return node

    def parse_mul(self):
        node = self.parse_unary()
        while self.at_op('*') or self.at_op('/'):
            op = self.advance()[1]
            node = ('bin', op, node, self.parse_unary())
        return node

    def parse_unary(self):
        if self.at_op('-'):
            self.advance()
            return ('un', '-', self.parse_unary())
        if self.at_op('+'):
            self.advance()
            return self.parse_unary()
        return self.parse_primary()

    def parse_primary(self):
        t = self.peek()
        if t[0] == 'op' and t[1] == '(':
            self.advance()
            node = self.parse_or()
            self.expect_op(')')
            return node
        if t[0] == 'num':
            self.advance()
            return ('lit', t[1])
        if t[0] == 'str':
            self.advance()
            return ('lit', t[1])
        if t[0] == 'kw' and t[1] == 'null':
            self.advance()
            return ('null',)
        if t[0] == 'id':
            name = self.advance()[1]
            if self.at_op('('):
                self.advance()
                return self.parse_call(name)
            if self.at_op('.'):
                self.advance()
                return ('col', name, self.expect_id("column name"))
            return ('col', None, name)
        self.err("unexpected token in expression")

    def parse_call(self, name):
        fn = name.lower()
        if fn not in _AGGS:
            self.err("unknown aggregate function %s" % name)
        is_star = False
        distinct = False
        arg = None
        if self.at_op('*'):
            self.advance()
            if fn != 'count':
                self.err("%s(*) is not supported, only COUNT(*)" % fn.upper())
            is_star = True
        else:
            if self.at_kw('distinct'):
                self.advance()
                distinct = True
            arg, _src = self.parse_expr_src()
        self.expect_op(')')
        return ('agg', fn, arg, distinct, is_star)


# --------------------------------------------------------------------------
# evaluation helpers
# --------------------------------------------------------------------------
class _Ctx(object):
    __slots__ = ('row', 'rows', 'out')

    def __init__(self, row, rows, out):
        self.row = row
        self.rows = rows
        self.out = out


def _merge_row(m, alias, row):
    for k, v in row.items():
        m[alias + '.' + k] = v
        if k not in m:
            m[k] = v


def _union_keys(rows):
    keys = []
    seen = set()
    for r in rows:
        for k in r:
            if k not in seen:
                seen.add(k)
                keys.append(k)
    return keys


def _star_columns(m, table):
    if table is None:
        return [k for k in m if '.' not in k]
    pfx = table + '.'
    return [k[len(pfx):] for k in m if k.startswith(pfx)]


def _col(row, qual, name):
    if row is None:
        return None
    if qual is not None:
        key = qual + '.' + name
        if key in row:
            return row[key]
        raise KeyError(key)
    if name in row:
        return row[name]
    raise KeyError(name)


def _cmp(a, b):
    try:
        if a < b:
            return -1
        if a > b:
            return 1
        return 0
    except TypeError:
        sa, sb = str(a), str(b)
        if sa < sb:
            return -1
        if sa > sb:
            return 1
        return 0


def _truth(v):
    if v is None:
        return False
    return bool(v)


def _and(a, b):
    if a is False or b is False:
        return False
    if a is None or b is None:
        return None
    return bool(a) and bool(b)


def _or(a, b):
    if a is True or b is True:
        return True
    if a is None or b is None:
        return None
    return False


def _like(value, pattern):
    if value is None:
        return None
    s = value if isinstance(value, str) else str(value)
    parts = []
    for ch in pattern:
        if ch == '%':
            parts.append('.*')
        elif ch == '_':
            parts.append('.')
        else:
            parts.append(re.escape(ch))
    return re.fullmatch(''.join(parts), s) is not None


def _in(value, values):
    if value is None:
        return None
    unknown = False
    for v in values:
        if v is None:
            unknown = True
            continue
        try:
            if _cmp(value, v) == 0:
                return True
        except Exception:
            unknown = True
    return None if unknown else False


def _num(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _hashkey(v):
    if isinstance(v, tuple):
        return ('t', tuple(_hashkey(x) for x in v))
    if isinstance(v, list):
        return ('l', tuple(_hashkey(x) for x in v))
    if isinstance(v, dict):
        return ('d', tuple(sorted((str(k), _hashkey(x)) for k, x in v.items())))
    try:
        hash(v)
    except TypeError:
        return ('r', repr(v))
    return ('v', v)


def _has_agg(node):
    if not isinstance(node, tuple) or not node:
        return False
    if node[0] == 'agg':
        return True
    for child in node[1:]:
        if isinstance(child, tuple) and child and isinstance(child[0], str):
            if _has_agg(child):
                return True
        elif isinstance(child, list):
            for c in child:
                if _has_agg(c):
                    return True
    return False


def _eval(node, ctx):
    tag = node[0]
    if tag == 'lit':
        return node[1]
    if tag == 'null':
        return None
    if tag == 'col':
        return _col(ctx.row, node[1], node[2])
    if tag == 'cmp':
        a = _eval(node[2], ctx)
        b = _eval(node[3], ctx)
        if a is None or b is None:
            return None
        try:
            return _cmp(a, b) == 0
        except Exception:
            return None
    if tag == 'bin':
        op = node[1]
        if op == 'and':
            return _and(_eval(node[2], ctx), _eval(node[3], ctx))
        if op == 'or':
            return _or(_eval(node[2], ctx), _eval(node[3], ctx))
        a = _eval(node[2], ctx)
        b = _eval(node[3], ctx)
        if a is None or b is None:
            return None
        if op == '+':
            return a + b
        if op == '-':
            return a - b
        if op == '*':
            return a * b
        if b == 0:
            return None
        return a / b
    if tag == 'un':
        v = _eval(node[2], ctx)
        if node[1] == 'not':
            return None if v is None else (not bool(v))
        if v is None:
            return None
        return -v
    if tag == 'isnull':
        res = _eval(node[1], ctx) is None
        return (not res) if node[2] else res
    if tag == 'like':
        res = _like(_eval(node[1], ctx), node[2])
        return (not res) if node[3] else res
    if tag == 'in':
        res = _in(_eval(node[1], ctx), [_eval(x, ctx) for x in node[2]])
        return (not res) if node[3] else res
    if tag == 'agg':
        return _agg(node, ctx)
    raise SyntaxError("cannot evaluate node %r" % (node,))


def _agg(node, ctx):
    _, fn, arg, distinct, is_star = node
    rows = tuple(ctx.rows) if ctx.rows else ()
    if is_star:
        return len(rows)
    vals = []
    for r in rows:
        v = _eval(arg, _Ctx(r, rows, ctx.out))
        if v is not None:
            vals.append(v)
    if fn == 'count':
        if not distinct:
            return len(vals)
        seen = set()
        cnt = 0
        for v in vals:
            k = _hashkey(v)
            if k not in seen:
                seen.add(k)
                cnt += 1
        return cnt
    if not vals:
        return None
    if fn == 'sum':
        if all(isinstance(v, (int, float)) for v in vals):
            return sum(vals)
        total = 0.0
        for v in vals:
            total += _num(v)
        return total
    if fn == 'avg':
        total = 0.0
        for v in vals:
            total += _num(v)
        return total / len(vals)
    key = cmp_to_key(_cmp)
    if fn == 'min':
        return min(vals, key=key)
    return max(vals, key=key)


def _sort_values(a, b, desc):
    an = a is None
    bn = b is None
    if an and bn:
        return 0
    if an:
        return 1 if desc else -1
    if bn:
        return -1 if desc else 1
    r = _cmp(a, b)
    return -r if desc else r


def _out_key(node, src, alias):
    if alias is not None:
        return alias
    if node[0] == 'col':
        return node[2]
    return src


def _order_value(node, ctx, out):
    if node[0] == 'col' and node[1] is None:
        low = node[2].lower()
        for k in out:
            if k.lower() == low:
                return out[k]
    return _eval(node, ctx)


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------
def _execute(q, tables):
    def resolve(name, alias):
        if name not in tables:
            raise KeyError(name)
        return name, (alias if alias is not None else name)

    bname, balias = resolve(q['from'][0], q['from'][1])
    rows = []
    for r in tables[bname]:
        m = {}
        _merge_row(m, balias, r)
        rows.append(m)

    for tname, talias, is_left, cond in q['joins']:
        jname, jalias = resolve(tname, talias)
        jrows = tables[jname]
        jcols = _union_keys(jrows)
        merged = []
        for m in rows:
            matched = False
            for jr in jrows:
                mm = dict(m)
                _merge_row(mm, jalias, jr)
                if _truth(_eval(cond, _Ctx(mm, (mm,), {}))):
                    merged.append(mm)
                    matched = True
            if is_left and not matched:
                mm = dict(m)
                for c in jcols:
                    mm.setdefault(jalias + '.' + c, None)
                    mm.setdefault(c, None)
                merged.append(mm)
        rows = merged

    if q['where'] is not None:
        rows = [m for m in rows if _truth(_eval(q['where'], _Ctx(m, (m,), {})))]

    has_agg = any(_has_agg(item[0]) for item in q['items'])
    if q['having'] is not None and _has_agg(q['having']):
        has_agg = True

    gexprs = q['group_by']
    if gexprs:
        groups = []
        index = {}
        for m in rows:
            ctx = _Ctx(m, (m,), {})
            key = tuple(_eval(e, ctx) for e in gexprs)
            hk = _hashkey(key)
            pos = index.get(hk)
            if pos is None:
                index[hk] = len(groups)
                groups.append([key, [m]])
            else:
                groups[pos][1].append(m)
    else:
        if rows or has_agg:
            groups = [[None, list(rows)]]
        else:
            groups = []

    if q['having'] is not None:
        hav = q['having']
        kept = []
        for grp in groups:
            ctx = _Ctx(grp[1][0] if grp[1] else None, tuple(grp[1]), {})
            if _truth(_eval(hav, ctx)):
                kept.append(grp)
        groups = kept

    out_rows = []
    for _key, grp in groups:
        rep = grp[0] if grp else None