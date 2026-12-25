"""A mini SQL SELECT engine built only with the Python standard library.

Supported syntax::

    SELECT [DISTINCT] items FROM t [alias] [[LEFT] JOIN u [alias] ON cond]...
           [WHERE cond] [GROUP BY exprs] [HAVING cond]
           [ORDER BY expr [ASC|DESC], ...] [LIMIT n [OFFSET m]]

Public entry point: ``query(sql, tables) -> list[dict]``.
"""

from __future__ import annotations

import re
from functools import cmp_to_key, lru_cache

__all__ = ["query"]

_KEYWORDS = frozenset({
    "SELECT", "DISTINCT", "FROM", "LEFT", "JOIN", "ON", "WHERE", "GROUP",
    "BY", "HAVING", "ORDER", "LIMIT", "OFFSET", "ASC", "DESC", "AND", "OR",
    "NOT", "IN", "LIKE", "IS", "NULL", "AS",
})
_AGGREGATES = frozenset({"COUNT", "SUM", "AVG", "MIN", "MAX"})
_COMPARE_OPS = frozenset({"=", "!=", "<>", "<", "<=", ">", ">="})
_TWO_CHAR_OPS = frozenset({"!=", "<>", "<=", ">="})
_SIMPLE_OPS = frozenset("*/+-<>=(),.")


# --------------------------------------------------------------------------- #
# tokenizer
# --------------------------------------------------------------------------- #
def _tokenize(sql):
    """Return a list of (kind, value, start, end) tokens; kind in KW/ID/NUM/STR/OP/EOF."""
    tokens = []
    n = len(sql)
    i = 0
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
                    raise SyntaxError("unterminated string literal")
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            tokens.append(("STR", "".join(buf), i, j + 1))
            i = j + 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and sql[i + 1].isdigit()):
            j = i
            while j < n and sql[j].isdigit():
                j += 1
            is_float = False
            if j < n and sql[j] == "." and j + 1 < n and sql[j + 1].isdigit():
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
            tokens.append(("NUM", float(text) if is_float else int(text), i, j))
            i = j
            continue
        pair = sql[i:i + 2]
        if pair in _TWO_CHAR_OPS:
            tokens.append(("OP", pair, i, i + 2))
            i += 2
            continue
        if ch in _SIMPLE_OPS:
            tokens.append(("OP", ch, i, i + 1))
            i += 1
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            word = sql[i:j]
            up = word.upper()
            if up in _KEYWORDS:
                tokens.append(("KW", up, i, j))
            else:
                tokens.append(("ID", word, i, j))
            i = j
            continue
        raise SyntaxError("unexpected character %r at position %d" % (ch, i))
    tokens.append(("EOF", None, n, n))
    return tokens


