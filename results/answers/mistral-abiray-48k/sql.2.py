import re


class _Token:
    __slots__ = ("kind", "text", "value", "start", "end")

    def __init__(self, kind, text, value, start, end):
        self.kind = kind
        self.text = text
        self.value = value
        self.start = start
        self.end = end


_RESERVED = {
    "SELECT", "DISTINCT", "FROM", "JOIN", "LEFT", "ON", "WHERE",
    "GROUP", "BY", "HAVING", "ORDER", "ASC", "DESC", "LIMIT", "OFFSET",
    "AS", "AND", "OR", "NOT", "IN", "IS", "LIKE", "NULL",
}
_AGGREGATES = {"COUNT", "SUM", "AVG", "MIN", "MAX"}


def _tokenize(sql):
    if not isinstance(sql, str):
        raise SyntaxError("SQL must be a string")
    tokens = []
    i = 0
    n = len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
            continue

        if c == "'":
            start = i
            i += 1
            chars = []
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        chars.append("'")
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    chars.append(sql[i])
                    i += 1
            if not closed:
                raise SyntaxError("unterminated string")
            text = sql[start:i]
            tokens.append(_Token("string", text, "".join(chars), start, i))
            continue

        if c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            start = i
            is_float = False
            if c == ".":
                is_float = True
                i += 1
                while i < n and sql[i].isdigit():
                    i += 1
            else:
                while i < n and sql[i].isdigit():
                    i += 1
                if i < n and sql[i] == ".":
                    is_float = True
                    i += 1
                    while i < n and sql[i].isdigit():
                        i += 1
            if i < n and sql[i] in "eE":
                is_float = True
                i += 1
                if i < n and sql[i] in "+-":
                    i += 1
                exp_start = i
                while i < n and sql[i].isdigit():
                    i += 1
                if i == exp_start:
                    raise SyntaxError("invalid number")
            text = sql[start:i]
            value = float(text) if is_float else int(text)
            tokens.append(_Token("number", text, value, start, i))
            continue

        if c.isalpha() or c == "_":
            start = i
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            text = sql[start:i]
            tokens.append(_Token("ident", text, text, start, i))
            continue

        two = sql[i:i + 2]
        if two in ("!=", "<>", "<=", ">="):
            tokens.append(_Token("op", two, two, i, i + 2))
            i += 2
            continue
        if c in "+-*/=<>(),.;":
            tokens.append(_Token("punct", c, c, i, i + 1))
            i += 1
            continue
        raise SyntaxError("invalid character in SQL")

    tokens.append(_Token("eof", "", None, n, n))
    return tokens


class _SelectItem:
    __slots__ = ("expr", "key", "alias", "star")

    def __init__(self, expr, key, alias, star=False):
        self.expr = expr
        self.key = key
        self.alias = alias
        self.star = star


class _TableSpec:
    __slots__ = ("name", "alias")

    def __init__(self, name, alias):
        self.name = name
        self.alias = alias


class _JoinSpec:
    __slots__ = ("left", "table", "cond")

    def __init__(self, left, table, cond):
        self.left = left
        self.table = table
        self.cond = cond


class _Query:
    __slots__ = (
        "distinct", "items", "from_table", "joins", "where", "group_by",
        "having", "order_by", "limit", "offset",
    )

    def __init__(self, distinct, items, from_table, joins, where, group_by,
                 having, order_by, limit, offset):
        self.distinct = distinct
        self.items = items
        self.from_table = from_table
        self.joins = joins
        self.where = where
        self.group_by = group_by
        self.having = having
        self.order_by = order_by
        self.limit = limit
        self.offset = offset


