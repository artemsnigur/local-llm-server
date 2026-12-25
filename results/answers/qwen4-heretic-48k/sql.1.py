"""A small, self-contained SQL SELECT engine built only on the standard library.

Grammar supported::

    SELECT [DISTINCT] items FROM t [alias]
           [[LEFT] JOIN u [alias] ON cond]...
           [WHERE cond] [GROUP BY exprs] [HAVING cond]
           [ORDER BY expr [ASC|DESC], ...]
           [LIMIT n [OFFSET m]]

Expressions support: columns (``col`` / ``alias.col``), integers, floats,
``'strings'`` (``''`` escapes a quote), ``NULL``, arithmetic ``+ - * /``,
parentheses, comparisons ``= != <> < <= > >=``, ``AND`` / ``OR`` / ``NOT``,
``IS [NOT] NULL``, ``[NOT] IN (list)``, ``[NOT] LIKE 'pat%te_n'`` and the
aggregates ``COUNT(*), COUNT(x), COUNT(DISTINCT x), SUM, AVG, MIN, MAX``.

NULL follows three-valued logic: comparisons with NULL are unknown and
WHERE / HAVING / JOIN ON keep only rows that evaluate to true.  Aggregates skip
NULL values; SUM/AVG/MIN/MAX over nothing yield NULL.

Errors: unknown table / column -> KeyError, malformed SQL -> SyntaxError.
"""

from __future__ import annotations

import re
from functools import cmp_to_key

__all__ = ["query"]

_AGG_FUNCS = frozenset({"COUNT", "SUM", "AVG", "MIN", "MAX"})

_STOP_WORDS = frozenset({
    "SELECT", "DISTINCT", "FROM", "JOIN", "LEFT", "ON", "WHERE", "GROUP", "BY",
    "HAVING", "ORDER", "ASC", "DESC", "LIMIT", "OFFSET", "AND", "OR", "NOT",
    "IN", "LIKE", "IS", "NULL", "AS",
})

_COMP_OPS = frozenset({"=", "!=", "<>", "<", "<=", ">", ">="})
_TWO_CHAR_OPS = ("!=", "<>", "<=", ">=")


# --------------------------------------------------------------------- lexing

def _tokenize(sql: str):
    toks = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
            continue
        if c == "'":
            j = i + 1
            buf = []
            while True:
                if j >= n:
                    raise SyntaxError("unterminated string literal")
                ch = sql[j]
                if ch == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    j += 1
                    break
                buf.append(ch)
                j += 1
            toks.append(("str", "".join(buf), i, j))
            i = j
            continue
        if c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            j = i
            while j < n and sql[j].isdigit():
                j += 1
            is_float = False
            if j < n and sql[j] == ".":
                if j + 1 < n and sql[j + 1].isdigit():
                    is_float = True
                    j += 1
                    while j < n and sql[j].isdigit():
                        j += 1
                else:
                    raise SyntaxError("malformed number literal %r" % sql[i:j + 1])
            text = sql[i:j]
            toks.append(("num", float(text) if is_float else int(text), i, j))
            i = j
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            toks.append(("ident", sql[i:j], i, j))
            i = j
            continue
        pair = sql[i:i + 2]
        if pair in _TWO_CHAR_OPS:
            toks.append(("op", pair, i, i + 2))
            i += 2
            continue
        if c in "=<>+-*/(),.":
            toks.append(("op", c, i, i + 1))
            i += 1
            continue
        raise SyntaxError("unexpected character %r at offset %d" % (c, i))
    toks.append(("eof", None, n, n))
    return toks


# -------------------------------------------------------------------- parsing

