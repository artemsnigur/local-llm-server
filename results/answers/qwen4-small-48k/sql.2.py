"""A mini SQL SELECT engine (standard library only).

Supported grammar
-----------------
    SELECT [DISTINCT] items FROM t [alias]
        [[LEFT|RIGHT|INNER|FULL|CROSS] JOIN u [alias] ON cond] ...
        [WHERE cond]
        [GROUP BY expr, ...]
        [HAVING cond]
        [ORDER BY expr [ASC|DESC], ...]
        [LIMIT n [OFFSET m]]

``items`` are ``*``, ``alias.*`` or expressions with an optional ``AS name``.
Values are Python objects: ``NULL`` is ``None`` and three valued logic is used
for ``AND`` / ``OR`` / ``NOT`` / comparisons / ``IN`` / ``LIKE`` / arithmetic.

Errors: unknown table or column -> ``KeyError``, anything else malformed ->
``SyntaxError``.
"""

from __future__ import annotations

import functools
import re

__all__ = ["query"]


# --------------------------------------------------------------------------
# tokeniser
# --------------------------------------------------------------------------

_TWO_CHAR_OPS = ("<=", ">=", "<>", "!=")
_ONE_CHAR_OPS = "=<>+-*/(),.%"
_WS = " \t\r\n\f\v"


def _tokenize(sql):
    toks = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in _WS:
            i += 1
            continue
        if ch == "-" and sql.startswith("--", i):
            nl = sql.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if ch == "/" and sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end < 0:
                raise SyntaxError("unterminated block comment")
            i = end + 2
            continue
        if ch == "'":
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    raise SyntaxError("unterminated string literal")
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            toks.append(("str", "".join(buf), i, j + 1))
            i = j + 1
            continue
        if ch == '"' or ch == "`":
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    raise SyntaxError("unterminated quoted identifier")
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:
                        buf.append(ch)
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            toks.append(("id", "".join(buf), i, j + 1))
            i = j + 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and sql[i + 1].isdigit()):
            j = i
            while j < n and sql[j].isdigit():
                j += 1
            is_float = False
            if j < n and sql[j] == ".":
                is_float = True
                j += 1
                while j < n and sql[j].isdigit():
                    j += 1
            if j < n and sql[j] in "eE":
                k = j + 1
                if k < n and sql[k] in "+-":
                    k += 1
                if k < n and sql[k].isdigit():
                    is_float = True
                    j = k
                    while j < n and sql[j].isdigit():
                        j += 1
            text = sql[i:j]
            toks.append(("num", float(text) if is_float else int(text), i, j))
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (sql[j].isalnum() or sql[j] in "_$"):
                j += 1
            toks.append(("id", sql[i:j], i, j))
            i = j
            continue
        for op in _TWO_CHAR_OPS:
            if sql.startswith(op, i):
                toks.append(("op", op, i, i + 2))
                i += 2
                break
        else:
            if ch in _ONE_CHAR_OPS:
                toks.append(("op", ch, i, i + 1))
                i += 1
            else:
                raise SyntaxError("unexpected character %r at offset %d" % (ch, i))
    toks.append(("eof", None, n, n))
    return toks


# --------------------------------------------------------------------------
# AST nodes
# --------------------------------------------------------------------------


class _Node:
    __slots__ = ("start", "end")

    def __init__(self):
        self.start = 0
        self.end = 0


class _Lit(_Node):
    __slots__ = ("value",)


class _ColRef(_Node):
    __slots__ = ("table", "name")


class _Star(_Node):
    __slots__ = ("table",)


class _Func(_Node):
    __slots__ = ("name", "arg", "distinct")


class _Paren(_Node):
    __slots__ = ("inner",)


class _Not(_Node):
    __slots__ = ("operand",)


class _Unary(_Node):
    __slots__ = ("op", "operand")


class _Bin(_Node):
    __slots__ = ("op", "left", "right")


class _IsNull(_Node):
    __slots__ = ("operand", "negated")


class _In(_Node):
    __slots__ = ("operand", "items", "negated")


class _Like(_Node):
    __slots__ = ("operand", "pattern", "negated")