class _Parser:
    def __init__(self, sql):
        self.sql = sql
        self.tokens = _tokenize(sql)
        self.i = 0

    def _peek(self, offset=0):
        return self.tokens[min(self.i + offset, len(self.tokens) - 1)]

    def _is_kw(self, token, keyword):
        return token.kind == "ident" and token.text.upper() == keyword

    def _accept_kw(self, keyword):
        if self._is_kw(self._peek(), keyword):
            self.i += 1
            return True
        return False

    def _expect_kw(self, keyword):
        if not self._accept_kw(keyword):
            raise SyntaxError("expected " + keyword)

    def _accept_text(self, text):
        if self._peek().text == text:
            self.i += 1
            return True
        return False

    def _expect_text(self, text):
        if not self._accept_text(text):
            raise SyntaxError("expected " + text)

    def _expect_ident(self, allow_reserved=False):
        token = self._peek()
        if token.kind != "ident":
            raise SyntaxError("expected identifier")
        if not allow_reserved and token.text.upper() in _RESERVED:
            raise SyntaxError("expected identifier")
        self.i += 1
        return token

    def _parse_select_item(self):
        if self._accept_text("*"):
            return _SelectItem(None, None, None, True)

        first = self._peek()
        expr = self._parse_expr()
        last = self.tokens[self.i - 1]
        raw = self.sql[first.start:last.end].strip()

        key = expr[2] if expr[0] == "col" else raw
        alias = None
        if self._accept_kw("AS"):
            alias = self._expect_ident().text
            key = alias
        return _SelectItem(expr, key, alias)

    def _parse_table_ref(self):
        name = self._expect_ident(allow_reserved=True).text
        alias = None
        if self._accept_kw("AS"):
            alias = self._expect_ident().text
        else:
            token = self._peek()
            if token.kind == "ident" and token.text.upper() not in _RESERVED:
                alias = token.text
                self.i += 1
        return _TableSpec(name, alias)

    def _parse_function(self):
        name_token = self._expect_ident(allow_reserved=True)
        name = name_token.text.upper()
        if name not in _AGGREGATES:
            raise SyntaxError("unknown function")
        self._expect_text("(")

        if name == "COUNT" and self._accept_text("*"):
            self._expect_text(")")
            return ("func", name, None, False, True)

        distinct = self._accept_kw("DISTINCT")
        arg = self._parse_expr()
        self._expect_text(")")
        return ("func", name, arg, distinct, False)

    def _parse_primary(self):
        token = self._peek()

        if token.kind == "number":
            self.i += 1
            return ("lit", token.value)
        if token.kind == "string":
            self.i += 1
            return ("lit", token.value)
        if self._is_kw(token, "NULL"):
            self.i += 1
            return ("lit", None)

        if self._accept_text("("):
            expr = self._parse_expr()
            self._expect_text(")")
            return ("paren", expr)

        if token.kind == "ident":
            if self._peek(1).text == "(":
                return self._parse_function()
            if token.text.upper() in _RESERVED:
                raise SyntaxError("expected expression")
            self.i += 1
            if self._accept_text("."):
                column = self._expect_ident(allow_reserved=True).text
                return ("col", token.text, column)
            return ("col", None, token.text)

        raise SyntaxError("expected expression")

    def _parse_unary(self):
        if self._accept_text("+"):
            return ("unary", "+", self._parse_unary())
        if self._accept_text("-"):
            return ("unary", "-", self._parse_unary())
        return self._parse_primary()

    def _parse_mul(self):
        expr = self._parse_unary()
        while self._peek().text in ("*", "/"):
            op = self._peek().text
            self.i += 1
            expr = ("bin", op, expr, self._parse_unary())
        return expr

    def _parse_add(self):
        expr = self._parse_mul()
        while self._peek().text in ("+", "-"):
            op = self._peek().text
            self.i += 1
            expr = ("bin", op, expr, self._parse_mul())
        return expr

    def _parse_in_list(self):
        self._expect_text("(")
        values = []
        if self._accept_text(")"):
            return values
        while True:
            values.append(self._parse_expr())
            if self._accept_text(","):
                continue
            self._expect_text(")")
            return values

    def _parse_comparison(self):
        left = self._parse_add()
        token = self._peek()

        if token.text in ("=", "!=", "<>", "<", "<=", ">", ">="):
            self.i += 1
            return ("bin", token.text, left, self._parse_add())

        if self._accept_kw("IS"):
            negated = self._accept_kw("NOT")
            self._expect_kw("NULL")
            return ("isnull", left, negated)

        if self._accept_kw("IN"):
            return ("in", left, self._parse_in_list(), False)

        if self._accept_kw("LIKE"):
            return ("like", left, self._parse_add(), False)

        if self._is_kw(token, "NOT") and (
            self._is_kw(self._peek(1), "IN") or
            self._is_kw(self._peek(1), "LIKE")
        ):
            self.i += 1
            if self._accept_kw("IN"):
                return ("in", left, self._parse_in_list(), True)
            self._expect_kw("LIKE")
            return ("like", left, self._parse_add(), True)

        return left

    def _parse_not(self):
        if self._accept_kw("NOT"):
            return ("not", self._parse_not())
        return self._parse_comparison()

    def _parse_and(self):
        expr = self._parse_not()
        while self._accept_kw("AND"):
            expr = ("bin", "AND", expr, self._parse_not())
        return expr

    def _parse_expr(self):
        expr = self._parse_and()
        while self._accept_kw("OR"):
            expr = ("bin", "OR", expr, self._parse_and())
        return expr

    def _parse_nonnegative_int(self):
        token = self._peek()
        if token.kind != "number" or not isinstance(token.value, int) or token.value < 0:
            raise SyntaxError("expected nonnegative integer")
        self.i += 1
        return token.value

    def parse(self):
        self._expect_kw("SELECT")
        distinct = self._accept_kw("DISTINCT")

        items = []
        while True:
            items.append(self._parse_select_item())
            if not self._accept_text(","):
                break

        self._expect_kw("FROM")
        from_table = self._parse_table_ref()
        joins = []

        while True:
            left = False
            if self._accept_kw("LEFT"):
                left = True
                self._expect_kw("JOIN")
            elif not self._accept_kw("JOIN"):
                break
            table = self._parse_table_ref()
            self._expect_kw("ON")
            joins.append(_JoinSpec(left, table, self._parse_expr()))

        where = None
        if self._accept_kw("WHERE"):
            where = self._parse_expr()

        group_by = None
        if self._accept_kw("GROUP"):
            self._expect_kw("BY")
            group_by = []
            while True:
                group_by.append(self._parse_expr())
                if not self._accept_text(","):
                    break

        having = None
        if self._accept_kw("HAVING"):
            having = self._parse_expr()

        order_by = []
        if self._accept_kw("ORDER"):
            self._expect_kw("BY")
            while True:
                expr = self._parse_expr()
                direction = "ASC"
                if self._accept_kw("ASC"):
                    direction = "ASC"
                elif self._accept_kw("DESC"):
                    direction = "DESC"
                order_by.append((expr, direction))
                if not self._accept_text(","):
                    break

        limit = None
        offset = 0
        if self._accept_kw("LIMIT"):
            limit = self._parse_nonnegative_int()
            if self._accept_kw("OFFSET"):
                offset = self._parse_nonnegative_int()

        self._accept_text(";")
        if self._peek().kind != "eof":
            raise SyntaxError("unexpected trailing SQL")
        return _Query(distinct, items, from_table, joins, where, group_by,
                      having, order_by, limit, offset)


