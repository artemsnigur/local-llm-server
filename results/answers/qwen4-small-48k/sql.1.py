"""A tiny, dependency-free SQL SELECT engine.

Supported grammar::

    SELECT [DISTINCT] <item> [, <item>]...
    FROM <table> [[AS] alias]
         [LEFT] JOIN <table> [[AS] alias] ON <cond> ...
         [, <table> [[AS] alias]]...
    [WHERE <cond>]
    [GROUP BY <expr> [, <expr>]...]
    [HAVING <cond>]
    [ORDER BY <expr> [ASC|DESC] [, ...]]
    [LIMIT n [OFFSET m]]

Expressions support columns (``col``, ``alias.col``, ``alias.*``), integer and
float literals, single quoted strings (``''`` escapes a quote), ``NULL``, the
operators ``+ - * /``, parentheses, comparisons ``= != <> < <= > >=``, the
boolean operators ``AND OR NOT``, ``IS [NOT] NULL``, ``[NOT] IN (list)``,
``[NOT] LIKE 'pattern'`` (``%`` and ``_`` wildcards, case sensitive) and the
aggregate functions ``COUNT(*)``, ``COUNT(x)``, ``COUNT(DISTINCT x)``,
``SUM(x)``, ``AVG(x)``, ``MIN(x)`` and ``MAX(x)``.

``None`` is SQL NULL and follows three valued logic.  Aggregates skip NULLs;
``SUM``/``AVG``/``MIN``/``MAX`` of nothing is NULL.  ``WHERE``, ``HAVING`` and
join ``ON`` conditions keep rows whose condition is *true* (unknown is not
true).  Unknown tables and columns raise :class:`KeyError`, malformed
statements raise :class:`SyntaxError`.
"""

from __future__ import annotations

import functools
import re

__all__ = ["query"]