class _Item:
    __slots__ = ("expr", "alias")


class _Ref:
    __slots__ = ("table", "alias", "kind", "on")


class _Select:
    __slots__ = ("items", "refs", "where", "group_by", "having", "order_by",
                 "limit", "offset", "distinct")


_AGGREGATES = ("COUNT", "SUM", "AVG", "MIN", "MAX")

_KEYWORDS = frozenset((
    "SELECT", "DISTINCT", "ALL", "FROM", "WHERE", "GROUP", "BY", "HAVING",
    "ORDER", "ASC", "DESC", "LIMIT", "OFFSET", "JOIN", "LEFT", "RIGHT",
    "INNER", "OUTER", "CROSS", "FULL", "ON", "AND", "OR", "NOT", "IS",
    "NULL", "IN", "LIKE", "AS", "TRUE", "FALSE",
))

_CMP_OPS = ("=", "!=", "<>", "<", "<=", ">", ">=")


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------


class _Parser:
    def __init__(self, sql):
        self.sql = sql
        self.toks = _tokenize(sql)
        self.i = 0

    # token helpers -----------------------------------------------------
    def _peek(self, k=0):
        idx = self.i + k
        last = len(self.toks) - 1
        if idx > last:
            idx = last
        return self.toks[idx]

    def _is_op(self, op, k=0):
        t = self._peek(k)
        return t[0] == "op" and t[1] == op

    def _is_kw(self, word, k=0):
        t = self._peek(k)
        return t[0] == "id" and t[1].upper() == word

    def _advance(self):
        t = self.toks[self.i]
        if t[0] != "eof":
            self.i += 1
        return t

    def _error(self, msg):
        t = self._peek()
        if t[0] == "eof":
            raise SyntaxError("%s (unexpected end of statement)" % msg)
        raise SyntaxError("%s, found %r at offset %d" % (msg, t[1], t[2]))

    def _expect_op(self, op):
        if not self._is_op(op):
            self._error("expected %r" % op)
        return self._advance()

    def _expect_kw(self, word):
        if not self._is_kw(word):
            self._error("expected %s" % word)
        return self._advance()

    # statement ---------------------------------------------------------
    def parse(self):
        self._expect_kw("SELECT")
        sel = _Select()
        distinct = False
        if self._is_kw("DISTINCT"):
            self._advance()
            distinct = True
        elif self._is_kw("ALL"):
            self._advance()
        sel.distinct = distinct
        sel.items = self._parse_items()
        self._expect_kw("FROM")
        sel.refs = self._parse_from()
        sel.where = None
        if self._is_kw("WHERE"):
            self._advance()
            sel.where = self._parse_expr()
        sel.group_by = []
        if self._is_kw("GROUP"):
            self._advance()
            self._expect_kw("BY")
            sel.group_by.append(self._parse_expr())
            while self._is_op(","):
                self._advance()
                sel.group_by.append(self._parse_expr())
        sel.having = None
        if self._is_kw("HAVING"):
            self._advance()
            sel.having = self._parse_expr()
        sel.order_by = []
        if self._is_kw("ORDER"):
            self._advance()
            self._expect_kw("BY")
            while True:
                expr = self._parse_expr()
                desc = False
                if self._is_kw("DESC"):
                    self._advance()
                    desc = True
                elif self._is_kw("ASC"):
                    self._advance()
                sel.order_by.append((expr, desc))
                if self._is_op(","):
                    self._advance()
                    continue
                break
        sel.limit = None
        sel.offset = None
        if self._is_kw("LIMIT"):
            self._advance()
            sel.limit = self._parse_int()
            if self._is_kw("OFFSET"):
                self._advance()
                sel.offset = self._parse_int()
        elif self._is_kw("OFFSET"):
            self._advance()
            sel.offset = self._parse_int()
            if self._is_kw("LIMIT"):
                self._advance()
                sel.limit = self._parse_int()
        if self._peek()[0] != "eof":
            self._error("unexpected token")
        return sel

    def _parse_int(self):
        t = self._advance()
        if t[0] != "num" or not isinstance(t[1], int):
            self._error("expected an integer")
        return t[1]

    # select list -------------------------------------------------------
    def _parse_items(self):
        items = []
        while True:
            expr = self._parse_expr()
            alias = None
            if self._is_kw("AS"):
                self._advance()
                t = self._advance()
                if t[0] != "id":
                    self._error("expected an alias after AS")
                alias = t[1]
            else:
                t = self._peek()
                if (t[0] == "id" and t[1].upper() not in _KEYWORDS
                        and t[1].upper() not in _AGGREGATES):
                    self._advance()
                    alias = t[1]
            item = _Item()
            item.expr = expr
            item.alias = alias if alias else self._default_alias(expr)
            items.append(item)
            if self._is_op(","):
                self._advance()
                continue
            break
        return items

    def _default_alias(self, expr):
        if isinstance(expr, _ColRef):
            return expr.name
        return self.sql[expr.start:expr.end].strip()

    # FROM --------------------------------------------------------------
    def _parse_from(self):
        refs = [self._parse_table_ref(None)]
        while True:
            t = self._peek()
            if t[0] == "op" and t[1] == ",":
                self._advance()
                refs.append(self._parse_table_ref("CROSS"))
                continue
            if t[0] == "id" and t[1].upper() in ("JOIN", "LEFT", "RIGHT",
                                                "INNER", "OUTER", "CROSS",
                                                "FULL"):
                refs.append(self._parse_join())
                continue
            break
        return refs

    def _parse_table_ref(self, kind):
        t = self._advance()
        if t[0] != "id":
            self._error("expected a table name")
        ref = _Ref()
        ref.table = t[1]
        ref.kind = kind
        ref.on = None
        end = t[3]
        alias = None
        if self._is_kw("AS"):
            self._advance()
            a = self._advance()
            if a[0] != "id":
                self._error("expected a table alias")
            alias = a[1]
            end = a[3]
        else:
            n = self._peek()
            if n[0] == "id" and n[1].upper() not in _KEYWORDS:
                self._advance()
                alias = n[1]
                end = n[3]
        ref.alias = alias if alias else ref.table
        ref.start = t[2]
        ref.end = end
        return ref

    def _parse_join(self):
        kind = "INNER"
        while True:
            t = self._peek()
            up = t[1].upper() if t[0] == "id" else ""
            if up in ("LEFT", "RIGHT", "FULL", "INNER", "CROSS", "OUTER"):
                self._advance()
                if up != "OUTER":
                    kind = up
                continue
            break
        self._expect_kw("JOIN")
        ref = self._parse_table_ref(kind)
        if self._is_kw("ON"):
            self._advance()
            ref.on = self._parse_expr()
        return ref

    # expressions -------------------------------------------------------
    def _parse_expr(self):
        return self._parse_or()

    def _parse_or(self):
        left = self._parse_and()
        while self._is_kw("OR"):
            start = left.start
            self._advance()
            right = self._parse_and()
            node = _Bin()
            node.op = "OR"
            node.left = left
            node.right = right
            node.start = start
            node.end = right.end
            left = node
        return left

    def _parse_and(self):
        left = self._parse_not()
        while self._is_kw("AND"):
            start = left.start
            self._advance()
            right = self._parse_not()
            node = _Bin()
            node.op = "AND"
            node.left = left
            node.right = right
            node.start = start
            node.end = right.end
            left = node
        return left

    def _parse_not(self):
        if self._is_kw("NOT"):
            start = self._peek()[2]
            self._advance()
            operand = self._parse_not()
            node = _Not()
            node.operand = operand
            node.start = start
            node.end = operand.end
            return node
        return self._parse_predicate()

    def _parse_predicate(self):
        left = self._parse_additive()
        while True:
            if self._is_kw("IS"):
                self._advance()
                negated = False
                if self._is_kw("NOT"):
                    self._advance()
                    negated = True
                if not self._is_kw("NULL"):
                    self._error("expected NULL after IS")
                end = self._advance()[3]
                node = _IsNull()
                node.operand = left
                node.negated = negated
                node.start = left.start
                node.end = end
                left = node
                continue
            negated = False
            t1 = self._peek(1)
            if (self._is_kw("NOT") and t1[0] == "id"
                    and t1[1].upper() in ("IN", "LIKE")):
                self._advance()
                negated = True
            if self._is_kw("IN"):
                self._advance()
                self._expect_op("(")
                items = []
                if not self._is_op(")"):
                    items.append(self._parse_expr())
                    while self._is_op(","):
                        self._advance()
                        items.append(self._parse_expr())
                end = self._expect_op(")")[3]
                node = _In()
                node.operand = left
                node.items = items
                node.negated = negated
                node.start = left.start
                node.end = end
                left = node
                continue
            if self._is_kw("LIKE"):
                self._advance()
                pat = self._parse_primary()
                if not (isinstance(pat, _Lit) and isinstance(pat.value, str)):
                    raise SyntaxError("LIKE expects a string pattern")
                node = _Like()
                node.operand = left
                node.pattern = pat
                node.negated = negated
                node.start = left.start
                node.end = pat.end
                left = node
                continue
            if negated:
                self._error("expected IN or LIKE after NOT")
            t = self._peek()
            if t[0] == "op" and t[1] in _CMP_OPS:
                start = left.start
                self._advance()
                right = self._parse_additive()
                node = _Bin()
                node.op = t[1]
                node.left = left
                node.right = right
                node.start = start
                node.end = right.end
                left = node
                continue
            break
        return left

    def _parse_additive(self):
        left = self._parse_multiplicative()
        while True:
            t = self._peek()
            if t[0] == "op" and t[1] in ("+", "-"):
                start = left.start
                self._advance()
                right = self._parse_multiplicative()
                node = _Bin()
                node.op = t[1]
                node.left = left
                node.right = right
                node.start = start
                node.end = right.end
                left = node
            else:
                break
        return left

    def _parse_multiplicative(self):
        left = self._parse_unary()
        while True:
            t = self._peek()
            if t[0] == "op" and t[1] in ("*", "/", "%"):
                start = left.start
                self._advance()
                right = self._parse_unary()
                node = _Bin()
                node.op = t[1]
                node.left = left
                node.right = right
                node.start = start
                node.end = right.end
                left = node
            else:
                break
        return left

    def _parse_unary(self):
        t = self._peek()
        if t[0] == "op" and t[1] in ("-", "+"):
            self._advance()
            operand = self._parse_primary()
            if (t[1] == "-" and isinstance(operand, _Lit)
                    and isinstance(operand.value, (int, float))
                    and not isinstance(operand.value, bool)):
                node = _Lit()
                node.value = -operand.value
                node.start = t[2]
                node.end = operand.end
                return node
            node = _Unary()
            node.op = t[1]
            node.operand = operand
            node.start = t[2]
            node.end = operand.end
            return node
        return self._parse_primary()

    def _parse_primary(self):
        t = self._peek()
        if t[0] == "op" and t[1] == "(":
            self._advance()
            inner = self._parse_expr()
            end = self._expect_op(")")[3]
            node = _Paren()
            node.inner = inner
            node.start = t[2]
            node.end = end
            return node
        if t[0] in ("num", "str"):
            self._advance()
            node = _Lit()
            node.value = t[1]
            node.start = t[2]
            node.end = t[3]
            return node
        if t[0] == "op" and t[1] == "*":
            self._advance()
            node = _Star()
            node.table = None
            node.start = t[2]
            node.end = t[3]
            return node
        if t[0] == "id":
            up = t[1].upper()
            if up == "NULL":
                self._advance()
                node = _Lit()
                node.value = None
                node.start = t[2]
                node.end = t[3]
                return node
            if up == "TRUE" or up == "FALSE":
                self._advance()
                node = _Lit()
                node.value = (up == "TRUE")
                node.start = t[2]
                node.end = t[3]
                return node
            if (up in _AGGREGATES and self._peek(1)[0] == "op"
                    and self._peek(1)[1] == "("):
                self._advance()
                self._advance()
                distinct = False
                if self._is_kw("DISTINCT"):
                    self._advance()
                    distinct = True
                arg = None
                if not self._is_op(")"):
                    arg = self._parse_expr()
                    self._expect_op(")")
                end = self.toks[self.i - 1][3]
                if arg is None and up != "COUNT":
                    self._error("%s requires an argument" % up)
                node = _Func()
                node.name = up
                node.arg = arg
                node.distinct = distinct
                node.start = t[2]
                node.end = end
                return node
            self._advance()
            if self._is_op("."):
                self._advance()
                if self._is_op("*"):
                    n2 = self._advance()
                    node = _Star()
                    node.table = t[1]
                    node.start = t[2]
                    node.end = n2[3]
                    return node
                n2 = self._peek()
                if n2[0] != "id":
                    self._error("expected a column name after '.'")
                self._advance()
                node = _ColRef()
                node.table = t[1]
                node.name = n2[1]
                node.start = t[2]
                node.end = n2[3]
                return node
            node = _ColRef()
            node.table = None
            node.name = t[1]
            node.start = t[2]
            node.end = t[3]
            return node
        self._error("unexpected token in expression")