class _BoundTable:
    __slots__ = ("name", "alias", "qualifier", "rows", "columns")

    def __init__(self, spec, rows):
        self.name = spec.name
        self.alias = spec.alias
        self.qualifier = spec.alias if spec.alias is not None else spec.name
        self.rows = rows
        columns = []
        seen = set()
        for row in rows:
            for column in row:
                if column not in seen:
                    seen.add(column)
                    columns.append(column)
        self.columns = columns


def _bind_table(spec, tables):
    if spec.name not in tables:
        raise KeyError(spec.name)
    return _BoundTable(spec, list(tables[spec.name]))


def _schema_column(refs, qualifier, name):
    if qualifier is not None:
        matches = [ref for ref in refs if ref.qualifier == qualifier]
        if not matches:
            raise KeyError(qualifier)
        if len(matches) != 1:
            raise KeyError(name)
        ref = matches[0]
        if name not in ref.columns:
            raise KeyError(name)
        return ref

    matches = [ref for ref in refs if name in ref.columns]
    if not matches:
        raise KeyError(name)
    if len(matches) != 1:
        raise KeyError(name)
    return matches[0]


def _validate_expr(expr, refs, aliases=frozenset()):
    kind = expr[0]
    if kind in ("lit",):
        return
    if kind == "col":
        qualifier, name = expr[1], expr[2]
        if qualifier is None and name in aliases:
            return
        _schema_column(refs, qualifier, name)
        return
    if kind == "paren":
        _validate_expr(expr[1], refs, aliases)
        return
    if kind == "not":
        _validate_expr(expr[1], refs, aliases)
        return
    if kind == "unary":
        _validate_expr(expr[2], refs, aliases)
        return
    if kind == "bin":
        _validate_expr(expr[2], refs, aliases)
        _validate_expr(expr[3], refs, aliases)
        return
    if kind == "func":
        if not expr[4]:
            _validate_expr(expr[2], refs, aliases)
        return
    if kind == "isnull":
        _validate_expr(expr[1], refs, aliases)
        return
    if kind == "in":
        _validate_expr(expr[1], refs, aliases)
        for value in expr[2]:
            _validate_expr(value, refs, aliases)
        return
    if kind == "like":
        _validate_expr(expr[1], refs, aliases)
        _validate_expr(expr[2], refs, aliases)
        return
    raise SyntaxError("invalid expression")