# --------------------------------------------------------------------------
# tokens
# --------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<num>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)
    | (?P<str>'(?:[^']|'')*')
    | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<op><>|!=|<=|>=|=<|=>|=|<|>|\+|-|\*|/|\(|\)|,|\.|\[|\])
    """,
    re.X,
)

_COMPARISONS = frozenset(("=", "!=", "<>", "<=", ">=", "=<", "=>", "<", ">"))

_AGGREGATES = frozenset(("COUNT", "SUM", "AVG", "MIN", "MAX"))

_RESERVED = frozenset(
    (
        "SELECT", "FROM", "WHERE", "GROUP", "BY", "HAVING", "ORDER", "LIMIT",
        "OFFSET", "JOIN", "LEFT", "RIGHT", "FULL", "INNER", "OUTER", "CROSS",
        "NATURAL", "ON", "AS", "DISTINCT", "ALL", "AND", "OR", "NOT", "IS",
        "IN", "LIKE", "ASC", "DESC", "UNION",
    )
)

_JOIN_MODIFIERS = frozenset(
    ("LEFT", "RIGHT", "FULL", "INNER", "OUTER", "CROSS", "NATURAL")
)


class _Tok:
    __slots__ = ("kind", "text", "value", "start", "end")

    def __init__(self, kind, text, value, start, end):
        self.kind = kind
        self.text = text
        self.value = value
        self.start = start
        self.end = end

    def __repr__(self):  # pragma: no cover - debugging helper
        return "<%s %r>" % (self.kind, self.text)


def _tokenize(sql):
    toks = []
    pos = 0
    n = len(sql)
    while pos < n:
        m = _TOKEN_RE.match(sql, pos)
        if m is None:
            raise SyntaxError(
                "unexpected character %r at offset %d" % (sql[pos], pos)
            )
        kind = m.lastgroup
        text = m.group()
        pos = m.end()
        if kind == "ws":
            continue
        value = text
        if kind == "num":
            value = (
                float(text)
                if ("." in text or "e" in text or "E" in text)
                else int(text)
            )
        elif kind == "str":
            value = text[1:-1].replace("''", "'")
        toks.append(_Tok(kind, text, value, m.start(), m.end()))
    return toks


# --------------------------------------------------------------------------
# expression / statement model
# --------------------------------------------------------------------------

class _Source:
    """One element of the FROM clause."""

    __slots__ = ("table", "alias", "cond", "left")

    def __init__(self, table, alias, cond=None, left=False):
        self.table = table
        self.alias = alias
        self.cond = cond
        self.left = left


class _Item:
    __slots__ = ("expr", "alias", "text")

    def __init__(self, expr, alias, text):
        self.expr = expr
        self.alias = alias
        self.text = text

    def key(self):
        if self.alias:
            return self.alias
        expr = self.expr
        if expr[0] == "col" and expr[2] != "*":
            return expr[2]
        return self.text


class _Stmt:
    __slots__ = (
        "distinct", "items", "sources", "where",
        "group_by", "having", "order_by", "limit", "offset",
    )

    def __init__(self):
        self.distinct = False
        self.items = []
        self.sources = []
        self.where = None
        self.group_by = None
        self.having = None
        self.order_by = None
        self.limit = None
        self.offset = None


# --------------------------------------------------------------------------
# parser
# --------------------------------------------------------------------------

class _Parser:
    def __init__(self, sql, toks):
        self.sql = sql
        self.toks = toks
        self.i = 0
        self._aggseq = 0

    # -- token helpers ----------------------------------------------------
    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else None

    def at_name(self, *words):
        t = self.peek()
        return t is not None and t.kind == "name" and t.text.upper() in words

    def at_op(self, *ops):
        t = self.peek()
        return t is not None and t.kind == "op" and t.text in ops

    def eat_name(self, word):
        if self.at_name(word):
            self.i += 1
            return True
        return False

    def expect_name(self, word):
        if not self.at_name(word):
            t = self.peek()
            raise SyntaxError(
                "expected %s, found %r" % (word, t.text if t else "end of statement")
            )
        self.i += 1

    def expect_op(self, op):
        if not self.at_op(op):
            t = self.peek()
            raise SyntaxError(
                "expected %r, found %r" % (op, t.text if t else "end of statement")
            )
        self.i += 1

    def error(self, message):
        t = self.peek()
        where = "end of statement" if t is None else "column %d" % (t.start + 1)
        raise SyntaxError("%s (%s)" % (message, where))

    # -- entry point ------------------------------------------------------
    def parse(self):
        stmt = _Stmt()
        self.expect_name("SELECT")
        stmt.distinct = self.eat_name("DISTINCT")
        if stmt.distinct:
            self.eat_name("ALL")
        stmt.items = self._parse_items()
        self.expect_name("FROM")
        stmt.sources.append(self._parse_table_ref())
        self._parse_join_chain(stmt)
        if self.eat_name("WHERE"):
            stmt.where = self._parse_expr()
        if self.at_name("GROUP"):
            self.i += 1
            self.expect_name("BY")
            stmt.group_by = self._parse_expr_list()
        if self.eat_name("HAVING"):
            stmt.having = self._parse_expr()
        if self.at_name("ORDER"):
            self.i += 1
            self.expect_name("BY")
            stmt.order_by = self._parse_order_list()
        if self.eat_name("LIMIT"):
            stmt.limit = self._parse_count()
            if self.eat_name("OFFSET"):
                stmt.offset = self._parse_count()
        elif self.eat_name("OFFSET"):
            stmt.offset = self._parse_count()
            if self.eat_name("OFFSET"):
                stmt.limit = self._parse_count()
        if self.peek() is not None:
            self.error("unexpected %r" % self.peek().text)
        return stmt

    # -- FROM clause ------------------------------------------------------
    def _parse_join_chain(self, stmt):
        while True:
            if self.at_op(","):
                self.i += 1
                stmt.sources.append(self._parse_table_ref())
                continue
            mark = self.i
            left = False
            saw_modifier = False
            while self.at_name(*_JOIN_MODIFIERS):
                if self.at_name("LEFT", "RIGHT", "FULL", "CROSS"):
                    left = True
                saw_modifier = True
                self.i += 1
            if self.at_name("JOIN"):
                self.i += 1
                table, alias = self._parse_table_ref()
                cond = None
                if self.eat_name("ON"):
                    cond = self._parse_expr()
                elif saw_modifier:
                    self.error("JOIN without ON")
                stmt.sources.append(_Source(table, alias, cond, left))
                continue
            self.i = mark
            break

    def _parse_table_ref(self):
        t = self.peek()
        if t is None or t.kind != "name":
            self.error("expected a table name")
        self.i += 1
        table = t.text
        alias = table
        if self.eat_name("AS"):
            t2 = self.peek()
            if t2 is None or t2.kind != "name":
                self.error("expected an alias after AS")
            self.i += 1
            alias = t2.text
        else:
            t2 = self.peek()
            if (
                t2 is not None
                and t2.kind == "name"
                and t2.text.upper() not in _RESERVED
            ):
                self.i += 1
                alias = t2.text
        return table, alias

    # -- select list ------------------------------------------------------
    def _parse_items(self):
        items = [self._parse_item()]
        while self.at_op(","):
            self.i += 1
            items.append(self._parse_item())
        return items

    def _parse_item(self):
        first = self.peek()
        if first is None:
            self.error("expected a select item")
        start = first.start
        expr = self._parse_expr()
        last = self.toks[self.i - 1]
        text = self.sql[start:last.end].strip()
        alias = None
        if self.eat_name("AS"):
            t2 = self.peek()
            if t2 is None or t2.kind != "name":
                self.error("expected an alias after AS")
            self.i += 1
            alias = t2.text
        else:
            t2 = self.peek()
            if (
                t2 is not None
                and t2.kind == "name"
                and t2.text.upper() not in _RESERVED
            ):
                self.i += 1
                alias = t2.text
        return _Item(expr, alias, text)

    def _parse_expr_list(self):
        out = [self._parse_expr()]
        while self.at_op(","):
            self.i += 1
            out.append(self._parse_expr())
        return out

    def _parse_order_list(self):
        out = []
        while True:
            expr = self._parse_expr()
            desc = False
            if self.at_name("ASC"):
                self.i += 1
            elif self.at_name("DESC"):
                self.i += 1
                desc = True
            out.append((expr, desc))
            if self.at_op(","):
                self.i += 1
                continue
            break
        return out

    def _parse_count(self):
        t = self.peek()
        if t is None or t.kind != "num":
            self.error("expected a number")
        self.i += 1
        value = t.value
        if isinstance(value, float):
            value = int(value)
        return value

    # -- expressions ------------------------------------------------------
    def _parse_expr(self):
        return self._parse_or()

    def _parse_or(self):
        node = self._parse_and()
        while self.at_name("OR"):
            self.i += 1
            node = ("or", node, self._parse_and())
        return node

    def _parse_and(self):
        node = self._parse_not()
        while self.at_name("AND"):
            self.i += 1
            node = ("and", node, self._parse_not())
        return node

    def _parse_not(self):
        if self.at_name("NOT"):
            self.i += 1
            return ("not", self._parse_not())
        return self._parse_cmp()

    def _parse_cmp(self):
        node = self._parse_additive()
        while True:
            t = self.peek()
            if t is not None and t.kind == "op" and t.text in _COMPARISONS:
                self.i += 1
                node = ("cmp", t.text, node, self._parse_additive())
                continue
            if self.at_name("IS"):
                self.i += 1
                neg = self.eat_name("NOT")
                if not self.at_name("NULL"):
                    self.error("expected NULL after IS")
                self.i += 1
                node = ("isnull", node, neg)
                continue
            neg = False
            if self.at_name("NOT"):
                nxt = self.peek(1)
                if nxt is None or nxt.kind != "name" or nxt.text.upper() not in ("IN", "LIKE"):
                    break
                self.i += 1
                neg = True
                nxt = self.peek()
                self.i += 1
                if nxt.text.upper() == "IN":
                    node = ("in", node, self._parse_in_list(), True)
                    continue
                node = ("like", node, self._parse_additive(), True)
                continue
            if self.at_name("IN"):
                self.i += 1
                node = ("in", node, self._parse_in_list(), False)
                continue
            if self.at_name("LIKE"):
                self.i += 1
                node = ("like", node, self._parse_additive(), False)
                continue
            break
        return node

    def _parse_in_list(self):
        self.expect_op("(")
        items = []
        if not self.at_op(")"):
            while True:
                items.append(self._parse_expr())
                if self.at_op(","):
                    self.i += 1
                    continue
                break
        self.expect_op(")")
        return items

    def _parse_additive(self):
        node = self._parse_multiplicative()
        while self.at_op("+", "-"):
            op = self.peek().text
            self.i += 1
            node = ("bin", op, node, self._parse_multiplicative())
        return node

    def _parse_multiplicative(self):
        node = self._parse_unary()
        while self.at_op("*", "/"):
            op = self.peek().text
            self.i += 1
            node = ("bin", op, node, self._parse_unary())
        return node

    def _parse_unary(self):
        if self.at_op("-", "+"):
            op = self.peek().text
            self.i += 1
            return ("un", op, self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self):
        t = self.peek()
        if t is None:
            self.error("unexpected end of expression")
        if t.kind == "num":
            self.i += 1
            return ("lit", t.value)
        if t.kind == "str":
            self.i += 1
            return ("lit", t.value)
        if t.kind == "name":
            word = t.text.upper()
            nxt = self.peek(1)
            if word in _AGGREGATES and nxt is not None and nxt.kind == "op" and nxt.text == "(":
                self.i += 1
                self.expect_op("(")
                distinct = False
                if self.eat_name("DISTINCT"):
                    distinct = True
                if self.at_op("*"):
                    self.i += 1
                    arg = None
                else:
                    arg = self._parse_expr()
                self.expect_op(")")
                if arg is None and word != "COUNT":
                    self.error("%s(*) is not allowed" % word)
                if distinct and word != "COUNT":
                    self.error("DISTINCT is only allowed with COUNT")
                self._aggseq += 1
                return ("agg", word, arg, distinct, self._aggseq)
            self.i += 1
            if self.at_op("."):
                self.i += 1
                t2 = self.peek()
                if t2 is None:
                    self.error("expected a column name")
                if t2.kind == "name":
                    self.i += 1
                    return ("col", t.text, t2.text)
                if t2.kind == "op" and t2.text == "*":
                    self.i += 1
                    return ("col", t.text, "*")
                if t2.kind == "op" and t2.text == "]" and self.peek(1) is not None \
                        and self.peek(1).kind == "op" and self.peek(1).text == "*":
                    self.i += 2
                    return ("col", t.text, "*")
                self.error("expected a column name")
            if word in _RESERVED:
                self.error("unexpected keyword %r" % t.text)
            return ("col", None, t.text)
        if t.kind == "op" and t.text == "(":
            self.i += 1
            inner = self._parse_expr()
            self.expect_op(")")
            return inner
        self.error("unexpected %r" % t.text)


def _parse(sql):
    return _Parser(sql, _tokenize(sql)).parse()


# --------------------------------------------------------------------------
# AST helpers
# --------------------------------------------------------------------------

def _children(node):
    kind = node[0]
    if kind == "bin":
        return [node[2], node[3]]
    if kind == "cmp":
        return [node[2], node[3]]
    if kind == "like":
        return [node[1], node[2]]
    if kind in ("un", "not", "isnull"):
        return [node[1]]
    if kind in ("and", "or"):
        return [node[1], node[2]]
    if kind == "in":
        return [node[1]] + list(node[2])
    if kind == "agg":
        return [node[2]] if node[2] is not None else []
    return []


def _walk(node):
    yield node
    for child in _children(node):
        yield from _walk(child)


def _has_agg(exprs):
    for expr in exprs:
        if expr is None:
            continue
        for node in _walk(expr):
            if node[0] == "agg":
                return True
    return False


def _hashable(value):
    if value is None or isinstance(value, (str, bytes, int, float)):
        return value
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (list, tuple)):
        return ("tuple", tuple(_hashable(v) for v in value))
    if isinstance(value, dict):
        return (
            "dict",
            tuple(sorted((_hashable(k), _hashable(v)) for k, v in value.items())),
        )
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted(_hashable(v) for v in value)))
    return ("obj", repr(value))


def _truthy(value):
    """Three valued truth test: True, False or None (unknown)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return len(value) > 0
    return bool(value)