# --------------------------------------------------------------------------
# runtime helpers
# --------------------------------------------------------------------------

_MISSING = object()
_AMBIGUOUS = object()
_ACTIVE = object()


class _Source:
    __slots__ = ("alias", "table", "columns")

    def __init__(self, alias, table, columns):
        self.alias = alias
        self.table = table
        self.columns = columns


class _Scope:
    __slots__ = ("sources", "vals", "agg", "alias_map")

    def __init__(self, sources, vals, agg=None, alias_map=None):
        self.sources = sources
        self.vals = vals
        self.agg = agg
        self.alias_map = alias_map


class _AggCtx:
    __slots__ = ("sources", "rows", "alias_map", "cache")

    def __init__(self, sources, rows, alias_map=None):
        self.sources = sources
        self.rows = rows
        self.alias_map = alias_map
        self.cache = {}

    def values(self, arg, distinct):
        key = (id(arg), distinct)
        hit = self.cache.get(key)
        if hit is _ACTIVE:
            raise SyntaxError("circular aggregate expression")
        if hit is not None:
            return hit
        self.cache[key] = _ACTIVE
        out = []
        seen = set() if distinct else None
        for vals in self.rows:
            sc = _Scope(self.sources, vals, self, self.alias_map)
            v = _eval(arg, sc)
            if v is None:
                continue
            if distinct:
                k = _hashable(v)
                if k in seen:
                    continue
                seen.add(k)
            out.append(v)
        self.cache[key] = out
        return out