class _Parser:
    def __init__(self, sql: str):
        self.sql = sql
        self.toks = _tokenize(sql)
        self.i = 0

    def peek(self, k: int = 0):
        idx = self.i + k
        if idx >= len(self.toks):
            idx = len(self.toks) - 1
        return self.toks[idx]

    def at_op(self, op: str) -> bool:
        t = self.peek()
        return t[0] == "op" and t[1] == op

    def at_kw(self, kw: str) -> bool:
        t = self.peek()
        return t[0] == "ident" and t[1].upper() == kw

    def eat_kw(self, kw: str) -> bool:
        if self.at_kw(kw):
            self.i += 1
            return True
        return False

    def expect_kw(self, kw: str) -> None:
        if not self.eat_kw(kw):
            raise SyntaxError("expected %s near %r" % (kw, self.peek()))

    def expect_op(self, op: str) -> None:
        if not self.at_op(op):
            raise SyntaxError("expected %r near %r" % (op, self.peek()))
        self.i += 1

    def _end(self) -> int:
        return self.toks[self.i - 1][3]

    # ---- whole query

    def parse(self) -> dict:
        self.expect_kw("SELECT")
        distinct = self.eat_kw("DISTINCT")
        items = self.parse_select_list()
        self.expect_kw("FROM")
        frm = self.parse_table_ref()
        joins = self.parse_joins()
        where = None
        if self.eat_kw("WHERE"):
            where = self.parse_expr()
        group = []
        if self.eat_kw("GROUP"):
            self.expect_kw("BY")
            group.append(self.parse_expr())
            while self.at_op(","):
                self.i += 1
                group.append(self.parse_expr())
        having = None
        if self.eat_kw("HAVING"):
            having = self.parse_expr()
        order = []
        if self.eat_kw("ORDER"):
            self.expect_kw("BY")
            order = self.parse_order_list()
        limit = None
        offset = 0
        if self.eat_kw("LIMIT"):
            limit = self.parse_count()
            if self.eat_kw("OFFSET"):
                offset = self.parse_count()
        t = self.peek()
        if t[0] != "eof":
            raise SyntaxError("unexpected token %r at offset %d" % (t[1], t[2]))
        return {
            "distinct": distinct, "items": items, "from": frm, "joins": joins,
            "where": where, "group": group, "having": having, "order": order,
            "limit": limit, "offset": offset,
        }

    def parse_count(self) -> int:
        t = self.peek()
        if t[0] != "num":
            raise SyntaxError("expected a number near %r" % (t,))
        self.i += 1
        v = t[1]
        if isinstance(v, float):
            if v != int(v):
                raise SyntaxError("LIMIT/OFFSET must be an integer")
            return int(v)
        return v

    def parse_select_list(self):
        items = []
        while True:
            if self.at_op("*"):
                self.i += 1
                items.append({"star": True, "expr": None, "alias": None})
            else:
                expr = self.parse_expr()
                alias = None
                if self.eat_kw("AS"):
                    t = self.peek()
                    if t[0] != "ident":
                        raise SyntaxError("expected an alias after AS near %r" % (t,))
                    self.i += 1
                    alias = t[1]
                else:
                    t = self.peek()
                    if t[0] == "ident" and t[1].upper() not in _STOP_WORDS:
                        alias = t[1]
                        self.i += 1
                items.append({"star": False, "expr": expr, "alias": alias})
            if self.at_op(","):
                self.i += 1
                continue
            break
        return items

    def parse_table_ref(self):
        t = self.peek()
        if t[0] != "ident":
            raise SyntaxError("expected a table name near %r" % (t,))
        self.i += 1
        table = t[1]
        alias = None
        if self.eat_kw("AS"):
            nt = self.peek()
            if nt[0] != "ident":
                raise SyntaxError("expected an alias after AS near %r" % (nt,))
            self.i += 1
            alias = nt[1]
        else:
            nt = self.peek()
            if nt[0] == "ident" and nt[1].upper() not in _STOP_WORDS:
                alias = nt[1]
                self.i += 1
        return {"table": table, "alias": alias}

    def parse_joins(self):
        joins = []
        while True:
            save = self.i
            is_left = False
            if self.at_kw("LEFT"):
                self.i += 1
                is_left = True
            if not self.at_kw("JOIN"):
                self.i = save
                break
            self.i += 1
            ref = self.parse_table_ref()
            self.expect_kw("ON")
            cond = self.parse_expr()
            joins.append({"left": is_left, "ref": ref, "cond": cond})
        return joins

    def parse_order_list(self):
        specs = []
        while True:
            expr = self.parse_expr()
            desc = False
            if self.at_kw("ASC"):
                self.i += 1
            elif self.at_kw("DESC"):
                self.i += 1
                desc = True
            specs.append({"expr": expr, "desc": desc})
            if self.at_op(","):
                self.i += 1
                continue
            break
        return specs

    # ---- expressions (lowest precedence first)

    def parse_expr(self):
        return self.parse_or()

    def parse_or(self):
        node = self.parse_and()
        while self.at_kw("OR"):
            self.i += 1
            right = self.parse_and()
            node = {"k": "or", "l": node, "r": right,
                    "start": node["start"], "end": right["end"]}
        return node

    def parse_and(self):
        node = self.parse_not()
        while self.at_kw("AND"):
            self.i += 1
            right = self.parse_not()
            node = {"k": "and", "l": node, "r": right,
                    "start": node["start"], "end": right["end"]}
        return node

    def parse_not(self):
        if self.at_kw("NOT"):
            st = self.peek()
            self.i += 1
            e = self.parse_not()
            return {"k": "un", "op": "NOT", "e": e,
                    "start": st[2], "end": self._end()}
        return self.parse_cmp()

    def parse_cmp(self):
        left = self.parse_add()
        while True:
            t = self.peek()
            if t[0] == "op" and t[1] in _COMP_OPS:
                self.i += 1
                right = self.parse_add()
                left = {"k": "cmp", "op": t[1], "l": left, "r": right,
                        "start": left["start"], "end": right["end"]}
                continue
            if self.at_kw("IS"):
                self.i += 1
                neg = self.eat_kw("NOT")
                self.expect_kw("NULL")
                left = {"k": "isnull", "not": neg, "e": left,
                        "start": left["start"], "end": self._end()}
                continue
            neg = False
            if self.at_kw("NOT"):
                nxt = self.peek(1)
                if nxt[0] == "ident" and nxt[1].upper() in ("IN", "LIKE"):
                    self.i += 1
                    neg = True
                else:
                    break
            if self.at_kw("IN"):
                self.i += 1
                self.expect_op("(")
                vals = [self.parse_expr()]
                while self.at_op(","):
                    self.i += 1
                    vals.append(self.parse_expr())
                self.expect_op(")")
                left = {"k": "in", "list": vals, "not": neg, "e": left,
                        "start": left["start"], "end": self._end()}
                continue
            if self.at_kw("LIKE"):
                self.i += 1
                pt = self.peek()
                if pt[0] != "str":
                    raise SyntaxError(
                        "LIKE requires a string literal pattern near %r" % (pt,))
                self.i += 1
                left = {"k": "like", "pat": pt[1], "not": neg, "e": left,
                        "start": left["start"], "end": pt[3]}
                continue
            break
        return left

    def parse_add(self):
        left = self.parse_mul()
        while self.at_op("+") or self.at_op("-"):
            op = self.peek()[1]
            self.i += 1
            right = self.parse_mul()
            left = {"k": "bin", "op": op, "l": left, "r": right,
                    "start": left["start"], "end": right["end"]}
        return left

    def parse_mul(self):
        left = self.parse_unary()
        while self.at_op("*") or self.at_op("/"):
            op = self.peek()[1]
            self.i += 1
            right = self.parse_unary()
            left = {"k": "bin", "op": op, "l": left, "r": right,
                    "start": left["start"], "end": right["end"]}
        return left

    def parse_unary(self):
        if self.at_op("-"):
            st = self.peek()
            self.i += 1
            e = self.parse_unary()
            return {"k": "un", "op": "-", "e": e,
                    "start": st[2], "end": self._end()}
        if self.at_op("+"):
            self.i += 1
            return self.parse_unary()
        return self.parse_primary()

    def parse_primary(self):
        t = self.peek()
        if t[0] == "num":
            self.i += 1
            return {"k": "lit", "v": t[1], "start": t[2], "end": t[3]}
        if t[0] == "str":
            self.i += 1
            return {"k": "lit", "v": t[1], "start": t[2], "end": t[3]}
        if t[0] == "ident":
            up = t[1].upper()
            if up == "NULL":
                self.i += 1
                return {"k": "lit", "v": None, "start": t[2], "end": t[3]}
            nxt = self.peek(1)
            if up in _AGG_FUNCS and nxt[0] == "op" and nxt[1] == "(":
                return self.parse_agg(t)
            if nxt[0] == "op" and nxt[1] == ".":
                self.i += 2
                c = self.peek()
                if c[0] != "ident":
                    raise SyntaxError("expected a column name after '.' near %r" % (c,))
                self.i += 1
                return {"k": "col", "table": t[1], "column": c[1],
                        "start": t[2], "end": c[3]}
            self.i += 1
            return {"k": "col", "table": None, "column": t[1],
                    "start": t[2], "end": t[3]}
        if t[0] == "op" and t[1] == "(":
            self.i += 1
            e = self.parse_expr()
            self.expect_op(")")
            return {"k": "paren", "e": e, "start": t[2], "end": self._end()}
        raise SyntaxError("unexpected token %r near offset %d" % (t[1], t[2]))

    def parse_agg(self, t):
        func = t[1].upper()
        self.i += 2  # function name and '('
        distinct = False
        arg = None
        if self.at_op("*"):
            self.i += 1
            if func != "COUNT":
                raise SyntaxError("%s(*) is not supported" % func)
        else:
            if self.eat_kw("DISTINCT"):
                distinct = True
            arg = self.parse_expr()
        self.expect_op(")")
        return {"k": "agg", "func": func, "arg": arg, "distinct": distinct,
                "start": t[2], "end": self._end()}