def _and(a, b):
    ta, tb = _truthy(a), _truthy(b)
    if ta is False or tb is False:
        return False
    if ta is None or tb is None:
        return None
    return True


def _or(a, b):
    ta, tb = _truthy(a), _truthy(b)
    if ta is True or tb is True:
        return True
    if ta is None or tb is None:
        return None
    return False


def _compare(op, a, b):
    if a is None or b is None:
        return None
    if op == "=":
        return a == b
    if op in ("!=", "<>"):
        return a != b
    if op == "<":
        return a < b
    if op == "<=":
        return a <= b
    if op == ">":
        return a > b
    if op == ">=":
        return a >= b
    raise SyntaxError("unknown comparison operator %r" % (op,))


@functools.lru_cache(maxsize=512)
def _like_regex(pattern):
    out = []
    for ch in pattern:
        if ch == "%":
            out.append(".*")
        elif ch == "_":
            out.append(".")
        else:
            out.append(re.escape(ch))
    return re.compile("".join(out) + r"\Z")


def _like(value, pattern):
    if value is None or pattern is None:
        return None
    return _like_regex(str(pattern)).match(str(value)) is not None


def _in_test(value, values, negated):
    if value is None:
        return None
    found = False
    unknown = False
    for other in values:
        if other is None:
            unknown = True
            continue
        if other == value:
            found = True
            break
    if found:
        return False if negated else True
    if unknown:
        return None
    return True if negated else False