def _hashable(value):
    if value is None:
        return ("null",)
    if value is True or value is False:
        return ("bool", value)
    if isinstance(value, (int, float)):
        return ("num", value)
    if isinstance(value, str):
        return ("str", value)
    if isinstance(value, (bytes, bytearray)):
        return ("bytes", bytes(value))
    if isinstance(value, (list, tuple)):
        return ("seq", tuple(_hashable(v) for v in value))
    if isinstance(value, dict):
        return ("map", tuple(sorted((str(k), _hashable(v))
                                    for k, v in value.items())))
    try:
        hash(value)
    except TypeError:
        return ("repr", type(value).__name__, repr(value))
    return ("obj", value)


def _rank(value):
    if value is None:
        return 0
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return 1
    if isinstance(value, str):
        return 2
    if isinstance(value, (bytes, bytearray)):
        return 3
    if isinstance(value, (list, tuple)):
        return 4
    if isinstance(value, dict):
        return 5
    return 6


def _cmp_any(a, b):
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if ra == 0:
        return 0
    try:
        if a == b:
            return 0
    except Exception:
        pass
    try:
        if a < b:
            return -1
        if b < a:
            return 1
    except Exception:
        pass
    sa, sb = repr(a), repr(b)
    if sa == sb:
        return 0
    return -1 if sa < sb else 1