# --------------------------------------------------------------------------- #
# parser
# --------------------------------------------------------------------------- #
class _Parser:
    def __init__(self, sql, tokens):
        self.sql = sql
        self.t = tokens
        self.i = 0

    # -- token helpers ---------------------------------------------------- #
    def _tok(self, k=0):
        j = self.i + k
        if j >= len(self.t):
            return self.t[-1]
        return self.t[j]

    def _kw_at(self, k=0):
        t = self._tok(k)
        return t[1] if t[0] == "KW" else None

    def _is_kw(self, word, k=0):
        return self._kw_at(k) == word

    def _is_op(self, ch, k=0):
        t = self._tok(k)
        return t[0] == "OP" and t[1] == ch

    def _is_id(self, k=0):
        return self._tok(k)[0] == "ID"

    def _advance(self):
        t = self.t[self.i]
        if t[0] != "EOF":
            self.i += 1
        return t

    def _expect_kw(self, word):
        if not self._is_kw(word):
            raise SyntaxError("expected %s near %r" % (word, self._tok()[1]))
        return self._advance()

    def _expect_op(self, ch):
        if not self._is_op(ch):
            raise SyntaxError("expected %r near %r" % (ch, self._tok()[1]))
        return self._advance()

    # -- clauses ---------------------------------------------------------- #
    def parse(self):
        self._expect_kw("SELECT")
        distinct = False
        if self._is_kw("DISTINCT"):
            self._advance()
            distinct = True
        items = self._parse_items()
        self._expect_kw("FROM")
        first = self._parse_table()
        joins = []
        while self._is_kw("JOIN") or self._is_kw("LEFT"):
            left = False
            if self._is_kw("LEFT"):
                self._advance()
                left = True
            self._expect_kw("JOIN")
            spec = self._parse_table()
            self._expect_kw("ON")
            spec["left"] = left
            spec["cond"] = self._parse_expr()
            joins.append(spec)
        tables = [first] + joins

        where = None
        if self._is_kw("WHERE"):
            self._advance()
            where = self._parse_expr()

        group = []
        if self._is_kw("GROUP"):
            self._advance()
            self._expect_kw("BY")
            group.append(self._parse_expr())
            while self._is_op(","):
                self._advance()
                group.append(self._parse_expr())

        having = None
        if self._is_kw("HAVING"):
            self._advance()
            having = self._parse_expr()

        order = []
        if self._is_kw("ORDER"):
            self._advance()
            self._expect_kw("BY")
            order.append(self._parse_order_item())
            while self._is_op(","):
                self._advance()
                order.append(self._parse_order_item())

        limit = offset = None
        if self._is_kw("LIMIT"):
            self._advance()
            limit = self._parse_count()
            if self._is_kw("OFFSET"):
                self._advance()
                offset = self._parse_count()

        if self._tok()[0] != "EOF":
            raise SyntaxError("unexpected token %r" % (self._tok()[1],))

        return {
            "distinct": distinct,
            "items": items,
            "tables": tables,
            "where": where,
            "group": group,
            "having": having,
            "order": order,
            "limit": limit,
            "offset": offset,
        }

    def _parse_items(self):
        items = [self._parse_item()]
        while self._is_op(","):
            self._advance()
            items.append(self._parse_item())
        return items

    def _parse_item(self):
        if self._is_op("*"):
            self._advance()
            return {"kind": "star", "alias": None}
        if self._is_id() and self._is_op(".", 1) and self._is_op("*", 2):
            name = self._advance()[1]
            self._advance()
            self._advance()
            return {"kind": "star", "alias": name}
        start = self.i
        node = self._parse_expr()
        key = None
        if self._is_kw("AS"):
            self._advance()
            if not self._is_id():
                raise SyntaxError("expected alias after AS near %r" % (self._tok()[1],))
            key = self._advance()[1]
        elif self._is_id():
            key = self._advance()[1]
        end = self.i - 1
        text = self.sql[self.t[start][2]:self.t[end][3]].strip()
        return {"kind": "expr", "node": node, "key": key, "text": text}

    def _parse_table(self):
        t = self._tok()
        if t[0] != "ID":
            raise SyntaxError("expected table name near %r" % (t[1],))
        name = self._advance()[1]
        alias = name
        if self._is_kw("AS"):
            self._advance()
            if not self._is_id():
                raise SyntaxError("expected alias near %r" % (self._tok()[1],))
            alias = self._advance()[1]
        elif self._is_id():
            alias = self._advance()[1]
        return {"name": name, "alias": alias}

    def _parse_order_item(self):
        node = self._parse_expr()
        desc = False
        if self._is_kw("ASC"):
            self._advance()
        elif self._is_kw("DESC"):
            self._advance()
            desc = True
        return (node, desc)

    def _parse_count(self):
        t = self._tok()
        if t[0] != "NUM" or not isinstance(t[1], int) or isinstance(t[1], bool) or t[1] < 0:
            raise SyntaxError("LIMIT/OFFSET requires a non-negative integer")
        return self._advance()[1]

    # -- expressions ------------------------------------------------------ #
    def _parse_expr(self):
        return self._parse_or()

    def _parse_or(self):
        node = self._parse_and()
        while self._is_kw("OR"):
            self._advance()
            node = ("OR", node, self._parse_and())
        return node

    def _parse_and(self):
        node = self._parse_not()
        while self._is_kw("AND"):
            self._advance()
            node = ("AND", node, self._parse_not())
        return node

    def _parse_not(self):
        if self._is_kw("NOT"):
            self._advance()
            return ("NOT", self._parse_not())
        return self._parse_cmp()

    def _parse_cmp(self):
        node = self._parse_add()
        while True:
            if self._is_kw("IS"):
                self._advance()
                neg = False
                if self._is_kw("NOT"):
                    self._advance()
                    neg = True
                self._expect_kw("NULL")
                node = ("ISNULL", node, neg)
                continue
            neg = False
            if self._is_kw("NOT") and self._kw_at(1) in ("IN", "LIKE"):
                self._advance()
                neg = True
            if self._is_kw("IN"):
                self._advance()
                self._expect_op("(")
                elems = [self._parse_expr()]
                while self._is_op(","):
                    self._advance()
                    elems.append(self._parse_expr())
                self._expect_op(")")
                node = ("IN", node, elems, neg)
                continue
            if self._is_kw("LIKE"):
                self._advance()
                node = ("LIKE", node, self._parse_primary())
                continue
            t = self._tok()
            if t[0] == "OP" and t[1] in _COMPARE_OPS:
                self._advance()
                node = ("CMP", t[1], node, self._parse_add())
                continue
            break
        return node

    def _parse_add(self):
        node = self._parse_mul()
        while True:
            t = self._tok()
            if t[0] == "OP" and t[1] in ("+", "-"):
                self._advance()
                node = ("BIN", t[1], node, self._parse_mul())
                continue
            break
        return node

    def _parse_mul(self):
        node = self._parse_unary()
        while True:
            t = self._tok()
            if t[0] == "OP" and t[1] in ("*", "/"):
                self._advance()
                node = ("BIN", t[1], node, self._parse_unary())
                continue
            break
        return node

    def _parse_unary(self):
        if self._is_op("+"):
            self._advance()
            return self._parse_unary()
        if self._is_op("-"):
            self._advance()
            return ("NEG", self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self):
        t = self._tok()
        if t[0] == "NUM" or t[0] == "STR":
            self._advance()
            return ("LIT", t[1])
        if t[0] == "KW":
            if t[1] == "NULL":
                self._advance()
                return ("LIT", None)
            if t[1] == "NOT":
                self._advance()
                return ("NOT", self._parse_unary())
        if t[0] == "ID":
            nxt = self._tok(1)
            if nxt[0] == "OP" and nxt[1] == "(":
                return self._parse_call()
            if nxt[0] == "OP" and nxt[1] == ".":
                self._advance()
                self._advance()
                c = self._tok()
                if c[0] != "ID":
                    raise SyntaxError("expected column name after '.' near %r" % (c[1],))
                self._advance()
                return ("COL", t[1], c[1])
            self._advance()
            return ("COL", None, t[1])
        if t[0] == "OP" and t[1] == "(":
            self._advance()
            node = self._parse_expr()
            self._expect_op(")")
            return node
        raise SyntaxError("unexpected token %r" % (t[1],))

    def _parse_call(self):
        name = self._advance()[1].upper()
        self._expect_op("(")
        distinct = False
        if self._is_op("*"):
            self._advance()
            arg = ("STAR",)
        elif self._is_kw("DISTINCT"):
            self._advance()
            distinct = True
            arg = self._parse_expr()
        elif self._is_op(")"):
            arg = None
        else:
            arg = self._parse_expr()
            if self._is_op(","):
                raise SyntaxError("too many arguments for %s()" % name)
        self._expect_op(")")
        if name not in _AGGREGATES:
            raise SyntaxError("unknown function: %s()" % name)
        return ("AGG", name, arg, distinct)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _item_key(item):
    if item["key"] is not None:
        return item["key"]
    node = item["node"]
    if node[0] == "COL":
        return node[2]
    return item["text"]


