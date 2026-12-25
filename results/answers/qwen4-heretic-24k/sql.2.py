```python
"""Mini SQL SELECT engine (standard library only)."""

import re
from functools import cmp_to_key

_KEYWORDS = frozenset({
    'SELECT', 'DISTINCT', 'FROM', 'WHERE', 'GROUP', 'BY', 'HAVING', 'ORDER',
    'LIMIT', 'OFFSET', 'JOIN', 'LEFT', 'OUTER', 'ON', 'AND', 'OR', 'NOT',
    'IN', 'LIKE', 'IS', 'NULL', 'ASC', 'DESC', 'AS',
})
_AGGREGATES = frozenset({'COUNT', 'SUM', 'AVG', 'MIN', 'MAX'})
_CMP_OPS = frozenset({'=', '!=', '<>', '<', '<=', '>', '>='})


class _Token(object):
    __slots__ = ('kind', 'value', 'start', 'end')

    def __init__(self, kind, value, start, end):
        self.kind = kind
        self.value = value
        self.start = start
        self.end = end


def _tokenize(sql):
    toks = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "'":
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    raise SyntaxError('unterminated string literal')
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    j += 1
                    break
                buf.append(sql[j])
                j += 1
            toks.append(_Token('str', ''.join(buf), i, j))
            i = j
            continue
        if ch.isdigit() or (ch == '.' and i + 1 < n and sql[i + 1].isdigit()):
            j = i
            is_float = False
            while j < n and sql[j].isdigit():
                j += 1
            if j < n and sql[j] == '.' and j + 1 < n and sql[j + 1].isdigit():
                is_float = True
                j += 1
                while j < n and sql[j].isdigit():
                    j += 1
            if j < n and sql[j] in 'eE':
                k = j + 1
                if k < n and sql[k] in '+-':
                    k += 1
                if k < n and sql[k].isdigit():
                    is_float = True
                    j = k
                    while j < n and sql[j].isdigit():
                        j += 1
            text = sql[i:j]
            toks.append(_Token('num', float(text) if is_float else int(text), i, j))
            i = j
            continue
        if ch.isalpha() or ch == '_':
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == '_'):
                j += 1
            word = sql[i:j]
            toks.append(_Token('kw' if word.upper() in _KEYWORDS else 'id', word, i, j))
            i = j
            continue
        two = sql[i:i + 2]
        if two in ('<=', '>=', '<>', '!='):
            toks.append(_Token('op', two, i, i + 2))
            i += 2
            continue
        if ch in '=+-*/()<>,.':
            toks.append(_Token('op', ch, i, i + 1))
            i += 1
            continue
        raise SyntaxError('unexpected character %r at position %d' % (ch, i))
    toks.append(_Token('eof', '', n, n))
    return toks


class _Parser(object):
    def __init__(self, sql, toks):
        self.sql = sql
        self.toks = toks
        self.i = 0

    def _peek(self, k=0):
        idx = self.i + k
        if idx >= len(self.toks):
            idx = len(self.toks) - 1
        return self.toks[idx]

    def _at_kw(self, word):
        t = self._peek()
        return t.kind == 'kw' and t.value.upper() == word

    def _at_op(self, s):
        t = self._peek()
        return t.kind == 'op' and t.value == s

    def _advance(self):
        t = self.toks[self.i]
        if t.kind != 'eof':
            self.i += 1
        return t

    def _expect_kw(self, word):
        if not self._at_kw(word):
            raise SyntaxError('expected keyword %s near %r' % (word, self._peek().value))
        return self._advance()

    def _expect_op(self, s):
        if not self._at_op(s):
            raise SyntaxError('expected %r near %r' % (s, self._peek().value))
        return self._advance()

    # ---------- select ----------
    def parse(self):
        self._expect_kw('SELECT')
        distinct = False
        if self._at_kw('DISTINCT'):
            self._advance()
            distinct = True
        items = [self._parse_item()]
        while self._at_op(','):
            self._advance()
            items.append(self._parse_item())
        self._expect_kw('FROM')
        tname, talias = self._parse_table()
        joins = []
        while True:
            nxt = self._peek()
            is_join = nxt.kind == 'kw' and nxt.value.upper() == 'JOIN'
            if not is_join and nxt.kind == 'kw' and nxt.value.upper() == 'LEFT':
                nx2 = self._peek(1)
                is_join = nx2.kind == 'kw' and nx2.value.upper() in ('JOIN', 'OUTER')
            if not is_join:
                break
            left = False
            if self._at_kw('LEFT'):
                self._advance()
                left = True
            if self._at_kw('OUTER'):
                self._advance()
            self._expect_kw('JOIN')
            jname, jalias = self._parse_table()
            self._expect_kw('ON')
            cond = self._parse_expr()
            joins.append((jname, jalias, cond, left))
        where = None
        if self._at_kw('WHERE'):
            self._advance()
            where = self._parse_expr()
        group = None
        if self._at_kw('GROUP'):
            self._advance()
            self._expect_kw('BY')
            group = [self._parse_expr()]
            while self._at_op(','):
                self._advance()
                group.append(self._parse_expr())
        having = None
        if self._at_kw('HAVING'):
            self._advance()
            having = self._parse_expr()
        order = None
        if self._at_kw('ORDER'):
            self._advance()
            self._expect_kw('BY')
            order = [self._parse_order_item()]
            while self._at_op(','):
                self._advance()
                order.append(self._parse_order_item())
        limit = None
        offset = None
        if self._at_kw('LIMIT'):
            self._advance()
            t = self._advance()
            if t.kind != 'num':
                raise SyntaxError('LIMIT requires an integer')
            limit = int(t.value)
            if self._at_kw('OFFSET'):
                self._advance()
                t = self._advance()
                if t.kind != 'num':
                    raise SyntaxError('OFFSET requires an integer')
                offset = int(t.value)
        if self._peek().kind != 'eof':
            raise SyntaxError('unexpected token %r after clause list' % (self._peek().value,))
        return {
            'distinct': distinct, 'items': items, 'from': (tname, talias),
            'joins': joins, 'where': where, 'group': group, 'having': having,
            'order': order, 'limit': limit, 'offset': offset,
        }

    def _parse_table(self):
        t = self._peek()
        if t.kind not in ('id', 'kw'):
            raise SyntaxError('expected a table name, got %r' % (t.value,))
        self._advance()
        name = t.value
        if self._at_kw('AS'):
            self._advance()
            t2 = self._advance()
            if t2.kind not in ('id', 'kw'):
                raise SyntaxError('expected an alias after AS')
            return name, t2.value
        if self._peek().kind == 'id':
            return name, self._advance().value
        return name, None

    def _parse_item(self):
        if self._at_op('*'):
            self._advance()
            return (None, ('star',), '*')
        start = self.i
        node = self._parse_expr()
        end = self.i - 1
        if end < start:
            end = start
        text = self.sql[self.toks[start].start:self.toks[end].end].strip()
        name = None
        if self._at_kw('AS'):
            self._advance()
            t = self._advance()
            if t.kind not in ('id', 'kw'):
                raise SyntaxError('expected an alias after AS')
            name = t.value
        elif self._peek().kind == 'id':
            name = self._advance().value
        if name is None and node[0] == 'col':
            name = node[2]
        if name is None:
            name = text if text else '*'
        return (name, node, text)

    def _parse_order_item(self):
        node = self._parse_expr()
        desc = False
        if self._at_kw('ASC'):
            self._advance()
        elif self._at_kw('DESC'):
            self._advance()
            desc = True
        return (node, desc)

    # ---------- expressions ----------
    def _parse_expr(self):
        return self._parse_or()

    def _parse_or(self):
        left = self._parse_and()
        while self._at_kw('OR'):
            self._advance()
            left = ('bin', 'OR', left, self._parse_and())
        return left

    def _parse_and(self):
        left = self._parse_not()
        while self._at_kw('AND'):
            self._advance()
            left = ('bin', 'AND', left, self._parse_not())
        return left

    def _parse_not(self):
        if self._at_kw('NOT'):
            self._advance()
            return ('un', 'NOT', self._parse_not())
        return self._parse_cmp()

    def _parse_cmp(self):
        left = self._parse_additive()
        while True:
            t = self._peek()
            if t.kind == 'op' and t.value in _CMP_OPS:
                self._advance()
                left = ('bin', t.value, left, self._parse_additive())
                continue
            if t.kind == 'kw':
                w = t.value.upper()
                if w == 'IS':
                    self._advance()
                    neg = False
                    if self._at_kw('NOT'):
                        self._advance()
                        neg = True
                    self._expect_kw('NULL')
                    left = ('isnull', left, neg)
                    continue
                if w == 'IN':
                    self._advance()
                    neg = False
                    if self._at_kw('NOT'):
                        self._advance()
                        neg = True
                    self._expect_kw('IN')
                    left = ('in', left, self._parse_value_list(), neg)
                    continue
                if w == 'LIKE':
                    self._advance()
                    neg = False
                    if self._at_kw('NOT'):
                        self._advance()
                        neg = True
                    self._expect_kw('LIKE')
                    left = ('like', left, self._parse_primary(), neg)
                    continue
                if w == 'NOT' and self._peek(1).kind == 'kw' \
                        and self._peek(1).value.upper() in ('IN', 'LIKE'):
                    self._advance()
                    nx = self._advance().value.upper()
                    if nx == 'IN':
                        left = ('in', left, self._parse_value_list(), True)
                    else:
                        left = ('like', left, self._parse_primary(), True)
                    continue
            break
        return left

    def _parse_value_list(self):
        self._expect_op('(')
        items = []
        if not self._at_op(')'):
            items.append(self._parse_expr())
            while self._at_op(','):
                self._advance()
                items.append(self._parse_expr())
        self._expect_op(')')
        return items

    def _parse_additive(self):
        left = self._parse_multiplicative()
        while self._at_op('+') or self._at_op('-'):
            op = self._advance().value
            left = ('bin', op, left, self._parse_multiplicative())
        return left

    def _parse_multiplicative(self):
        left = self._parse_unary()
        while self._at_op('*') or self._at_op('/'):
            op = self._advance().value
            left = ('bin', op, left, self._parse_unary())
        return left

    def _parse_unary(self):
        if self._at_op('-'):
            self._advance()
            return ('un', '-', self._parse_unary())
        if self._at_op('+'):
            self._advance()
            return self._parse_unary()
        return self._parse_primary()

    def _parse_primary(self):
        t = self._peek()
        if t.kind == 'num':
            self._advance()
            return ('num', t.value)
        if t.kind == 'str':
            self._advance()
            return ('str', t.value)
        if t.kind == 'kw' and t.value.upper() == 'NULL':
            self._advance()
            return ('null',)
        if t.kind == 'op' and t.value == '(':
            self._advance()
            e = self._parse_expr()
            self._expect_op(')')
            return e
        if t.kind == 'op' and t.value == '*':
            self._advance()
            return ('star',)
        if t.kind == 'id':
            if self._peek(1).kind == 'op' and self._peek(1).value == '(':
                self._advance()
                self._advance()
                name = t.value.upper()
                if name not in _AGGREGATES:
                    raise SyntaxError('unknown function %s' % (t.value,))
                distinct = False
                arg = None
                if self._at_op('*'):
                    self._advance()
                else:
                    if self._at_kw('DISTINCT'):
                        self._advance()
                        distinct = True
                    arg = self._parse_expr()
                self._expect_op(')')
                return ('func', name, arg, distinct)
            self._advance()
            if self._at_op('.'):
                self._advance()
                c = self._advance()
                if c.kind not in ('id', 'kw'):
                    raise SyntaxError('expected a column name after "."')
                return ('col', t.value, c.value)
            return ('col', None, t.value)
        raise SyntaxError('unexpected token %r in expression' % (t.value,))


def _cmp3(a, b):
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


def _bool(x):
    if x is None:
        return None
    if isinstance(x, bool):
        return x
    if isinstance(x, (int, float)):
        return x != 0
    return True


def _like_regex(pattern):
    parts = []
    for ch in pattern:
        if ch == '%':
            parts.append('.*')
        elif ch == '_':
            parts.append('.')
        else:
            parts.append(re.escape(ch))
    return re.compile(''.join(parts))


def _contains_agg(node):
    if node is None:
        return False
    k = node[0]
    if k == 'func':
        return True
    if k == 'bin':
        return _contains_agg(node[2]) or _contains_agg(node[3])
    if k == 'un':
        return _contains_agg(node[2])
    if k == 'isnull':
        return _contains_agg(node[1])
    if k == 'in':
        return _contains_agg(node[1]) or any(_contains_agg(x) for x in node[2])
    if k == 'like':
        return _contains_agg(node[1]) or _contains_agg(node[2])
    return False


def _sub_aliases(node, mapping):
    if node is None:
        return None
    k = node[0]
    if k == 'col':
        if node[1] is None and node[2] in mapping:
            return mapping[node[2]]
        return node
    if k == 'bin':
        return ('bin', node[1], _sub_aliases(node[2], mapping), _sub_aliases(node[3], mapping))
    if k == 'un':
        return ('un', node[1], _sub_aliases(node[2], mapping))
    if k == 'isnull':
        return ('isnull', _sub_aliases(node[1], mapping), node[2])
    if k == 'in':
        return ('in', _sub_aliases(node[1], mapping),
                [_sub_aliases(x, mapping) for x in node[2]], node[3])
    if k == 'like':
        return ('like', _sub_aliases(node[1], mapping), _sub_aliases(node[2], mapping), node[3])
    if k == 'func':
        return ('func', node[1], _sub_aliases(node[2], mapping), node[3])
    return node


class _Eval(object):
    def __init__(self, ctx):
        self.ctx = ctx  # list of (prefix, [columns])

    def resolve(self, node, row):
        prefix = node[1]
        name = node[2]
        if prefix is not None:
            found = None
            for p, cols in self.ctx:
                if p == prefix:
                    found = (p, cols)
                    break
            if found is None:
                low = str(prefix).lower()
                for p, cols in self.ctx:
                    if str(p).lower() == low:
                        found = (p, cols)
                        break
            if found is None:
                raise KeyError(prefix)
            p, cols = found
            if name not in cols:
                raise KeyError(name)
            return row.get(p + '.' + name)
        for p, cols in self.ctx:
            if name in cols:
                return row.get(p + '.' + name)
        raise KeyError(name)

    def expr(self, node, row, agg_rows):
        k = node[0]
        if k == 'num' or k == 'str':
            return node[1]
        if k == 'null':
            return None
        if k == 'col':
            return self.resolve(node, row)
        if k == 'star':
            raise SyntaxError("'*' is only valid in the select list")
        if k == 'un':
            v = self.expr(node[2], row, agg_rows)
            if node[1] == '-':
                return None if v is None else -v
            if v is None:
                return None
            return not _bool(v)
        if k == 'bin':
            op = node[1]
            a = self.expr(node[2], row, agg_rows)
            b = self.expr(node[3], row, agg_rows)
            if op == 'AND':
                ba, bb = _bool(a), _bool(b)
                if ba is False or bb is False:
                    return False
                if ba and bb:
                    return True
                return None
            if op == 'OR':
                ba, bb = _bool(a), _bool(b)
                if ba is True or bb is True:
                    return True
                if ba is False and bb is False:
                    return False
                return None
            if op == '+':
                return None if (a is None or b is None) else a + b
            if op == '-':
                return None if (a is None or b is None) else a - b
            if op == '*':
                return None if (a is None or b is None) else a * b
            if op == '/':
                if a is None or b is None or b == 0:
                    return None
                return a / b
            if a is None or b is None:
                return None
            c = _cmp3(a, b)
            if op == '=':
                return c == 0
            if op in ('!=', '<>'):
                return c != 0
            if op == '<':
                return c < 0
            if op == '<=':
                return c <= 0
            if op == '>':
                return c > 0
            if op == '>=':
                return c >= 0
            raise SyntaxError('unknown operator %r' % (op,))
        if k == 'isnull':
            v = self.expr(node[1], row, agg_rows)
            is_null = v is None
            return (not is_null) if node[2] else is_null
        if k == 'in':
            v = self.expr(node[1], row, agg_rows)
            vals = [self.expr(x, row, agg_rows) for x in node[2]]
            if v is None:
                res = any(x is None for x in vals)
            else:
                res = False
                for x in vals:
                    if x is None:
                        continue
                    if _cmp3(v, x) == 0:
                        res = True
                        break
                if not res and any(x is None for x in vals):
                    res = None
            if node[3]:
                return None if res is None else (not res)
            return res
        if k == 'like':
            v = self.expr(node[1], row, agg_rows)
            pat = self.expr(node[2], row, agg_rows)
            if v is None or pat is None:
                res = None
            else:
                res = _like_regex(str(pat)).fullmatch(str(v)) is not None
            if node[3]:
                return None if res is None else (not res)
            return res
        if k == 'func':
            return self.aggregate(node, agg_rows)
        raise SyntaxError('bad expression node %r' % (node,))

    def aggregate(self, node, rows):
        name, arg, distinct = node[1], node[2], node[3]
        if name == 'COUNT':
            if arg is None:
                return len(rows)
            vals = [self.expr(arg, r, rows) for r in rows]
            if not distinct:
                return sum(1 for v in vals if v is not None)
            kept = []
            for v in vals:
                if v is None:
                    continue
                if not any(_cmp3(v, u) == 0 for u in kept):
                    kept.append(v)
            return len(kept)
        vals = [self.expr(arg, r, rows) for r in rows]
        vals = [v for v in vals if v is not None]
        if not vals:
            return None
        if name == 'SUM':
            total = 0
            for v in vals:
                total += v
            return total
        if name == 'AVG':
            total = 0
            for v in vals:
                total += v
            return total / len(vals)
        if name == 'MIN':
            best = vals[0]
            for v in vals[1:]:
                if _cmp3(v, best) < 0:
                    best = v
            return best
        if name == 'MAX':
            best = vals[0]
            for v in vals[1:]:
                if _cmp3(v, best) > 0:
                    best = v
            return best
        raise SyntaxError('unknown aggregate %s' % name)


def _collect_cols(rows):
    cols = []
    seen = set()
    for r in rows:
        for k in r:
            if k not in seen:
                seen.add(k)
                cols.append(k)
    return cols


def _order_cmp(a, b, desc):
    if a is None and b is None:
        return 0
    if a is None:
        return 1 if desc else -1
    if b is None:
        return -1 if desc else 1
    c = _cmp3(a, b)
    return -c if desc else c


def query(sql: str, tables: dict) -> list:
    toks = _tokenize(sql)
    ast = _Parser(sql, toks).parse()

    ctx = []

    def table_rows(name):
        if not isinstance(tables, dict):
            raise SyntaxError('tables must be a dict')
        if name not in tables:
            raise KeyError(name)
        val = tables[name]
        if val is None:
            val = []
        if not isinstance(val, (list, tuple)):
           