def _comparator(desc):
    def cmp(a, b):
        if a is None and b is None:
            return 0
        if a is None:
            return 1 if desc else -1
        if b is None:
            return -1 if desc else 1
        c = _cmp_any(a, b)
        return -c if desc else c
    return cmp


def _truth(value):
    if value is None:
        return False
    if value is True or value is False:
        return value
    try:
        return bool(value)
    except Exception:
        return True


def _eq(a, b):
    if a is None or b is None:
        return None
    try:
        return bool(a == b)
    except Exception:
        return False


def _compare(op, a, b):
    try:
        if op == "=":
            return bool(a == b)
        if op in ("!=", "<>"):
            return bool(a != b)
        if op == "<":
            return bool(a < b)
        if op == "<=":
            return bool(a <= b)
        if op == ">":
            return bool(a > b)
        if op == ">=":
            return bool(a >= b)
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return None if b == 0 else a / b
        if op == "%":
            return None if b == 0 else a % b
    except TypeError:
        return None
    raise SyntaxError("unknown operator %r" % (op,))


_LIKE_CACHE = {}


def _like_re(pattern):
    rx = _LIKE_CACHE.get(pattern)
    if rx is None:
        parts = []
        for ch in pattern:
            if ch == "%":
                parts.append(".*")
            elif ch == "_":
                parts.append(".")
            else:
                parts.append(re.escape(ch))
        rx = re.compile("".join(parts), re.DOTALL)
        _LIKE_CACHE[pattern] = rx
    return rx


