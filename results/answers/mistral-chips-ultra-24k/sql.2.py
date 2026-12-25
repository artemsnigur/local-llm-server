```python
import re
from functools import cmp_to_key


# ---------- tokens ----------

class _Tok:
    __slots__ = ("kind", "value", "start", "end", "raw")

    def __init__(self, kind, value, start, end, raw):
        self.kind = kind
        self.value = value
        self.start = start
        self.end = end
        self.raw = raw

    @property
    def upper(self):
        return self.value.upper() if self.kind == "id" else ""


def _tokenize(sql):
    toks = []
    i = 0
    n = len(sql)
    while i < n:
        if sql[i].isspace():
            i += 1
            continue
        start = i
        c = sql[i]

        if c == "'":
            i += 1
            out = []
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append("'")
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    out.append(sql[i])
                    i += 1
            if not closed:
                raise SyntaxError("unterminated string")
            toks.append(_Tok("str", "".join(out), start, i, sql[start:i]))
            continue

        # Numbers, including decimal and exponent notation.
        m = re.match(
            r"(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?",
            sql[i:],
        )
        if m:
            text = m.group(0)
            i += len(text)
            try:
                if any(x in text for x in ".eE"):
                    value = float(text)
                else:
                    value = int(text)
            except ValueError:
                raise SyntaxError("bad number")
            toks.append(_Tok("num", value, start, i, text))
            continue

        if c.isalpha() or c == "_":
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] in "_$"):
                i += 1
            text = sql[start:i]
            toks.append(_Tok("id", text, start, i, text))
            continue

        two = sql[i:i + 2]
        if two in ("<=", ">=", "!=", "<>"):
            i += 2
            toks.append(_Tok("sym", two, start, i, two))
            continue
        if c in "+-*/=<>(),.;":
            i += 1
            toks.append(_Tok("sym", c, start, i, c))
            continue
        raise SyntaxError("unexpected character %r" % c)

    toks.append(_Tok("eof", None, n, n, ""))
    return toks


# ---------- expression parser ----------

_CMP = {"=", "!=", "<>", "<", "<=", ">", ">="}


class _ExprParser:
    def __init__(self, toks, pos=0):
        self.toks = toks
        self.i = pos

    def peek(self, k=0):
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def accept(self, value):
        t = self.peek()
        if t.kind == "sym" and t.value == value:
            self.i += 1
            return True
        if t.kind == "id" and t.upper == value:
            self.i += 1
            return True
        return False

    def expect(self, value):
        if not self.accept(value):
            raise SyntaxError("expected %s" % value)

    def parse(self):
        return self.parse_or()

    # OR
    def parse_or(self):
        node = self.parse_and()
        while self.accept("OR"):
            node = ("or", node, self.parse_and())
        return node

    # AND
    def parse_and(self):
        node = self.parse_not()
        while self.accept("AND"):
            node = ("and", node, self.parse_not())
        return node

    # NOT
    def parse_not(self):
        if self.accept("NOT"):
            return ("not", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self):
        node = self.parse_add()
        while True:
            t = self.peek()
            if t.kind == "sym" and t.value in _CMP:
                self.i += 1
                op = t.value
                node = ("cmp", op, node, self.parse_add())
                continue

            if self.accept("IS"):
                negated = self.accept("NOT")
                if not self.accept("NULL"):
                    raise SyntaxError("expected NULL")
                node = ("isnull", node, negated)
                continue

            negated = False
            if t.kind == "id" and t.upper == "NOT" and self.peek(1).kind == "id" \
                    and self.peek(1).upper in ("IN", "LIKE"):
                self.i += 1
                negated = True
                t = self.peek()

            if t.kind == "id" and t.upper == "IN":
                self.i += 1
                values = self.parse_in_list()
                node = ("in", node, values, negated)
                continue

            if t.kind == "id" and t.upper == "LIKE":
                self.i += 1
                pattern = self.parse_add()
                node = ("like", node, pattern, negated)
                continue

            break
        return node

    def parse_in_list(self):
        self.expect("(")
        values = []
        if self.accept(")"):
            return values
        while True:
            values.append(self.parse_or())
            if self.accept(","):
                continue
            self.expect(")")
            return values

    # addition and subtraction
    def parse_add(self):
        node = self.parse_mul()
        while True:
            t = self.peek()
            if t.kind == "sym" and t.value in ("+", "-"):
                self.i += 1
                op = t.value
                node = ("bin", op, node, self.parse_mul())
            else:
                return node

    # multiplication and division
    def parse_mul(self):
        node = self.parse_unary()
        while True:
            t = self.peek()
            if t.kind == "sym" and t.value in ("*", "/"):
                self.i += 1
                op = t.value
                node = ("bin", op, node, self.parse_unary())
            else:
                return node

    def parse_unary(self):
        t = self.peek()
        if t.kind == "sym" and t.value in ("+", "-"):
            self.i += 1
            return ("unary", t.value, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        t = self.peek()
        if t.kind == "num":
            self.i += 1
            return ("lit", t.value)
        if t.kind == "str":
            self.i += 1
            return ("lit", t.value)

        if t.kind == "sym" and t.value == "(":
            self.i += 1
            node = self.parse_or()
            self.expect(")")
            # Keep parentheses as a node: a parenthesized column is still an
            # expression for purposes of the output column name.
            return ("paren", node)

        if t.kind != "id":
            raise SyntaxError("expected expression")

        word = t.upper
        if word == "NULL":
            self.i += 1
            return ("lit", None)
        if word in ("TRUE", "FALSE"):
            self.i += 1
            return ("lit", word == "TRUE")

        if word in ("COUNT", "SUM", "AVG", "MIN", "MAX") and \
                self.peek(1).kind == "sym" and self.peek(1).value == "(":
            self.i += 1                       # function name
            self.expect("(")
            name = word
            star = False
            distinct = False

            if name == "COUNT" and self.accept("*"):
                star = True
                self.expect(")")
                return ("func", name, None, False, True)

            if self.accept("DISTINCT"):
                distinct = True
            if self.accept(")"):
                raise SyntaxError("empty aggregate argument")
            arg = self.parse_or()
            self.expect(")")
            return ("func", name, arg, distinct, False)

        # A column, possibly qualified as alias.column.
        self.i += 1
        qualifier = None
        name = t.value
        if self.accept("."):
            if self.accept("*"):
                return ("star", t.value)
            name_tok = self.peek()
            if name_tok.kind != "id":
                raise SyntaxError("expected column name")
            self.i += 1
            qualifier = t.value
            name = name_tok.value
        return ("col", qualifier, name)


def _contains_aggregate(node):
    if isinstance(node, tuple):
        if node and node[0] == "func":
            return True
        return any(_contains_aggregate(x) for x in node[1:])
    if isinstance(node, list):
        return any(_contains_aggregate(x) for x in node)
    return False


# ---------- row contexts and expression evaluation ----------

class _Source:
    __slots__ = ("alias", "table", "row", "schema")

    def __init__(self, alias, table, row, schema):
        self.alias = alias
        self.table = table
        self.row = row
        self.schema = schema

    def has(self, name):
        if self.row is not None and name in self.row:
            return True
        return name in self.schema

    def get(self, name):
        if self.row is not None and name in self.row:
            return self.row[name]
        if name in self.schema:
            return None
        raise KeyError(name)


class _Ctx:
    __slots__ = ("sources",)

    def __init__(self, sources=()):
        self.sources = list(sources)

    def add(self, source):
        return _Ctx(self.sources + [source])


def _resolve_column(ctx, qualifier, name, output=None):
    # ORDER BY can refer to a select-list alias.  Qualified names never do.
    if qualifier is None and output is not None:
        if name in output:
            return output[name]
        # Aliases are identifiers; this fallback is useful for case-insensitive
        # keyword style without changing ordinary column lookup.
        for key in output:
            if isinstance(key, str) and key.upper() == name.upper():
                return output[key]

    if qualifier is not None:
        for src in ctx.sources:
            if src.alias == qualifier or src.table == qualifier:
                return src.get(name)
        raise KeyError(qualifier)

    for src in ctx.sources:
        if src.has(name):
            return src.get(name)
    raise KeyError(name)


def _truth(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def _sql_not(value):
    value = _truth(value)
    if value is None:
        return None
    return not value


def _freeze(value):
    """Hashable representation used for DISTINCT and COUNT(DISTINCT ...)."""
    if isinstance(value, dict):
        return ("dict", tuple(sorted(
            (k, _freeze(v)) for k, v in value.items()
        )))
    if isinstance(value, (list, tuple)):
        return ("seq", tuple(_freeze(v) for v in value))
    if isinstance(value, set):
        return ("set", tuple(sorted(_freeze(v) for v in value)))
    try:
        hash(value)
        return value
    except TypeError:
        return repr(value)


def _like_match(value, pattern):
    if value is None or pattern is None:
        return None
    if not isinstance(value, str) or not isinstance(pattern, str):
        return False
    parts = []
    for c in pattern:
        if c == "%":
            parts.append(".*")
        elif c == "_":
            parts.append(".")
        else:
            parts.append(re.escape(c))
    try:
        return re.fullmatch("".join(parts), value, re.DOTALL) is not None
    except re.error:
        return False


def _eval(node, ctx, group=None, output=None):
    kind = node[0]

    if kind == "lit":
        return node[1]
    if kind == "col":
        return _resolve_column(ctx, node[1], node[2], output)
    if kind == "paren":
        return _eval(node[1], ctx, group, output)
    if kind == "star":
        raise SyntaxError("star is not an expression here")

    if kind == "unary":
        value = _eval(node[2], ctx, group, output)
        if value is None:
            return None
        if node[1] == "-":
            return -value
        return +value

    if kind == "bin":
        # Logical operators have their own three-valued truth tables.
        if kind == "bin" and node[1] in ("AND", "OR"):
            pass
        left = _eval(node[2], ctx, group, output)
        right = _eval(node[3], ctx, group, output)
        if left is None or right is None:
            return None
        if node[1] == "+":
            return left + right
        if node[1] == "-":
            return left - right
        if node[1] == "*":
            return left * right
        if node[1] == "/":
            return left / right
        raise SyntaxError("unknown operator")

    if kind == "and":
        a = _truth(_eval(node[1], ctx, group, output))
        b = _truth(_eval(node[2], ctx, group, output))
        if a is False or b is False:
            return False
        if a is True and b is True:
            return True
        return None

    if kind == "or":
        a = _truth(_eval(node[1], ctx, group, output))
        b = _truth(_eval(node[2], ctx, group, output))
        if a is True or b is True:
            return True
        if a is False and b is False:
            return False
        return None

    if kind == "not":
        return _sql_not(_eval(node[1], ctx, group, output))

    if kind == "cmp":
        a = _eval(node[2], ctx, group, output)
        b = _eval(node[3], ctx, group, output)
        if a is None or b is None:
            return None
        op = node[1]
        try:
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
        except (TypeError, ValueError):
            return False
        raise SyntaxError("unknown comparison")

    if kind == "isnull":
        value = _eval(node[1], ctx, group, output)
        result = value is None
        return (not result) if node[2] else result

    if kind == "in":
        value = _eval(node[1], ctx, group, output)
        unknown = value is None
        found = False
        for item in node[2]:
            other = _eval(item, ctx, group, output)
            if value is None or other is None:
                unknown = True
            elif value == other:
                found = True
                break
        if found:
            result = True
        elif unknown:
            result = None
        else:
            result = False
        return _sql_not(result) if node[3] else result

    if kind == "like":
        value = _eval(node[1], ctx, group, output)
        pattern = _eval(node[2], ctx, group, output)
        result = _like_match(value, pattern)
        return _sql_not(result) if node[3] else result

    if kind == "func":
        name, arg, distinct, star = node[1], node[2], node[3], node[4]
        rows = group if group is not None else ([ctx] if ctx is not None else [])

        if name == "COUNT" and star:
            return len(rows)

        values = []
        for row_ctx in rows:
            value = _eval(arg, row_ctx)
            if value is not None:
                values.append(value)

        if name == "COUNT":
            if distinct:
                return len({_freeze(v) for v in values})
            return len(values)

        if not values:
            return None
        if name == "SUM":
            if distinct:
                values = list({_freeze(v): v for v in values}.values())
            return sum(values)
        if name == "AVG":
            if distinct:
                values = list({_freeze(v): v for v in values}.values())
            return sum(values) / len(values)
        if name == "MIN":
            if distinct:
                values = list({_freeze(v): v for v in values}.values())
            return min(values)
        if name == "MAX":
            if distinct:
                values = list({_freeze(v): v for v in values}.values())
            return max(values)
        raise SyntaxError("unknown aggregate")

    raise SyntaxError("bad expression")


# ---------- SELECT parser and executor ----------

_CLAUSE_WORDS = {
    "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "JOIN", "LEFT",
    "INNER", "OUTER", "ON", "ASC", "DESC", "OFFSET",
}


class _QueryParser:
    def __init__(self, sql, tables):
        self.sql = sql
        self.tables = tables
        self.toks = _tokenize(sql)
        self.i = 0

    def peek(self, k=0):
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def accept(self, value):
        t = self.peek()
        if t.kind == "sym" and t.value == value:
            self.i += 1
            return True
        if t.kind == "id" and t.upper == value:
            self.i += 1
            return True
        return False

    def expect(self, value):
        if not self.accept(value):
            raise SyntaxError("expected %s" % value)

    def expect_id(self):
        t = self.peek()
        if t.kind != "id":
            raise SyntaxError("expected identifier")
        self.i += 1
        return t

    def expression(self):
        p = _ExprParser(self.toks, self.i)
        node = p.parse()
        self.i = p.i
        return node

    def optional_alias(self):
        if self.accept("AS"):
            return self.expect_id().value
        t = self.peek()
        if t.kind == "id" and t.upper not in _CLAUSE_WORDS:
            self.i += 1
            return t.value
        return None

    def table_source(self, table, alias, row):
        try:
            rows = self.tables[table]
        except KeyError:
            raise KeyError(table)
        schema = set()
        for r in rows:
            schema.update(r.keys())
        return _Source(alias or table, table, row, schema), rows, schema

    def parse(self):
        self.expect("SELECT")
        distinct = self.accept("DISTINCT")

        items = []
        while True:
            t = self.peek()
            if t.kind == "eof":
                raise SyntaxError("empty select list")

            # A bare star is a select-list item, not an arithmetic expression.
            if t.kind == "sym" and t.value == "*":
                self.i += 1
                items.append({"star": None, "alias": None, "node": None})
            else:
                start_tok = t
                p = _ExprParser(self.toks, self.i)
                node = p.parse()
                self.i = p.i
                end_tok = self.peek()

                alias = None
                expression_end = end_tok.start
                if end_tok.kind == "id" and end_tok.upper == "AS":
                    self.i += 1
                    alias = self.expect_id().value
                    expression_end = end_tok.start
                elif end_tok.kind == "eof" or \
                        (end_tok.kind == "sym" and end_tok.value in (",", ";")) or \
                        (end_tok.kind == "id" and end_tok.upper == "FROM"):
                    expression_end = end_tok.start
                else:
                    # Let the following checks produce the syntax error.
                    expression_end = self.toks[self.i - 1].end if self.i else start_tok.start

                raw = self.sql[start_tok.start:expression_end].strip()
                if node[0] == "star":
                    items.append({"star": node[1], "alias": None, "node": None})
                else:
                    items.append({
                        "star": None,
                        "alias": alias,
                        "node": node,
                        "raw": raw,
                    })

            if self.accept(","):
                continue
            break

        if not items:
            raise SyntaxError("empty select list")
        self.expect("FROM")

        table_tok = self.expect_id()
        table = table_tok.value
        if table not in self.tables:
            raise KeyError(table)
        alias = self.optional_alias()
        base_source, base_rows, base_schema = self.table_source(
            table, alias, None
        )
        base_alias = alias or table

        joins = []
        while True:
            left = False
            if self.accept("LEFT"):
                left = True
                self.accept("OUTER")
                self.expect("JOIN")
            elif self.accept("INNER"):
                self.accept("OUTER")
                self.expect("JOIN")
            elif not self.accept("JOIN"):
                break

            u_tok = self.expect_id()
            u = u_tok.value
            if u not in self.tables:
                raise KeyError(u)
            u_alias = self.optional_alias()
            self.expect("ON")
            condition = self.expression()
            joins.append((left, u, u_alias or u, condition))

        where = None
        if self.accept("WHERE"):
            where = self.expression()

        group_exprs = None
        if self.accept("GROUP"):
            self.expect("BY")
            group_exprs = []
            while True:
                group_exprs.append(self.expression())
                if not self.accept(","):
                    break
            if not group_exprs:
                raise SyntaxError("empty GROUP BY")

        having = None
        if self.accept("HAVING"):
            having = self.expression()

        order_terms = []
        if self.accept("ORDER"):
            self.expect("BY")
            while True:
                expr = self.expression()
                descending = False
                if self.accept("DESC"):
                    descending = True
                else:
                    self.accept("ASC")
                order_terms.append((expr, descending))
                if not self.accept(","):
                    break

        limit = None
        offset = 0
        if self.accept("LIMIT"):
            limit = self.non_negative_integer("LIMIT")
            if self.accept("OFFSET"):
                offset = self.non_negative_integer("OFFSET")

        self.accept(";")
        if self.peek().kind != "eof":
            raise SyntaxError("unexpected input")

        # Determine output names before evaluating anything.
        for item in items:
            if item["star"] is not None or item.get("node") is None:
                continue
            node = item["node"]
            alias = item["alias"]
            if alias is not None:
                item["key"] = alias
            elif node[0] == "col":
                item["key"] = node[2]
            else:
                item["key"] = item["raw"]

        # Execute the FROM/JOIN part.
        contexts = []
        for row in base_rows:
            src = _Source(base_alias, table, row, base_schema)
            contexts.append(_Ctx([src]))

        for left, u, u_alias, condition in joins:
            # Reuse table_source to obtain the union schema, including for
            # LEFT JOIN rows which have no matching row.
            dummy, u_rows, u_schema = self.table_source(u, u_alias, None)
            new_contexts = []
            for ctx in contexts:
                matched = False
                for u_row in u_rows:
                    src = _Source(u_alias, u, u_row, u_schema)
                    joined = ctx.add(src)
                    if _truth(_eval(condition, joined)) is True:
                        new_contexts.append(joined)
                        matched = True
                if left and not matched:
                    src = _Source(u_alias, u, None, u_schema)
                    new_contexts.append(ctx.add(src))
            contexts = new_contexts

        if where is not None:
            contexts = [
                ctx for ctx in contexts
                if _truth(_eval(where, ctx)) is True
            ]

        aggregate_query = group_exprs is not None
        if not aggregate_query:
            for item in items:
                if item.get("node") is not None and \
                        _contains_aggregate(item["node"]):
                    aggregate_query = True
            if having is not None and _contains_aggregate(having):
                aggregate_query = True
            for expr, _ in order_terms:
                if _contains_aggregate(expr):
                    aggregate_query = True

        records = []

        if aggregate_query:
            if group_exprs is None:
                groups = [contexts]       # one group, even when empty
            else:
                groups = []
                seen = set()
                for ctx in contexts:
                    values = [_eval(e, ctx) for e in group_exprs]
                    key = _freeze(values)
                    if key in seen:
                        continue
                    seen.add(key)
                    groups.append([ctx])

            for rows in groups:
                first_ctx = rows[0] if rows else _Ctx()
                output = self.project(items, first_ctx, rows)
                if having is not None:
                    kept = _eval(having, first_ctx, rows, output)
                    if _truth(kept) is not True:
                        continue
                records.append([output, first_ctx, rows])
        else:
            for ctx in contexts:
                output = self.project(items, ctx, None)
                if having is not None:
                    kept = _eval(having, ctx, None, output)
                    if _truth(kept) is not True:
                        continue
                records.append([output, ctx, None])

        if distinct:
            unique = []
            seen = set()
            for rec in records:
                key = _freeze(rec[0])
                try:
                    already = key in seen
                except TypeError:
                    already = False
                if not already:
                    seen.add(key)
                    unique.append(rec)
            records = unique

        # Evaluate all ORDER BY keys before sorting.  Stable sorts are done in
        # reverse term order, so the first ORDER BY term is