# --------------------------------------------------------------------------
# evaluation context
# --------------------------------------------------------------------------

class _Ctx:
    __slots__ = ("aliases", "colsets", "env", "rows", "cache")

    def __init__(self, aliases, colsets):
        self.aliases = aliases
        self.colsets = colsets
        self.env = {}
        self.rows = ()
        self.cache = {}


def _resolve_columns(table, name, ctx):
    if table is not None:
        if table not in ctx.env:
            raise KeyError("unknown table %r" % (table,))
        return ctx.env[table].get(name)
    for alias in ctx.aliases:
        cols = ctx.colsets.get(alias)
        if cols and name in cols:
            row = ctx.env.get(alias)
            return None if row is None else row.get(name)
    for alias in ctx.aliases:
        row = ctx.env.get(alias)
        if row is not None and name in row:
            return row.get(name)
    raise KeyError("unknown column %r" % (name,))


def _eval_agg(node, ctx):
    idx = node[4]
    if idx in ctx.cache:
        return ctx.cache[idx]
    func, arg, distinct = node[1], node[2], node[3]
    if arg is None:                      # COUNT(*)
        value = len(ctx.rows)
        ctx.cache[idx] = value
        return value
    saved = ctx.env
    raw = []
    for row in ctx.rows:
        ctx.env = row
        raw.append(_ev(arg, ctx))
    ctx.env = saved
    vals = [v for v in raw if v is not None]
    if func == "COUNT":
        if distinct:
            seen = set()
            for v in vals:
                seen.add(_hashable(v))
            value = len(seen)
        else:
            value = len(vals)
    elif func == "SUM":
        value = sum(vals) if vals else None
    elif func == "AVG":
        value = (sum(vals) / len(vals)) if vals else None
    elif func == "MIN":
        value = min(vals) if vals else None
    elif func == "MAX":
        value = max(vals) if vals else None
    else:  # pragma: no cover - guarded by the parser
        raise SyntaxError("unknown aggregate %r" % (func,))
    ctx.cache[idx] = value
    return value