def _like(value, pattern):
    if value is None or pattern is None:
        return None
    if isinstance(value, str):
        s = value
    elif isinstance(value, (bool, int, float, bytes)):
        s = str(value)
    else:
        return None
    return _like_re(pattern).fullmatch(s) is not None


def _children(node):
    out = []
    for slot in type(node).__slots__:
        if slot in ("start", "end"):
            continue
        v = getattr(node, slot)
        if isinstance(v, _Node):
            out.append(v)
        elif isinstance(v, (list, tuple)):
            out.extend(x for x in v if isinstance(x, _Node))
    return out


def _contains_agg(node):
    if isinstance(node, _Func):
        return True
    for child in _children(node):
        if _contains_agg(child):
            return True
    return False


# --------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------


def _resolve_column(sc, table, name):
    if table is not None:
        for i, src in enumerate(sc.sources):
            if src.alias == table or src.table == table:
                if name in src.columns:
                    return sc.vals[i].get(name)
                raise KeyError("unknown column %r in table %r" % (name, table))
        raise KeyError("unknown table or alias %r" % (table,))
    hits = [i for i, src in enumerate(sc.sources) if name in src.columns]
    if len(hits) == 1:
        return sc.vals[hits[0]].get(name)
    if not hits:
        return _MISSING
    return _AMBIGUOUS


def _eval(node, sc, seen=None):
    cls = node.__class__
    if cls is _Lit:
        return node.value
    if cls is _ColRef:
        res = _resolve_column(sc, node.table, node.name)
        if res is _MISSING or res is _AMBIGUOUS:
            amap = sc.alias_map
            if (amap and node.name in amap
                    and (seen is None or node.name not in seen)):
                return _eval(amap[node.name], sc,
                             (seen if seen is not None else frozenset())
                             | {node.name})
            if res is _MISSING:
                if node.table is not None:
                    raise KeyError("unknown column %r in table %r"
                                   % (node.name, node.table))
                raise KeyError("unknown column %r" % (node.name,))
            raise KeyError("ambiguous column %r" % (node.name,))
        return res
    if cls is _Star:
        raise SyntaxError("'*' is not allowed here")
    if cls is _Paren:
        return _eval(node.inner, sc, seen)
    if cls is _Func:
        return _eval_func(node, sc)
    if cls is _Not:
        v = _eval(node.operand, sc, seen)
        return None if v is None else (not v)
    if cls is _Unary:
        v = _eval(node.operand, sc, seen)
        if v is None:
            return None
        return -v if node.op == "-" else +v
    if cls is _Bin:
        op = node.op
        if op == "AND":
            a = _eval(node.left, sc, seen)
            if a is False:
                return False
            b = _eval(node.right, sc, seen)
            if b is False:
                return False
            if a is None or b is None:
                return None
            return True
        if op == "OR":
            a = _eval(node.left, sc, seen)
            if a is True:
                return True
            b = _eval(node.right, sc, seen)
            if b is True:
                return True
            if a is None or b is None:
                return None
            return False
        a = _eval(node.left, sc, seen)
        b = _eval(node.right, sc, seen)
        if a is None or b is None:
            return None
        return _compare(op, a, b)
    if cls is _IsNull:
        v = _eval(node.operand, sc, seen)
        res = v is None
        return (not res) if node.negated else res
    if cls is _In:
        v = _eval(node.operand, sc, seen)
        res = False
        unknown = False
        for item in node.items:
            c = _eq(v, _eval(item, sc, seen))
            if c is True:
                res = True
                unknown = False
                break
            if c is None:
                unknown = True
        out = True if res else (None if unknown else False)
        if node.negated:
            out = None if out is None else (not out)
        return out
    if cls is _Like:
        v = _eval(node.operand, sc, seen)
        p = _eval(node.pattern, sc, seen)
        out = _like(v, p)
        if node.negated:
            out = None if out is None else (not out)
        return out
    raise SyntaxError("cannot evaluate node %s" % (cls.__name__,))