def _has_agg(query):
    def walk(node):
        if node[0] == "AGG":
            return True
        for child in node[1:]:
            if isinstance(child, tuple):
                if walk(child):
                    return True
            elif isinstance(child, list):
                for e in child:
                    if walk(e):
                        return True
        return False

    for item in query["items"]:
        if item["kind"] == "expr" and walk(item["node"]):
            return True
    if query["having"] is not None and walk(query["having"]):
        return True
    return False


def _hash_key(values):
    try:
        hash(values)
    except TypeError:
        return tuple(repr(v) for v in values)
    return tuple(values)


def _row_key(out):
    items = []
    for k, v in out.items():
        try:
            hash(v)
        except TypeError:
            items.append((k, repr(v)))
        else:
            items.append((k, v))
    return tuple(items)


def _dedupe(values):
    out = []
    for v in values:
        if not any(_eq(v, w) for w in out):
            out.append(v)
    return out


def _eq(a, b):
    if a is b:
        return True
    try:
        return bool(a == b)
    except TypeError:
        return False


def _in_list(v, elems):
    if v is None:
        return True if any(e is None for e in elems) else None
    for e in elems:
        if e is None:
            continue
        try:
            if v == e:
                return True
        except TypeError:
            pass
    return False


@lru_cache(maxsize=512)
def _like_re(pattern):
    parts = []
    for ch in pattern:
        if ch == "%":
            parts.append(".*")
        elif ch == "_":
            parts.append(".")
        else:
            parts.append(re.escape(ch))
    return re.compile("".join(parts), re.DOTALL)


def _like_match(pattern, value):
    return _like_re(pattern).fullmatch(value) is not None


def _rank(v):
    if isinstance(v, bool) or isinstance(v, (int, float)):
        return 1
    if isinstance(v, str):
        return 2
    return 3