# ------------------------------------------------------------------ runtime

_LIKE_CACHE: dict[str, re.Pattern] = {}


def _like_regex(pattern: str) -> re.Pattern:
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


def _rank(v):
    if v is None:
        return 0
    if isinstance(v, bool) or isinstance(v, (int, float)):
        return 1
    if isinstance(v, str):
        return 2
    return 3


def _cmp3(a, b) -> int:
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if ra == 0:
        return 0
    if ra == 1:
        if a == b:
            return 0
        return -1 if a < b else 1
    if ra == 2:
        if a == b:
            return 0
        return -1 if a < b else 1
    sa, sb = repr(a), repr(b)
    if sa == sb:
        return 0
    return -1 if sa < sb else 1


def _hashable(v):
    if v is None:
        return ("n",)
    if isinstance(v, bool):
        return ("b", v)
    if isinstance(v, (int, float)):
        return ("m", float(v))
    if isinstance(v, str):
        return ("s", v)
    return ("o", repr(v))


def _truthy(v) -> bool:
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return len(v) > 0
    return True


def _norm3(v):
    if v is None:
        return None
    return bool(_truthy(v))


def _resolve(ctx, table, column):
    if ctx is None:
        return None
    if table is not None:
        if table not in ctx:
            raise KeyError("unknown table or alias: %r" % table)
        row = ctx[table]
        if row is None:          # unmatched LEFT JOIN row
            return None
        if column not in row:
            raise KeyError("unknown column: %s.%s" % (table, column))
        return row[column]
    for row in ctx.values():
        if row is not None and column in row:
            return row[column]
    raise KeyError("unknown column: %r" % column)