def _eval_func(node, sc):
    agg = sc.agg
    if agg is None:
        agg = _AggCtx(sc.sources, [sc.vals], sc.alias_map)
    name = node.name
    if name == "COUNT":
        if node.arg is None:
            return len(agg.rows)
        return len(agg.values(node.arg, node.distinct))
    vals = agg.values(node.arg, node.distinct)
    if not vals:
        return None
    if name == "SUM":
        return sum(vals)
    if name == "AVG":
        return sum(vals) / len(vals)
    ordered = sorted(vals, key=functools.cmp_to_key(_cmp_any))
    return ordered[0] if name == "MIN" else ordered[-1]


# --------------------------------------------------------------------------
# query construction
# --------------------------------------------------------------------------


def _build_sources(refs, tables):
    if not hasattr(tables, "__contains__"):
        raise TypeError("tables must be a mapping of table name -> rows")
    sources = []
    used = set()
    for ref in refs:
        name = ref.table
        if name not in tables:
            raise KeyError(name)
        rows = tables[name]
        if not isinstance(rows, (list, tuple)):
            raise TypeError("table %r must be a list of dicts, got %s"
                            % (name, type(rows).__name__))
        cols = []
        seen = set()
        for r in rows:
            if not isinstance(r, dict):
                raise TypeError("rows of table %r must be dicts, got %s"
                                % (name, type(r).__name__))
            for k in r:
                if k not in seen:
                    seen.add(k)
                    cols.append(k)
        alias = ref.alias
        if alias in used:
            raise SyntaxError("duplicate table alias %r" % (alias,))
        used.add(alias)
        sources.append(_Source(alias, name, cols))
    return sources


def _proj(row, src):
    return {c: row.get(c) for c in src.columns}


def _build_rows(sources, refs, tables):
    rows = [_proj(r, sources[0]) for r in tables[refs[0].table]]
    for k in range(1, len(sources)):
        src = sources[k]
        right_rows = [_proj(r, src) for r in tables[refs[k].table]]
        kind = refs[k].kind if refs[k].kind is not None else "CROSS"
        cond = refs[k].on
        null_right = {c: None for c in src.columns}
        new = []
        matched = set()
        for row in rows:
            hit = False
            for idx, rvals in enumerate(right_rows):
                if cond is not None:
                    sc = _Scope(sources, row + [rvals])
                    if not _truth(_eval(cond, sc)):
                        continue
                hit = True
                matched.add(idx)
                new.append(row + [rvals])
            if not hit and kind in ("LEFT", "FULL"):
                new.append(row + [dict(null_right)])
        if kind in ("RIGHT", "FULL"):
            null_left = [{c: None for c in s.columns} for s in sources[:k]]
            for idx, rvals in enumerate(right_rows):
                if idx not in matched:
                    new.append(null_left + [rvals])
        rows = new
    return rows


def _make_colref(table, name, start, end):
    node = _ColRef()
    node.table = table
    node.name = name
    node.start = start
    node.end = end
    return node


def _order_value(expr, values, sc):
    if isinstance(expr, _Lit):
        v = expr.value
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= len(values):
            return values[v - 1]
    if (isinstance(expr, _ColRef) and expr.table is None
            and sc.alias_map and expr.name in sc.alias_map):
        return _eval(sc.alias_map[expr.name], sc, frozenset((expr.name,)))
    return _eval(expr, sc)