def _cmp_vals(a, b):
    if a is None and b is None:
        return 0
    if a is None:
        return -1
    if b is None:
        return 1
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if ra in (1, 2):
        try:
            return (a > b) - (a < b)
        except TypeError:
            return 0
    sa, sb = repr(a), repr(b)
    return (sa > sb) - (sa < sb)


def _make_comparator(order):
    descs = [d for _, d in order]

    def cmp(a, b):
        for i in range(len(descs)):
            c = _cmp_vals(a[0][i], b[0][i])
            if descs[i]:
                c = -c
            if c:
                return c
        return 0

    return cmp


# --------------------------------------------------------------------------- #
# engine
# --------------------------------------------------------------------------- #
class _Engine:
    def __init__(self, tables):
        self.tables = tables

    def run(self, q):
        scope = []
        for spec in q["tables"]:
            name = spec["name"]
            if name not in self.tables:
                raise KeyError("unknown table: %s" % name)
            rows = self.tables[name]
            cols = set()
            for r in rows:
                cols.update(r.keys())
            scope.append({"name": name, "alias": spec["alias"], "cols": cols, "rows": rows})

        # ---- FROM / JOIN ------------------------------------------------- #
        first = scope[0]
        joined = []
        for row in first["rows"]:
            jr = {}
            for c in first["cols"]:
                jr[(first["alias"], c)] = row.get(c)
            joined.append(jr)

        for spec, sc in zip(q["tables"][1:], scope[1:]):
            cond = spec["cond"]
            left = spec["left"]
            out = []
            for jr in joined:
                hit = False
                for r in sc["rows"]:
                    cand = dict(jr)
                    for c in sc["cols"]:
                        cand[(sc["alias"], c)] = r.get(c)
                    if self._ev(cond, scope, cand, (cand,)) is True:
                        out.append(cand)
                        hit = True
                if not hit and left:
                    cand = dict(jr)
                    for c in sc["cols"]:
                        cand[(sc["alias"], c)] = None
                    out.append(cand)
            joined = out

        # ---- WHERE ------------------------------------------------------- #
        if q["where"] is not None:
            joined = [jr for jr in joined if self._ev(q["where"], scope, jr, (jr,)) is True]

        # ---- GROUP BY ---------------------------------------------------- #
        if q["group"]:
            groups = []
            index = {}
            for jr in joined:
                key = _hash_key(tuple(self._ev(e, scope, jr, (jr,)) for e in q["group"]))
                pos = index.get(key)
                if pos is None:
                    index[key] = len(groups)
                    groups.append((jr, [jr]))
                else:
                    groups[pos][1].append(jr)
        else:
            groups = [(joined[0] if joined else None, joined)]

        # ---- HAVING ------------------------------------------------------ #
        if q["having"] is not None:
            groups = [g for g in groups if self._ev(q["having"], scope, g[0], g[1]) is True]

        # no rows, no grouping, no aggregate -> no result rows at all
        if not q["group"] and not joined and not _has_agg(q):
            groups = []

        # ---- projection -------------------------------------------------- #
        results = []
        for rep, grows in groups:
            out = {}
            for item in q["items"]:
                if item["kind"] == "star":
                    alias = item["alias"]
                    for sc in scope:
                        if alias is not None and alias not in (sc["alias"], sc["name"]):
                            continue
                        for c in sc["cols"]:
                            out[c] = rep[(sc["alias"], c)] if rep is not None else None
                else:
                    out[_item_key(item)] = self._ev(item["node"], scope, rep, grows)
            results.append((out, rep, grows))

        # ---- DISTINCT ---------------------------------------------------- #
        if q["distinct"]:
            seen = set()
            keep = []
            for r in results:
                k = _row_key(r[0])
                if k in seen:
                    continue
                seen.add(k)
                keep.append(r)
            results = keep

        # ---- ORDER BY ---------------------------------------------------- #
        if q["order"]:
            decorated = []
            for r in results:
                vals = [self._order_value(node, r[0], scope, r[1], r[2]) for node, _ in q["order"]]
                decorated.append((vals, r))
            decorated.sort(key=cmp_to_key(_make_comparator(q["order"])))
            results = [r for _, r in decorated]

        # ---- LIMIT / OFFSET --------------------------------------------- #
        if q["offset"]:
            results = results[q["offset"]:]
        if q["limit"] is not None:
            results = results[:q["limit"]]

        return [r[0] for r in results]

    # -- expression evaluation -------------------------------------------- #
    def _ev(self, node, scope, row, rows):
        kind = node[0]
        if kind == "LIT":
            return node[1]
        if kind == "COL":
            return self._col(scope, row, node[1], node[2])
        if kind == "AGG":
            return self._aggregate(node, scope, rows)
        if kind == "NEG":
            v = self._ev(node[1], scope, row, rows)
            if v is None:
                return None
            try:
                return -v
            except TypeError:
                return None
        if kind == "BIN":
            a = self._ev(node[2], scope, row, rows)
            b = self._ev(node[3], scope, row, rows)
            if a is None or b is None:
                return None
            op = node[1]
            try:
                if op == "+":
                    return a + b
                if op == "-":
                    return a - b
                if op == "*":
                    return a * b
                if b == 0:
                    return None
                return a / b
            except TypeError:
                return None
        if kind == "CMP":
            a = self._ev(node[2], scope, row, rows)
            b = self._ev(node[3], scope, row, rows)
            if a is None or b is None:
                return None
            op = node[1]
            try:
                if op == "=":
                    return bool(a == b)
                if op in ("!=", "<>"):
                    return not (a == b)
                if op == "<":
                    return bool(a < b)
                if op == "<=":
                    return bool(a <= b)
                if op == ">":
                    return bool(a > b)
                return bool(a >= b)
            except TypeError:
                return None
        if kind == "AND":
            a = self._ev(node[1], scope, row, rows)
            if a is False:
                return False
            b = self._ev(node[2], scope, row, rows)
            if b is False:
                return False
            if a is True and b is True:
                return True
            return None
        if kind == "OR":
            a = self._ev(node[1], scope, row, rows)
            if a is True:
                return True
            b = self._ev(node[2], scope, row, rows)
            if b is True:
                return True
            if a is False and b is False:
                return False
            return None
        if kind == "NOT":
            v = self._ev(node[1], scope, row, rows)
            if v is None:
                return None
            return not v
        if kind == "ISNULL":
            v = self._ev(node[1], scope, row, rows)
            return (v is not None) if node[2] else (v is None)
        if kind == "IN":
            v = self._ev(node[1], scope, row, rows)
            elems = [self._ev(e, scope, row, rows) for e in node[2]]
            res = _in_list(v, elems)
            if node[3]:
                return None if res is None else not res
            return res
        if kind == "LIKE":
            v = self._ev(node[1], scope, row, rows)
            pat = self._ev(node[2], scope, row, rows)
            if v is None or pat is None:
                return None
            if not isinstance(v, str) or not isinstance(pat, str):
                return False
            return _like_match(pat, v)
        raise SyntaxError("malformed expression node: %r" % (node,))

    def _col(self, scope, row, alias, name):
        if alias is not None:
            for sc in scope:
                if alias == sc["alias"] or alias == sc["name"]:
                    if name not in sc["cols"]:
                        raise KeyError("unknown column: %s.%s" % (alias, name))
                    return row.get((sc["alias"], name)) if row is not None else None
            raise KeyError("unknown table: %s" % alias)
        for sc in scope:
            if name in sc["cols"]:
                return row.get((sc["alias"], name)) if row is not None else None
        raise KeyError("unknown column: %s" % name)

    def _aggregate(self, node, scope, rows):
        name, arg, distinct = node[1], node[2], node[3]
        if name == "COUNT":
            if arg is None or arg[0] == "STAR":
                return len(rows)
            vals = [v for v in (self._ev(arg, scope, r, (r,)) for r in rows) if v is not None]
            if distinct:
                vals = _dedupe(vals)
            return len(vals)
        if arg is None:
            vals = []
        else:
            vals = [v for v in (self._ev(arg, scope, r, (r,)) for r in rows) if v is not None]
        if name == "SUM":
            return sum(vals) if vals else None
        if name == "AVG":
            if not vals:
                return None
            return sum(vals) / len(vals)
        if not vals:
            return None
        best = vals[0]
        for v in vals[1:]:
            c = _cmp_vals(v, best)
            if (name == "MIN" and c < 0) or (name == "MAX" and c > 0):
                best = v
        return best

    def _order_value(self, node, out, scope, rep, grows):
        if node[0] == "COL":
            name = node[2]
            if name in out:
                return out[name]
            low = name.lower()
            for k, v in out.items():
                if k.lower() == low:
                    return v
        return self._ev(node, scope, rep, grows)


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def query(sql: str, tables: dict[str, list[dict]]) -> list[dict]:
    """Run a mini SQL SELECT over ``tables`` and return the projected rows."""
    tokens = _tokenize(sql)
    parsed = _Parser(sql, tokens).parse()
    return _Engine(tables).run(parsed)