def _has_agg(node) -> bool:
    if node is None:
        return False
    if node.get("k") == "agg":
        return True
    for field in ("e", "l", "r"):
        sub = node.get(field)
        if sub is not None and _has_agg(sub):
            return True
    for sub in node.get("list") or ():
        if _has_agg(sub):
            return True
    return False


def _aggregate(node, group):
    func = node["func"]
    if node["arg"] is None:                       # COUNT(*)
        return len(group)
    vals = [_ev(node["arg"], ctx, group) for ctx in group]
    vals = [v for v in vals if v is not None]
    if func == "COUNT":
        if not node["distinct"]:
            return len(vals)
        seen = set()
        count = 0
        for v in vals:
            key = _hashable(v)
            if key not in seen:
                seen.add(key)
                count += 1
        return count
    if not vals:
        return None
    if func == "SUM":
        return sum(vals)
    if func == "AVG":
        return sum(vals) / len(vals)
    best = vals[0]
    for v in vals[1:]:
        c = _cmp3(v, best)
        if func == "MIN" and c < 0:
            best = v
        elif func == "MAX" and c > 0:
            best = v
    return best


def _ev(node, ctx, group):
    kind = node["k"]
    if kind == "lit":
        return node["v"]
    if kind == "col":
        return _resolve(ctx, node["table"], node["column"])
    if kind == "paren":
        return _ev(node["e"], ctx, group)
    if kind == "un":
        v = _ev(node["e"], ctx, group)
        if node["op"] == "NOT":
            return None if v is None else not _truthy(v)
        return None if v is None else -v
    if kind == "bin":
        op = node["op"]
        a = _ev(node["l"], ctx, group)
        b = _ev(node["r"], ctx, group)
        if a is None or b is None:
            return None
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if b == 0:
            return None
        return a / b
    if kind == "cmp":
        a = _ev(node["l"], ctx, group)
        b = _ev(node["r"], ctx, group)
        if a is None or b is None:
            return None
        op = node["op"]
        if op == "=":
            return a == b
        if op in ("!=", "<>"):
            return a != b
        c = _cmp3(a, b)
        if op == "<":
            return c < 0
        if op == "<=":
            return c <= 0
        if op == ">":
            return c > 0
        return c >= 0
    if kind == "isnull":
        v = _ev(node["e"], ctx, group)
        return (v is not None) if node["not"] else (v is None)
    if kind == "in":
        v = _ev(node["e"], ctx, group)
        items = [_ev(e, ctx, group) for e in node["list"]]
        if v is None:
            return None if any(i is None for i in items) else False
        found = False
        saw_null = False
        for i in items:
            if i is None:
                saw_null = True
            elif v == i:
                found = True
                break
        if found:
            return True
        return None if saw_null else False
    if kind == "like":
        v = _ev(node["e"], ctx, group)
        if v is None:
            return None
        s = v if isinstance(v, str) else str(v)
        matched = _like_regex(node["pat"]).fullmatch(s) is not None
        return (not matched) if node["not"] else matched
    if kind == "and":
        a = _norm3(_ev(node["l"], ctx, group))
        b = _norm3(_ev(node["r"], ctx, group))
        if a is False or b is False:
            return False
        if a is None or b is None:
            return None
        return True
    if kind == "or":
        a = _norm3(_ev(node["l"], ctx, group))
        b = _norm3(_ev(node["r"], ctx, group))
        if a is True or b is True:
            return True
        if a is None or b is None:
            return None
        return False
    if kind == "agg":
        return _aggregate(node, group)
    raise SyntaxError("cannot evaluate node %r" % (kind,))