def _ev(node, ctx):
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "col":
        return _resolve_columns(node[1], node[2], ctx)
    if kind == "bin":
        op = node[1]
        a = _ev(node[2], ctx)
        b = _ev(node[3], ctx)
        if a is None or b is None:
            return None
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            if b == 0:
                return None
            return a / b
        raise SyntaxError("unknown operator %r" % (op,))
    if kind == "un":
        v = _ev(node[2], ctx)
        if v is None:
            return None
        return -v if node[1] == "-" else +v
    if kind == "cmp":
        return _compare(node[1], _ev(node[2], ctx), _ev(node[3], ctx))
    if kind == "and":
        return _and(_ev(node[1], ctx), _ev(node[2], ctx))
    if kind == "or":
        return _or(_ev(node[1], ctx), _ev(node[2], ctx))
    if kind == "not":
        v = _ev(node[1], ctx)
        return None if v is None else (not _truthy(v))
    if kind == "isnull":
        is_null = _ev(node[1], ctx) is None
        return (not is_null) if node[2] else is_null
    if kind == "in":
        values = [_ev(item, ctx) for item in node[2]]
        return _in_test(_ev(node[1], ctx), values, node[3])
    if kind == "like":
        result = _like(_ev(node[1], ctx), _ev(node[2], ctx))
        if result is None:
            return None
        return (not result) if node[3] else result
    if kind == "agg":
        return _eval_agg(node, ctx)
    raise SyntaxError("unknown expression node %r" % (kind,))


