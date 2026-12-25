```python
import re


class _Tok:
    __slots__ = ("kind", "value", "start", "end")

    def __init__(self, kind, value, start, end):
        self.kind = kind
        self.value = value
        self.start = start
        self.end = end


def _lex(sql):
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
            tokens.append(_Tok("string", "".join(chars), start, i))
            continue
        if c.isalpha() or c == "_":
            start = i
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            tokens.append(_Tok("word", sql[start:i], start, i))
            continue
        if c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            start = i
            if c == ".":
                i += 1
                while i < n and sql[i].isdigit():
                    i += 1
            else:
                while i < n and sql[i].isdigit():
                    i += 1
                if i < n and sql[i] == ".":
                    i += 1
                    while i < n and sql[i].isdigit():
                        i += 1
            if i < n and sql[i] in "eE":
                j = i + 1
                if j < n and sql[j] in "+-":
                    j += 1
                k = j
                while k < n and sql[k].isdigit():
                    k += 1
                if k > j:
                    i = k
            raw = sql[start:i]
            try:
                value = float(raw) if any(x in raw for x in ".eE") else int(raw)
            except ValueError:
                raise SyntaxError("invalid number")
            tokens.append(_Tok("number", value, start, i))
            continue
        two = sql[i:i + 2]
        if two in ("!=", "<>", "<=", ">="):
            tokens.append(_Tok("op", two, i, i + 2))
            i += 2
            continue
        if c in "+-*/=<>(),.;":
            tokens.append(_Tok("op", c, i, i + 1))
            i += 1
            continue
        raise SyntaxError("invalid character")
    return tokens


_RESERVED = {
    "SELECT", "FROM", "WHERE", "GROUP", "HAVING", "ORDER", "LIMIT",
    "OFFSET", "JOIN", "LEFT", "INNER", "ON", "BY", "ASC", "DESC",
    "AS", "DISTINCT", "AND", "OR", "NOT", "IS", "IN", "LIKE",
}
_ALIAS_STOP = _RESERVED | {"NULL"}
_FUNCTIONS = {"COUNT", "SUM", "AVG", "MIN", "MAX"}
_COMPARISONS = {"=", "!=", "<>", "<", "<=", ">", ">="}


class _Parser:
    def __init__(self, sql):
        self.sql = sql
        self.tokens = _lex(sql)
        self.i = 0

    def _peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def _is_word(self, word, offset=0):
        j = self.i + offset
        if j >= len(self.tokens):
            return False
        t = self.tokens[j]
        return t.kind == "word" and t.value.upper() == word

    def _match_word(self, word):
        if self._is_word(word):
            self.i += 1
            return True
        return False

    def _match_op(self, op):
        t = self._peek()
        if t is not None and t.kind == "op" and t.value == op:
            self.i += 1
            return True
        return False

    def _take(self):
        t = self._peek()
        if t is None:
            raise SyntaxError("unexpected end of input")
        self.i += 1
        return t

    def _expect_word(self, word):
        if not self._match_word(word):
            raise SyntaxError("expected " + word)
        return self.tokens[self.i - 1]

    def _expect_op(self, op):
        if not self._match_op(op):
            raise SyntaxError("expected " + op)

    def _expect_identifier(self):
        t = self._take()
        if t.kind != "word":
            raise SyntaxError("expected identifier")
        return t.value

    def parse(self):
        self._expect_word("SELECT")
        distinct = self._match_word("DISTINCT")
        items = []
        while True:
            if self._match_op("*"):
                items.append(("star", None, None, None))
            else:
                start = self._peek()
                if start is None:
                    raise SyntaxError("missing select item")
                expr = self.parse_expr()
                last = self.tokens[self.i - 1]
                raw = self.sql[start.start:last.end].strip()
                alias = None
                if self._match_word("AS"):
                    alias = self._expect_identifier()
                items.append(("expr", expr, raw, alias))
            if not self._match_op(","):
                break
        self._expect_word("FROM")
        base = self._parse_table_factor()
        joins = []
        while True:
            left = False
            inner = False
            if self._match_word("LEFT"):
                left = True
                self._expect_word("JOIN")
            elif self._match_word("INNER"):
                inner = True
                self._expect_word("JOIN")
            elif self._match_word("JOIN"):
                pass
            else:
                break
            table = self._parse_table_factor()
            self._expect_word("ON")
            cond = self.parse_expr()
            joins.append((left, inner, table, cond))
        where = None
        if self._match_word("WHERE"):
            where = self.parse_expr()
        group_by = None
        if self._match_word("GROUP"):
            self._expect_word("BY")
            group_by = [self.parse_expr()]
            while self._match_op(","):
                group_by.append(self.parse_expr())
        having = None
        if self._match_word("HAVING"):
            having = self.parse_expr()
        order_by = None
        if self._match_word("ORDER"):
            self._expect_word("BY")
            order_by = []
            while True:
                expr = self.parse_expr()
                direction = "ASC"
                if self._match_word("DESC"):
                    direction = "DESC"
                else:
                    self._match_word("ASC")
                order_by.append((expr, direction))
                if not self._match_op(","):
                    break
        limit = None
        offset = None
        if self._match_word("LIMIT"):
            limit = self._parse_integer()
            if self._match_word("OFFSET"):
                offset = self._parse_integer()
        if self._match_op(";"):
            pass
        if self.i != len(self.tokens):
            raise SyntaxError("unexpected input")
        return {
            "distinct": distinct, "items": items, "base": base,
            "joins": joins, "where": where, "group_by": group_by,
            "having": having, "order_by": order_by, "limit": limit,
            "offset": offset,
        }

    def _parse_table_factor(self):
        table = self._expect_identifier()
        alias = None
        if self._match_word("AS"):
            alias = self._expect_identifier()
        else:
            t = self._peek()
            if (t is not None and t.kind == "word"
                    and t.value.upper() not in _ALIAS_STOP):
                alias = self._take().value
        return table, alias

    def _parse_integer(self):
        sign = 1
        if self._match_op("-"):
            sign = -1
        else:
            self._match_op("+")
        t = self._take()
        if t.kind != "number" or not isinstance(t.value, int):
            raise SyntaxError("expected integer")
        value = sign * t.value
        if value < 0:
            raise SyntaxError("negative count")
        return value

    def parse_expr(self):
        return self.parse_or()

    def parse_or(self):
        left = self.parse_and()
        while self._match_word("OR"):
            left = ("binary", "OR", left, self.parse_and())
        return left

    def parse_and(self):
        left = self.parse_not()
        while self._match_word("AND"):
            left = ("binary", "AND", left, self.parse_not())
        return left

    def parse_not(self):
        if self._match_word("NOT"):
            return ("not", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self):
        left = self.parse_additive()
        t = self._peek()
        if t is not None and t.kind == "op" and t.value in _COMPARISONS:
            op = self._take().value
            return ("binary", op, left, self.parse_additive())
        if self._match_word("IS"):
            negated = self._match_word("NOT")
            self._expect_word("NULL")
            return ("isnull", left, negated)
        negated = False
        if self._is_word("NOT"):
            self._take()
            negated = True
            if self._match_word("IN"):
                return self._finish_in(left, negated)
            if self._match_word("LIKE"):
                return ("like", left, self.parse_additive(), True)
            raise SyntaxError("expected IN or LIKE")
        if self._match_word("IN"):
            return self._finish_in(left, False)
        if self._match_word("LIKE"):
            return ("like", left, self.parse_additive(), False)
        return left

    def _finish_in(self, left, negated):
        self._expect_op("(")
        values = [self.parse_expr()]
        while self._match_op(","):
            values.append(self.parse_expr())
        self._expect_op(")")
        return ("in", left, values, negated)

    def parse_additive(self):
        left = self.parse_multiplicative()
        while True:
            t = self._peek()
            if t is not None and t.kind == "op" and t.value in ("+", "-"):
                op = self._take().value
                left = ("binary", op, left, self.parse_multiplicative())
            else:
                return left

    def parse_multiplicative(self):
        left = self.parse_unary()
        while True:
            t = self._peek()
            if t is not None and t.kind == "op" and t.value in ("*", "/"):
                op = self._take().value
                left = ("binary", op, left, self.parse_unary())
            else:
                return left

    def parse_unary(self):
        t = self._peek()
        if t is not None and t.kind == "op" and t.value in ("+", "-"):
            op = self._take().value
            return ("unary", op, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        t = self._take()
        if t.kind == "number" or t.kind == "string":
            return ("lit", t.value)
        if t.kind == "op" and t.value == "(":
            expr = self.parse_expr()
            self._expect_op(")")
            return expr
        if t.kind != "word":
            raise SyntaxError("expected expression")
        word = t.value
        upper = word.upper()
        if upper == "NULL":
            return ("lit", None)
        if self._match_op("("):
            if upper not in _FUNCTIONS:
                raise SyntaxError("unknown function")
            if upper == "COUNT" and self._match_op("*"):
                self._expect_op(")")
                return ("func", upper, None, False, True)
            distinct = self._match_word("DISTINCT")
            arg = self.parse_expr()
            self._expect_op(")")
            return ("func", upper, arg, distinct, False)
        if upper in _RESERVED:
            raise SyntaxError("unexpected keyword")
        if self._match_op("."):
            column = self._expect_identifier()
            return ("col", word, column)
        return ("col", None, word)


class _Row:
    __slots__ = ("entries", "_qualified", "_unqualified")

    def __init__(self, entries):
        self.entries = entries
        self._qualified = {}
        self._unqualified = {}
        for qualifier, column, value in entries:
            self._qualified[(qualifier, column)] = value
            self._unqualified.setdefault(column, []).append(value)

    def get(self, qualifier, column):
        if qualifier is not None:
            key = (qualifier, column)
            if key not in self._qualified:
                raise KeyError(qualifier + "." + column)
            return self._qualified[key]
        values = self._unqualified.get(column)
        if not values:
            raise KeyError(column)
        if len(values) > 1:
            raise KeyError("ambiguous column " + column)
        return values[0]


class _Result:
    __slots__ = ("data", "row", "group")

    def __init__(self, data, row, group):
        self.data = data
        self.row = row
        self.group = group


def _walk(node):
    yield node
    kind = node[0]
    if kind in ("unary", "not"):
        yield from _walk(node[2] if kind == "unary" else node[1])
    elif kind == "binary":
        yield from _walk(node[2])
        yield from _walk(node[3])
    elif kind == "isnull":
        yield from _walk(node[1])
    elif kind == "in":
        yield from _walk(node[1])
        for child in node[2]:
            yield from _walk(child)
    elif kind == "like":
        yield from _walk(node[1])
        yield from _walk(node[2])
    elif kind == "func" and not node[4]:
        yield from _walk(node[2])


def _contains_aggregate(node):
    return any(part[0] == "func" for part in _walk(node))


def _validate(node, schemas, allowed_aliases=frozenset()):
    for part in _walk(node):
        if part[0] != "col":
            continue
        _, qualifier, column = part
        if qualifier is None and column in allowed_aliases:
            continue
        if qualifier is None:
            found = any(column in columns for _, columns in schemas)
            if not found:
                raise KeyError(column)
        else:
            found = any(q == qualifier and column in columns
                        for q, columns in schemas)
            if not found:
                raise KeyError(qualifier + "." + column)


def _table_columns(rows):
    columns = []
    seen = set()
    for row in rows:
        for column in row:
            if column not in seen:
                seen.add(column)
                columns.append(column)
    return columns


def _table_info(tables, factor):
    table, alias = factor
    if table not in tables:
        raise KeyError(table)
    rows = tables[table]
    columns = _table_columns(rows)
    qualifier = alias if alias is not None else table
    return table, qualifier, columns, rows


def _make_rows(info):
    _, qualifier, columns, source = info
    result = []
    for source_row in source:
        entries = [(qualifier, c, source_row.get(c)) for c in columns]
        result.append(_Row(entries))
    return result


def _truth(value):
    if value is None:
        return None
    return bool(value)


def _like(value, pattern):
    value = str(value)
    pattern = str(pattern)
    pieces = []
    for char in pattern:
        if char == "%":
            pieces.append(".*")
        elif char == "_":
            pieces.append(".")
        else:
            pieces.append(re.escape(char))
    return re.fullmatch("".join(pieces), value, flags=re.DOTALL) is not None


def _distinct_values(values):
    unique = []
    for value in values:
        found = False
        for old in unique:
            try:
                if value == old:
                    found = True
                    break
            except Exception:
                if value is old:
                    found = True
                    break
        if not found:
            unique.append(value)
    return unique


def _eval(node, row, group, aliases=None):
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "col":
        _, qualifier, column = node
        if (aliases is not None and qualifier is None
                and column in aliases):
            return aliases[column]
        return row.get(qualifier, column)
    if kind == "unary":
        value = _eval(node[2], row, group, aliases)
        if value is None:
            return None
        return value if node[1] == "+" else -value
    if kind == "not":
        value = _truth(_eval(node[1], row, group, aliases))
        return None if value is None else not value
    if kind == "binary":
        op = node[1]
        left = _eval(node[2], row, group, aliases)
        right = _eval(node[3], row, group, aliases)
        if op in ("AND", "OR"):
            left = _truth(left)
            right = _truth(right)
            if op == "AND":
                if left is False or right is False:
                    return False
                if left is None or right is None:
                    return None
                return True
            if left is True or right is True:
                return True
            if left is None or right is None:
                return None
            return False
        if left is None or right is None:
            return None
        if op == "+":
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        if op == "/":
            return left / right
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
        raise SyntaxError("unknown operator")
    if kind == "isnull":
        value = _eval(node[1], row, group, aliases)
        result = value is None
        return not result if node[2] else result
    if kind == "in":
        value = _eval(node[1], row, group, aliases)
        if value is None:
            return None
        found = False
        has_null = False
        for child in node[2]:
            other = _eval(child, row, group, aliases)
            if other is None:
                has_null = True
            elif value == other:
                found = True
                break
        if found:
            return not node[3]
        if has_null:
            return None
        return node[3]
    if kind == "like":
        left = _eval(node[1], row, group, aliases)
        right = _eval(node[2], row, group, aliases)
        if left is None or right is None:
            return None
        result = _like(left, right)
        return not result if node[3] else result
    if kind == "func":
        if group is None:
            raise SyntaxError("aggregate outside aggregate query")
        name, arg, distinct, star = node[1], node[2], node[3], node[4]
        if star:
            return len(group)
        values = []
        for source_row in group:
            value = _eval(arg, source_row, None, aliases)
            if value is not None:
                values.append(value)
        if name == "COUNT":
            if distinct:
                return len(_distinct_values(values))
            return len(values)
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
    raise SyntaxError("invalid expression")


def _same_keys(left, right):
    if len(left) != len(right):
        return False
    for a, b in zip(left, right):
        try:
            if a != b:
                return False
        except Exception:
            if a is not b:
                return False
    return True


def _same_data(left, right):
    if left.keys() != right.keys():
        return False
    for key in left:
        try:
            if left[key] != right[key]:
                return False
        except Exception:
            if left[key] is not right[key]:
                return False
    return True


def _compare_values(a, b, direction):
    if a is None and b is None:
        return 0
    if a is None:
        return -1 if direction == "ASC" else 1
    if b is None:
        return 1 if direction == "ASC" else -1
    try:
        if a < b:
            result = -1
        elif a > b:
            result = 1
        else:
            result = 0
    except TypeError:
        sa, sb = str(a), str(b)
        result = -1 if sa < sb else (1 if sa > sb else 0)
    return -result if direction == "DESC" else result


def _sort_results(results, order_by):
    if not order_by:
        return results
    from functools import cmp_to_key
    for expr, direction in reversed(order_by):
        values = [
            _eval(expr, result.row, result.group, result.data)
            for result in results
        ]
        def compare(i, j):
            return _compare_values(values[i], values[j], direction)
        # Stable sorting by index requires values attached to the records;
        # decorate and then restore the records.
        decorated = list(zip(results, values))
        decorated.sort(key=cmp_to_key(
            lambda a, b: _compare_values(a[1], b[1], direction)
        ))
        results = [item[0] for item in decorated]
    return results


def query(sql: str, tables: dict[str, list[dict]]) -> list[dict]:
    parsed = _Parser(sql).parse()
    factors = [parsed["base"]] + [join[2] for join in parsed["joins"]]
    infos = [_table_info(tables, factor) for factor in factors]
    schemas = [(info[1], info[2]) for info in infos]

    aliases = {}
    select_exprs = []
    for item in parsed["items"]:
        if item[0] == "expr":
            _, expr, _, alias = item
            select_exprs.append(expr)
            _validate(expr, schemas)
            if alias is not None:
                aliases[alias] = None
    if parsed["where"] is not None:
        _validate(parsed["where"], schemas)
    for join in parsed["joins"]:
        # ON expressions are checked against all joined tables; evaluation also
        # checks that a reference is available at that join's stage.
        _validate(join[3], schemas)
    if parsed["group_by"] is not None:
        for expr in parsed["group_by"]:
            _validate(expr, schemas)
            if _contains_aggregate(expr):
                raise SyntaxError("aggregate in GROUP BY")
    if parsed["having"] is not None:
        _validate(parsed["having"], schemas)
    allowed_order_aliases = frozenset(aliases)
    if parsed["order_by"] is not None:
        for expr, _ in parsed["order_by"]:
            _validate(expr, schemas, allowed_order_aliases)

    rows = _make_rows(infos[0])
    for index, join in enumerate(parsed["joins"], start=1):
        left_join, _, factor, condition = join
        right_info = infos[index]
        right_rows = _make_rows(right_info)
        _, right_qualifier, right_columns, _ = right_info
        null_entries = [(right_qualifier, c, None) for c in right_columns]
        joined = []
        for left_row in rows:
            matched = False
            for right_row in right_rows:
                combined = _Row(left_row.entries + right_row.entries)
                if _eval(condition, combined, None) is True:
                    joined.append(combined)
                    matched = True
            if left_join and not matched:
                joined.append(_Row(left_row.entries + null_entries))
        rows = joined

    if parsed["where"] is not None:
        rows = [row for row in rows
                if _eval(parsed["where"], row, None) is True]

    group_by = parsed["group_by"]
    having = parsed["having"]
    order_by = parsed["order_by"]
    aggregate_query = False
    if group_by is None:
        aggregate_query = any(_contains_aggregate(expr) for expr in select_exprs)
        if having is not None and _contains_aggregate(having):
            aggregate_query = True
        if order_by is not None and any(_contains_aggregate(expr)
                                       for expr, _ in order_by):
            aggregate_query = True

    contexts = []
    if group_by is not None:
        groups = []
        for row in rows:
            keys = [_eval(expr, row, None) for expr in group_by]
            found = None
            for group in groups:
                if _same_keys(keys, group[0]):
                    found = group
                    break
            if found is None:
                found = (keys, [])
                groups.append(found)
            found[1].append(row)
        for _, group_rows in groups:
            first = group_rows[0]
            if having is not None and _eval(having, first, group_rows) is not True:
                continue
            contexts.append((first, group_rows))
    elif aggregate_query:
        group_rows = rows
        if rows:
            first = rows[0]
        else:
            entries = []
            for _, qualifier, columns in schemas:
                entries.extend((qualifier, c, None) for c in columns)
            first = _Row(entries)
        if having is None or _eval(having, first, group_rows) is True:
            contexts.append((first, group_rows))
    else:
        for row in rows:
            if having is None or _eval(having,