def _has_aggregate(expr):
    kind = expr[0]
    if kind == "func":
        return True
    if kind in ("lit", "col"):
        return False
    if kind in ("paren", "not"):
        return _has_aggregate(expr[1])
    if kind == "unary":
        return _has_aggregate(expr[2])
    if kind == "bin":
        return _has_aggregate(expr[2]) or _has_aggregate(expr[3])
    if kind == "isnull":
        return _has_aggregate(expr[1])
    if kind == "in":
        return _has_aggregate(expr[1]) or any(
            _has_aggregate(value) for value in expr[2]
        )
    if kind == "like":
        return _has_aggregate(expr[1]) or _has_aggregate(expr[2])
    return False


def _truth(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return bool(value)


def _is_true(value):
    return _truth(value) is True


def _sql_not(value):
    value = _truth(value)
    return None if value is None else not value


def _sql_and(left, right):
    left = _truth(left)
    right = _truth(right)
    if left is False or right is False:
        return False
    if left is None or right is None:
        return None
    return True


def _sql_or(left, right):
    left = _truth(left)
    right = _truth(right)
    if left is True or right is True:
        return True
    if left is None or right is None:
        return None
    return False


def _unique(values):
    result = []
    for value in values:
        if not any(value == old for old in result):
            result.append(value)
    return result


def _like_match(value, pattern):
    if not isinstance(value, str):
        value = str(value)
    if not isinstance(pattern, str):
        pattern = str(pattern)
    parts = []
    for char in pattern:
        if char == "%":
            parts.append(".*")
        elif char == "_":
            parts.append(".")
        else:
            parts.append(re.escape(char))
    return re.fullmatch("".join(parts), value, flags=re.DOTALL) is not None


def _resolve_value(ctx, refs, qualifier, name, aliases):
    if qualifier is None and aliases and name in aliases:
        return aliases[name]

    ref = _schema_column(refs, qualifier, name)
    row = None
    for bound_ref, candidate_row in ctx:
        if bound_ref is ref:
            row = candidate_row
            break
    if row is None:
        return None
    return row.get(name)


def _eval_aggregate(expr, ctx, group_rows, refs, aliases):
    name, arg, distinct, star = expr[1], expr[2], expr[3], expr[4]
    if group_rows is None:
        group_rows = [ctx]

    if star:
        return len(group_rows)

    values = []
    for row_ctx in group_rows:
        value = _eval(arg, row_ctx, None, refs, aliases)
        if value is not None:
            values.append(value)

    if name == "COUNT":
        if distinct:
            return len(_unique(values))
        return len(values)

    if distinct:
        values = _unique(values)
    if not values:
        return None
    if name == "SUM":
        return sum(values)
    if name == "AVG":
        return sum(values) / len(values)
    if name == "MIN":
        return min(values)
    if name == "MAX":
        return max(values)
    raise SyntaxError("unknown aggregate")


def _eval(expr, ctx, group_rows, refs, aliases=None):
    if aliases is None:
        aliases = {}
    kind = expr[0]

    if kind == "lit":
        return expr[1]
    if kind == "col":
        return _resolve_value(ctx, refs, expr[1], expr[2], aliases)
    if kind == "paren":
        return _eval(expr[1], ctx, group_rows, refs, aliases)
    if kind == "not":
        return _sql_not(_eval(expr[1], ctx, group_rows, refs, aliases))
    if kind == "unary":
        value = _eval(expr[2], ctx, group_rows, refs, aliases)
        if value is None:
            return None
        return +value if expr[1] == "+" else -value
    if kind == "func":
        return _eval_aggregate(expr, ctx, group_rows, refs, aliases)

    if kind == "bin":
        op = expr[1]
        left = _eval(expr[2], ctx, group_rows, refs, aliases)
        right = _eval(expr[3], ctx, group_rows, refs, aliases)
        if op == "AND":
            return _sql_and(left, right)
        if op == "OR":
            return _sql_or(left, right)
        if left is None or right is None:
            return None
        if op == "=":
            return left == right
        if op in ("!=", "<>"):
            return left != right
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == ">":
            return left > right
        if op == ">=":
            return left >= right
        if op == "+":
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        if op == "/":
            return left / right
        raise SyntaxError("unknown operator")

    if kind == "isnull":
        value = _eval(expr[1], ctx, group_rows, refs, aliases)
        result = value is None
        return not result if expr[2] else result

    if kind == "in":
        left = _eval(expr[1], ctx, group_rows, refs, aliases)
        if left is None:
            result = None
        else:
            matched = False
            unknown = False
            for subexpr in expr[2]:
                value = _eval(subexpr, ctx, group_rows, refs, aliases)
                if value is None:
                    unknown = True
                elif left == value:
                    matched = True
                    break
            if matched:
                result = True
            elif unknown:
                result = None
            else:
                result = False
        return _sql_not(result) if expr[3] else result

    if kind == "like":
        left = _eval(expr[1], ctx, group_rows, refs, aliases)
        pattern = _eval(expr[2], ctx, group_rows, refs, aliases)
        if left is None or pattern is None:
            result = None
        else:
            result = _like_match(left, pattern)
        return _sql_not(result) if expr[3] else result

    raise SyntaxError("invalid expression")


def _row_for_ref(ctx, ref):
    for bound_ref, row in ctx:
        if bound_ref is ref:
            return row
    return None


def _make_candidate(items, refs, ctx, group_rows, order_by):
    output = {}
    distinct_values = []
    alias_values = {}

    for item in items:
        if item.star:
            for ref in refs:
                row = _row_for_ref(ctx, ref)
                for column in ref.columns:
                    value = None if row is None else row.get(column)
                    output[column] = value
                    distinct_values.append(value)
        else:
            value = _eval(item.expr, ctx, group_rows, refs)
            output[item.key] = value
            distinct_values.append(value)
            if item.alias is not None:
                alias_values[item.alias] = value

    order_values = [
        _eval(expr, ctx, group_rows, refs, alias_values)
        for expr, _ in order_by
    ]
    return output, tuple(order_values), tuple(distinct_values)


def _distinct_candidates(candidates):
    seen = []
    result = []
    for candidate in candidates:
        key = candidate[2]
        if not any(key == old for old in seen):
            seen.append(key)
            result.append(candidate)
    return result


def _sort_candidates(candidates, order_by):
    # Stable sorts from the last key to the first implement multi-key ordering.
    for index in range(len(order_by) - 1, -1, -1):
        direction = order_by[index][1]

        def sort_key(candidate, index=index):
            value = candidate[1][index]
            return (value is not None, value if value is not None else 0)

        candidates.sort(key=sort_key, reverse=(direction == "DESC"))


def query(sql: str, tables: dict[str, list[dict]]) -> list[dict]:
    parsed = _Parser(sql).parse()

    base = _bind_table(parsed.from_table, tables)
    joins = []
    refs = [base]
    for join in parsed.joins:
        ref = _bind_table(join.table, tables)
        joins.append((join.left, ref, join.cond))
        refs.append(ref)

    for item in parsed.items:
        if not item.star:
            _validate_expr(item.expr, refs)
    for _, _, condition in joins:
        _validate_expr(condition, refs)
    if parsed.where is not None:
        _validate_expr(parsed.where, refs)
    if parsed.group_by is not None:
        for expr in parsed.group_by:
            _validate_expr(expr, refs)
    if parsed.having is not None:
        _validate_expr(parsed.having, refs)

    output_aliases = {
        item.alias for item in parsed.items if item.alias is not None
    }
    for expr, _ in parsed.order_by:
        _validate_expr(expr, refs, output_aliases)

    contexts = [[(base, row)] for row in base.rows]
    for left, ref, condition in joins:
        next_contexts = []
        for ctx in contexts:
            matched = False
            for right_row in ref.rows:
                candidate_ctx = ctx + [(ref, right_row)]
                if _is_true(_eval(condition, candidate_ctx, None, refs)):
                    next_contexts.append(candidate_ctx)
                    matched = True
            if left and not matched:
                next_contexts.append(ctx + [(ref, None)])
        contexts = next_contexts

    if parsed.where is not None:
        contexts = [
            ctx for ctx in contexts
            if _is_true(_eval(parsed.where, ctx, None, refs))
        ]

    select_exprs = [
        item.expr for item in parsed.items if not item.star
    ]
    aggregate_exprs = list(select_exprs)
    if parsed.having is not None:
        aggregate_exprs.append(parsed.having)
    aggregate_exprs.extend(expr for expr, _ in parsed.order_by)
    aggregate_query = parsed.group_by is not None or any(
        _has_aggregate(expr) for expr in aggregate_exprs
    )

    empty_ctx = [(ref, None) for ref in refs]
    candidates = []

    if parsed.group_by is not None:
        groups = []
        for ctx in contexts:
            key = tuple(
                _eval(expr, ctx, None, refs) for expr in parsed.group_by
            )
            for old_key, rows in groups:
                if key == old_key:
                    rows.append(ctx)
                    break
            else:
                groups.append((key, [ctx]))

        for _, rows in groups:
            representative = rows[0]
            if parsed.having is not None and not _is_true(
                _eval(parsed.having, representative, rows, refs)
            ):
                continue
            candidates.append(_make_candidate(
                parsed.items, refs, representative, rows, parsed.order_by
            ))

    elif aggregate_query:
        rows = contexts
        representative = rows[0] if rows else empty_ctx
        if parsed.having is None or _is_true(
            _eval(parsed.having, representative, rows, refs)
        ):
            candidates.append(_make_candidate(
                parsed.items, refs, representative, rows, parsed.order_by
            ))

    else:
        for ctx in contexts:
            if parsed.having is not None and not _is_true(
                _eval(parsed.having, ctx, [ctx], refs)
            ):
                continue
            candidates.append(_make_candidate(
                parsed.items, refs, ctx, [ctx], parsed.order_by
            ))

    if parsed.distinct:
        candidates = _distinct_candidates(candidates)
    if parsed.order_by:
        _sort_candidates(candidates, parsed.order_by)

    if parsed.limit is not None:
        start = parsed.offset
        candidates = candidates[start:start + parsed.limit]

    return [candidate[0] for candidate in candidates]