# --------------------------------------------------------------------------
# sorting
# --------------------------------------------------------------------------

def _rank(value):
    if value is None:
        return 0
    if isinstance(value, bool):
        return 1
    if isinstance(value, (int, float)):
        return 1
    if isinstance(value, str):
        return 2
    if isinstance(value, (bytes, bytearray)):
        return 3
    return 4


class _SortVal:
    """Sort key with NULLs first (ASC) / last (DESC)."""

    __slots__ = ("value", "desc")

    def __init__(self, value, desc):
        self.value = value
        self.desc = desc

    def __lt__(self, other):
        a = self.value
        b = other.value
        a_null = a is None
        b_null = b is None
        if a_null or b_null:
            if a_null and b_null:
                return False
            return a_null if not self.desc else b_null
        ra = _rank(a)
        rb = _rank(b)
        if ra != rb:
            return ra < rb
        try:
            return (a > b) if self.desc else (a < b)
        except TypeError:
            return False


# --------------------------------------------------------------------------
# execution
# --------------------------------------------------------------------------

def _union_cols(rows):
    cols = []
    seen = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                cols.append(key)
    return tuple(cols)


def _validate(stmt, tables, output_keys):
    aliases = [s.alias for s in stmt.sources]
    known = set(aliases)
    colsets = {s.alias: _union_cols(tables[s.table]) for s in stmt.sources}

    def check(node, order_ok):
        for found in _walk(node):
            if found[0] != "col":
                continue
            table, name = found[1], found[2]
            if name == "*":
                if table is not None and table not in known:
                    raise KeyError("unknown table %r" % (table,))
                continue
            if table is not None:
                if table not in known:
                    raise KeyError("unknown table %r" % (table,))
                cols = colsets.get(table, ())
                if cols and name not in cols:
                    raise KeyError("%r.%s" % (table, name))
            else:
                hit = False
                for alias in aliases:
                    cols = colsets.get(alias, ())
                    if cols and name in cols:
                        hit = True
                        break
                if not hit and not (order_ok and name in output_keys):
                    raise KeyError("unknown column %r" % (name,))

    for source in stmt.sources:
        if source.cond is not None:
            check(source.cond, False)
    for item in stmt.items:
        check(item.expr, False)
    if stmt.where is not None:
        check(stmt.where, False)
    for expr in stmt.group_by or ():
        check(expr, False)
    if stmt.having is not None:
        check(stmt.having, False)
    for expr, _desc in stmt.order_by or ():
        check(expr, True)


def _build_rows(sources, tables, colsets, ctx):
    envs = [{}]
    for source in sources:
        rows = tables[source.table]
        alias = source.alias
        out = []
        for env in envs:
            matched = False
            for row in rows:
                if source.cond is not None:
                    candidate = dict(env)
                    candidate[alias] = row
                    ctx.env = candidate
                    if not _truthy(_ev(source.cond, ctx)):
                        continue
                new_env = dict(env)
                new_env[alias] = row
                out.append(new_env)
                matched = True
            if source.left and not matched:
                new_env = dict(env)
                new_env[alias] = {c: None for c in colsets.get(alias, ())}
                out.append(new_env)
        envs = out
    return envs