def _item_key(item, sql: str):
    if item["alias"] is not None:
        return item["alias"]
    expr = item["expr"]
    if expr["k"] == "col":
        return expr["column"]
    return sql[expr["start"]:expr["end"]].strip()


def _order_value(spec_expr, res):
    node = spec_expr
    if node["k"] == "col" and node["table"] is None:
        row = res["row"]
        col = node["column"]
        if col in row:
            return row[col]
        lowered = col.lower()
        for key in row:
            if key.lower() == lowered:
                return row[key]
    return _ev(node, res["ctx"], res["group"])


def query(sql: str, tables: dict[str, list[dict]]) -> list[dict]:
    """Run a mini SELECT statement over ``tables`` and return the rows."""
    if not isinstance(sql, str):
        raise SyntaxError("SQL must be a string")
    if not isinstance(tables, dict):
        raise TypeError("tables must be a dict of table name -> list of rows")
    ast = _Parser(sql).parse()

    # ---- FROM / JOIN : build one context (alias -> row) per joined row
    first = ast["from"]
    fname = first["table"]
    if fname not in tables:
        raise KeyError("unknown table: %r" % fname)
    falias = first["alias"]
    rows = []
    for r in tables[fname]:
        ctx = {fname: r}
        if falias:
            ctx[falias] = r
        rows.append(ctx)

    for j in ast["joins"]:
        jref = j["ref"]
        jname = jref["table"]
        if jname not in tables:
            raise KeyError("unknown table: %r" % jname)
        jalias = jref["alias"]
        jrows = tables[jname]
        out = []
        for ctx in rows:
            matched = False
            for jr in jrows:
                nctx = dict(ctx)
                nctx[jname] = jr
                if jalias:
                    nctx[jalias] = jr
                if _truthy(_ev(j["cond"], nctx, [nctx])):
                    out.append(nctx)
                    matched = True
            if not matched and j["left"]:
                nctx = dict(ctx)
                nctx[jname] = None
                if jalias:
                    nctx[jalias] = None
                out.append(nctx)
        rows = out

    # ---- WHERE
    where = ast["where"]
    if where is not None:
        rows = [c for c in rows if _truthy(_ev(where, c, [c]))]

    # ---- grouping
    has_agg = any(not it["star"] and _has_agg(it["expr"]) for it in ast["items"])
    if not has_agg and ast["having"] is not None:
        has_agg = _has_agg(ast["having"])

    if ast["group"]:
        index: dict[tuple, list] = {}
        order_keys: list[tuple] = []
        for ctx in rows:
            key = tuple(_hashable(_ev(g, ctx, [ctx])) for g in ast["group"])
            if key not in index:
                index[key] = []
                order_keys.append(key)
            index[key].append(ctx)
        groups = [index[k] for k in order_keys]
    elif has_agg:
        groups = [rows]           # exactly one group, even when empty
    else:
        groups = [[c] for c in rows]

    # ---- HAVING + projection
    having = ast["having"]
    results = []
    for group in groups:
        ctx = group[0] if group else None
        if having is not None and not _truthy(_ev(having, ctx, group)):
            continue
        out = {}
        for item in ast["items"]:
            if item["star"]:
                if ctx:
                    for row in ctx.values():
                        if isinstance(row, dict):
                            for k, v in row.items():
                                out.setdefault(k, v)
                continue
            out[_item_key(item, sql)] = _ev(item["expr"], ctx, group)
        results.append({"row": out, "ctx": ctx, "group": group})

    # ---- DISTINCT
    if ast["distinct"]:
        seen = set()
        kept = []
        for res in results:
            key = tuple(_hashable(v) for v in res["row"].values())
            if key in seen:
                continue
            seen.add(key)
            kept.append(res)
        results = kept

    # ---- ORDER BY (stable; NULLs first ascending, last descending)
    if ast["order"]:
        specs = ast["order"]

        def _cmp(a, b) -> int:
            for sp in specs:
                c = _cmp3(_order_value(sp["expr"], a), _order_value(sp["expr"], b))
                if sp["desc"]:
                    c = -c
                if c:
                    return c
            return 0

        results.sort(key=cmp_to_key(_cmp))

    # ---- LIMIT / OFFSET
    if ast["offset"]:
        results = results[ast["offset"]:]
    if ast["limit"] is not None:
        results = results[:max(0, ast["limit"])]

    return [res["row"] for res in results]