def query(sql, tables):
    """Run a mini SQL SELECT and return the result as a list of dicts."""
    sel = _Parser(sql).parse()
    sources = _build_sources(sel.refs, tables)
    rows = _build_rows(sources, sel.refs, tables)

    alias_map = {}
    for item in sel.items:
        expr = item.expr
        if isinstance(expr, _Star):
            for i, src in enumerate(sources):
                if (expr.table is not None
                        and src.alias != expr.table
                        and src.table != expr.table):
                    continue
                for col in src.columns:
                    alias_map.setdefault(
                        col, _make_colref(src.alias, col, expr.start, expr.end))
        else:
            alias_map.setdefault(item.alias, expr)

    if sel.where is not None:
        agg_all = _AggCtx(sources, rows, alias_map)
        kept = []
        for vals in rows:
            sc = _Scope(sources, vals, agg_all, alias_map)
            if _truth(_eval(sel.where, sc)):
                kept.append(vals)
        rows = kept

    # grouping ----------------------------------------------------------
    groups = []
    if sel.group_by:
        index = {}
        for vals in rows:
            sc = _Scope(sources, vals, None, alias_map)
            key = tuple(_hashable(_eval(g, sc)) for g in sel.group_by)
            pos = index.get(key)
            if pos is None:
                index[key] = len(groups)
                groups.append([key, [vals]])
            else:
                groups[pos][1].append(vals)
    elif sel.having is not None or _contains_agg_all(sel):
        groups.append(((), rows))
    else:
        for vals in rows:
            groups.append(((), [vals]))

    # projection --------------------------------------------------------
    records = []
    for _key, grows in groups:
        if grows:
            rep = grows[0]
        else:
            rep = [{c: None for c in src.columns} for src in sources]
        agg = _AggCtx(sources, grows, alias_map)
        sc = _Scope(sources, rep, agg, alias_map)
        out = {}
        for item in sel.items:
            expr = item.expr
            if isinstance(expr, _Star):
                found = False
                for i, src in enumerate(sources):
                    if (expr.table is not None
                            and src.alias != expr.table
                            and src.table != expr.table):
                        continue
                    found = True
                    for col in src.columns:
                        out[col] = rep[i].get(col)
                if not found and expr.table is not None:
                    raise KeyError("unknown table or alias %r" % (expr.table,))
            else:
                out[item.alias] = _eval(expr, sc)
        records.append((out, rep, agg))

    # DISTINCT ----------------------------------------------------------
    if sel.distinct:
        seen = set()
        uniq = []
        for rec in records:
            key = tuple(_hashable(v) for v in rec[0].values())
            if key in seen:
                continue
            seen.add(key)
            uniq.append(rec)
        records = uniq

    # ORDER BY ----------------------------------------------------------
    if sel.order_by:
        decorated = []
        for out, rep, agg in records:
            sc = _Scope(sources, rep, agg, alias_map)
            values = list(out.values())
            keys = [_order_value(expr, values, sc)
                    for expr, _desc in sel.order_by]
            decorated.append((keys, out, rep, agg))
        for pos in range(len(sel.order_by) - 1, -1, -1):
            desc = sel.order_by[pos][1]
            cmp = _comparator(desc)
            decorated.sort(
                key=functools.cmp_to_key(
                    lambda a, b, p=pos: cmp(a[0][p], b[0][p])))
        records = [rec[1:] for rec in decorated]

    # LIMIT / OFFSET ----------------------------------------------------
    offset = sel.offset if sel.offset else 0
    if offset < 0:
        offset = 0
    if sel.limit is None or sel.limit < 0:
        chosen = records[offset:]
    else:
        chosen = records[offset:offset + sel.limit]
    return [dict(rec[0]) for rec in chosen]


def _contains_agg_all(sel):
    for item in sel.items:
        if _contains_agg(item.expr):
            return True
    if sel.having is not None and _contains_agg(sel.having):
        return True
    for expr, _desc in sel.order_by:
        if _contains_agg(expr):
            return True
    return False