def _expand_star(ctx, table):
    if table is not None and table not in ctx.env:
        raise KeyError("unknown table %r" % (table,))
    result = []
    for alias in ctx.aliases:
        if table is not None and alias != table:
            continue
        row = ctx.env.get(alias) or {}
        names = [c for c in ctx.colsets.get(alias, ()) if c in row]
        for key in row:
            if key not in names:
                names.append(key)
        for key in names:
            result.append((key, row.get(key)))
    return result


def query(sql, tables):
    """Run a mini SQL ``SELECT`` statement and return the result rows."""
    stmt = _parse(sql)

    # ---------------------------------------------------------------- tables
    for source in stmt.sources:
        if source.table not in tables:
            raise KeyError(source.table)

    aliases = [s.alias for s in stmt.sources]
    colsets = {s.alias: _union_cols(tables[s.table]) for s in stmt.sources}

    output_keys = []
    for item in stmt.items:
        key = item.key()
        if key not in output_keys:
            output_keys.append(key)

    _validate(stmt, tables, set(output_keys))

    ctx = _Ctx(aliases, colsets)

    # ----------------------------------------------------------------- joins
    envs = _build_rows(stmt.sources, tables, colsets, ctx)

    # ----------------------------------------------------------------- where
    ctx.rows = ()
    if stmt.where is not None:
        kept = []
        for env in envs:
            ctx.env = env
            if _truthy(_ev(stmt.where, ctx)):
                kept.append(env)
        envs = kept

    # ------------------------------------------------------------- grouping
    if stmt.group_by:
        positions = {}
        groups = []
        for env in envs:
            ctx.env = env
            key = tuple(_hashable(_ev(expr, ctx)) for expr in stmt.group_by)
            index = positions.get(key)
            if index is None:
                positions[key] = len(groups)
                groups.append([env])
            else:
                groups[index].append(env)
    else:
        if stmt.having is not None or _has_agg(
            [item.expr for item in stmt.items] + [stmt.having]
        ):
            groups = [envs]
        else:
            groups = [[env] for env in envs]

    # ------------------------------------------------- projection / having
    results = []
    for group in groups:
        ctx.rows = group
        ctx.cache = {}
        ctx.env = group[0] if group else {alias: {} for alias in aliases}
        out = {}
        for item in stmt.items:
            expr = item.expr
            if expr[0] == "col" and expr[2] == "*":
                for name, value in _expand_star(ctx, expr[1]):
                    out[name] = value
            else:
                out[item.key()] = _ev(expr, ctx)
        if stmt.having is not None:
            if not _truthy(_ev(stmt.having, ctx)):
                continue
        results.append((out, ctx.env, group))

    # ------------------------------------------------------------- distinct
    if stmt.distinct:
        seen = set()
        unique = []
        for record in results:
            key = tuple(_hashable(v) for v in record[0].values())
            marker = key
            if marker in seen:
                continue
            seen.add(marker)
            unique.append(record)
        results = unique

    # ------------------------------------------------------------- ordering
    if stmt.order_by:
        decorated = []
        for record in results:
            out, env, group = record
            ctx.env = env
            ctx.rows = group
            ctx.cache = {}
            keys = []
            for expr, desc in stmt.order_by:
                if (
                    expr[0] == "col"
                    and expr[2] != "*"
                    and expr[2] in out
                ):
                    value = out[expr[2]]
                else:
                    value = _ev(expr, ctx)
                keys.append(_SortVal(value, desc))
            decorated.append((keys, record))
        decorated.sort(key=lambda pair: pair[0])
        results = [pair[1] for pair in decorated]

    # ---------------------------------------------------------------- limits
    start = stmt.offset or 0
    if start < 0:
        start = 0
    if stmt.limit is None:
        selected = results[start:]
    else:
        selected = results[start:start + max(stmt.limit, 0)]
    return [dict(record[0]) for record in selected]
