import re
from functools import cmp_to_key


# ----------------------------- lexer ---------------------------------------

_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_NUM_RE = re.compile(
    r"(?:(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?"
    r"|\d+(?:[eE][+-]?\d+)?)"
)


class _Token:
    __slots__ = ("kind", "value", "start", "end", "raw")

    def __init__(self, kind, value, start, end, raw):
        self.kind = kind
        self.value = value
        self.start = start
        self.end = end
        self.raw = raw


def _tokenize(sql):
    tokens = []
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
            value = []
            closed = False
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        value.append("'")
                        i += 2
                    else:
                        i += 1
                        closed = True
                        break
                else:
                    value.append(sql[i])
                    i += 1
            if not closed:
                raise SyntaxError("unterminated string literal")
            tokens.append(_Token("str", "".join(value), start, i, sql[start:i]))
            continue

        m = _NUM_RE.match(sql, i)
        if m and (c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit())):
            raw = m.group(0)
            i = m.end()
            if any(x in raw for x in ".eE"):
                value = float(raw)
            else:
                value = int(raw, 10)
            tokens.append(_Token("num", value, start, i, raw))
            continue

        m = _ID_RE.match(sql, i)
        if m:
            raw = m.group(0)
            i = m.end()
            tokens.append(_Token("id", raw, start, i, raw))
            continue

        op = None
        for candidate in ("!=", "<>", "<=", ">=", "==", "&&", "||"):
            if sql.startswith(candidate, i):
                op = candidate
                break
        if op is None and c in "()+-*/=,<>().;":
            op = c
            i += 1
        elif op is not None:
            i += len(op)
        if op is None:
            raise SyntaxError("unexpected character %r" % c)
        tokens.append(_Token("op", op, start, i, sql[start:i]))
    tokens.append(_Token("eof", None, n, n, ""))
    return tokens


# ----------------------------- expressions ---------------------------------

def _negate3(v):
    if v is None:
        return None
    if v is True:
        return False
    if v is False:
        return True
    return not bool(v)


def _logic_bool(v):
    if v is None or v is True or v is False:
        return v
    return bool(v)


def _compare(op, a, b):
    if a is None or b is None:
        return None
    if op in ("=", "=="):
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
    raise SyntaxError("unknown comparison operator")


def _arith(op, a, b):
    if a is None or b is None:
        return None
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        return a / b
    raise SyntaxError("unknown arithmetic operator")


def _like(value, pattern):
    if value is None or pattern is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    if not isinstance(pattern, str):
        pattern = str(pattern)
    pieces = []
    for c in pattern:
        if c == "%":
            pieces.append(".*")
        elif c == "_":
            pieces.append(".")
        else:
            pieces.append(re.escape(c))
    return re.match("".join(pieces) + r"\Z", value, re.DOTALL) is not None


def _contains_aggregate(node):
    if not isinstance(node, tuple):
        return False
    if node and node[0] == "agg":
        return True
    return any(_contains_aggregate(x) for x in node[1:] if isinstance(x, tuple))


def _node_children(node):
    for x in node[1:]:
        if isinstance(x, tuple):
            yield x
        elif isinstance(x, list):
            for y in x:
                if isinstance(y, tuple):
                    yield y


def _has_aggregate(node):
    if not isinstance(node, tuple):
        return False
    if node[0] == "agg":
        return True
    return any(_has_aggregate(x) for x in _node_children(node))


class _Source:
    __slots__ = ("alias", "table", "row")

    def __init__(self, alias, table, row):
        self.alias = alias
        self.table = table
        self.row = row


class _Row:
    __slots__ = ("sources", "values")

    def __init__(self, sources, values):
        self.sources = sources
        self.values = values

    @staticmethod
    def _same_name(a, b):
        return a == b or (isinstance(a, str) and isinstance(b, str)
                          and a.upper() == b.upper())

    def resolve(self, qualifier, column):
        if qualifier is not None:
            for source in reversed(self.sources):
                if (self._same_name(source.alias, qualifier)
                        or self._same_name(source.table, qualifier)):
                    if column in source.row:
                        return source.row[column]
                    raise KeyError(column)
            raise KeyError(qualifier)
        for source in reversed(self.sources):
            if column in source.row:
                return source.row[column]
        raise KeyError(column)


class _Context:
    __slots__ = ("row", "group", "output", "use_output")

    def __init__(self, row=None, group=None, output=None, use_output=False):
        self.row = row
        self.group = group
        self.output = output
        self.use_output = use_output


def _eval(node, ctx):
    kind = node[0]
    if kind == "const":
        return node[1]
    if kind == "col":
        _, qualifier, column = node
        if ctx.use_output and ctx.output is not None and qualifier is None:
            if column in ctx.output:
                return ctx.output[column]
        if ctx.row is None:
            raise KeyError(column)
        return ctx.row.resolve(qualifier, column)
    if kind == "unary":
        _, op, arg = node
        value = _eval(arg, ctx)
        if value is None:
            return None
        if op == "-":
            return -value
        if op == "+":
            return +value
        raise SyntaxError("unknown unary operator")
    if kind == "arith":
        _, op, left, right = node
        return _arith(op, _eval(left, ctx), _eval(right, ctx))
    if kind == "cmp":
        _, op, left, right = node
        return _compare(op, _eval(left, ctx), _eval(right, ctx))
    if kind == "not":
        return _negate3(_eval(node[1], ctx))
    if kind in ("and", "or"):
        _, _, left, right = node
        a = _logic_bool(_eval(left, ctx))
        b = _logic_bool(_eval(right, ctx))
        if kind == "and":
            if a is False or b is False:
                return False
            if a is None or b is None:
                return None
            return True
        if a is True or b is True:
            return True
        if a is None or b is None:
            return None
        return False
    if kind == "isnull":
        _, arg, negated = node
        result = _eval(arg, ctx) is None
        return (not result) if negated else result
    if kind == "in":
        _, arg, values, negated = node
        value = _eval(arg, ctx)
        unknown = False
        result = False
        if value is not None:
            for value_node in values:
                other = _eval(value_node, ctx)
                comparison = _compare("=", value, other)
                if comparison is True:
                    result = True
                    break
                if comparison is None:
                    unknown = True
            else:
                if unknown:
                    result = None
        else:
            # An empty IN list is false even for a NULL left-hand side.
            if values:
                result = None
        if negated:
            result = _negate3(result)
        return result
    if kind == "like":
        _, arg, pattern, negated = node
        value = _eval(arg, ctx)
        pat = _eval(pattern, ctx)
        result = _like(value, pat)
        if negated:
            result = _negate3(result)
        return result
    if kind == "agg":
        _, function, arg, distinct = node
        rows = ctx.group
        if rows is None:
            rows = [] if ctx.row is None else [ctx.row]
        if function == "COUNT" and arg is None:
            return len(rows)
        values = []
        for row in rows:
            value = _eval(arg, _Context(row=row))
            if value is not None:
                values.append(value)
        if distinct:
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
            values = unique
        if function == "COUNT":
            return len(values)
        if not values:
            return None
        if function == "SUM":
            return sum(values)
        if function == "AVG":
            return sum(values) / len(values)
        if function == "MIN":
            return min(values)
        if function == "MAX":
            return max(values)
        raise SyntaxError("unknown aggregate")
    raise SyntaxError("bad expression")


# ----------------------------- parser --------------------------------------

_CLASSIFICATION = {
    "SELECT", "DISTINCT", "FROM", "WHERE", "GROUP", "BY", "HAVING",
    "ORDER", "LIMIT", "OFFSET", "JOIN", "LEFT", "OUTER", "ON", "AS",
    "AND", "OR", "NOT", "NULL", "IS", "IN", "LIKE", "ASC", "DESC",
}


class _Parser:
    def __init__(self, sql, tables):
        self.sql = sql
        self.tables = tables
        self.tokens = _tokenize(sql)
        self.i = 0

    def peek(self, n=0):
        return self.tokens[min(self.i + n, len(self.tokens) - 1)]

    def advance(self):
        tok = self.peek()
        if tok.kind != "eof":
            self.i += 1
        return tok

    def at_op(self, op):
        tok = self.peek()
        return tok.kind == "op" and tok.value == op

    def match_op(self, op):
        if self.at_op(op):
            self.advance()
            return True
        return False

    def expect_op(self, op):
        if not self.match_op(op):
            raise SyntaxError("expected %r" % op)

    def at_kw(self, word, n=0):
        tok = self.peek(n)
        return tok.kind == "id" and tok.value.upper() == word

    def match_kw(self, word):
        if self.at_kw(word):
            self.advance()
            return True
        return False

    def expect_kw(self, word):
        if not self.match_kw(word):
            raise SyntaxError("expected %s" % word)

    def expect_id(self):
        tok = self.peek()
        if tok.kind != "id":
            raise SyntaxError("expected identifier")
        self.advance()
        return tok.value

    def parse_expression(self):
        return self.parse_or()

    def parse_or(self):
        node = self.parse_and()
        while self.match_kw("OR"):
            node = ("or", node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_not()
        while self.match_kw("AND") or self.match_op("&&"):
            node = ("and", node, self.parse_not())
        return node

    def parse_not(self):
        if self.match_kw("NOT"):
            return ("not", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self):
        left = self.parse_additive()
        tok = self.peek()
        if tok.kind == "op" and tok.value in (
                "=", "==", "!=", "<>", "<", "<=", ">", ">="):
            op = self.advance().value
            if op == "==":
                op = "="
            right = self.parse_additive()
            return ("cmp", op, left, right)
        if self.match_kw("IS"):
            negated = self.match_kw("NOT")
            self.expect_kw("NULL")
            return ("isnull", left, negated)
        negated = False
        if self.at_kw("NOT") and (self.at_kw("IN", 1)
                                  or self.at_kw("LIKE", 1)):
            self.advance()
            negated = True
        if self.match_kw("IN"):
            self.expect_op("(")
            values = []
            if not self.at_op(")"):
                while True:
                    values.append(self.parse_or())
                    if not self.match_op(","):
                        break
            self.expect_op(")")
            return ("in", left, values, negated)
        if self.match_kw("LIKE"):
            pattern = self.parse_additive()
            return ("like", left, pattern, negated)
        if negated:
            raise SyntaxError("expected IN or LIKE after NOT")
        return left

    def parse_additive(self):
        node = self.parse_multiplicative()
        while self.at_op("+") or self.at_op("-"):
            op = self.advance().value
            node = ("arith", op, node, self.parse_multiplicative())
        return node

    def parse_multiplicative(self):
        node = self.parse_unary()
        while self.at_op("*") or self.at_op("/"):
            op = self.advance().value
            node = ("arith", op, node, self.parse_unary())
        return node

    def parse_unary(self):
        if self.at_op("+") or self.at_op("-"):
            op = self.advance().value
            return ("unary", op, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        tok = self.peek()
        if tok.kind == "num":
            self.advance()
            return ("const", tok.value)
        if tok.kind == "str":
            self.advance()
            return ("const", tok.value)
        if self.match_kw("NULL"):
            return ("const", None)
        if self.match_kw("TRUE"):
            return ("const", True)
        if self.match_kw("FALSE"):
            return ("const", False)
        if self.match_op("("):
            node = self.parse_or()
            self.expect_op(")")
            return node
        if tok.kind == "id":
            name = self.advance().value
            upper = name.upper()
            if self.match_op("("):
                return self.parse_function(upper)
            if self.match_op("."):
                if self.match_op("*"):
                    return ("star", name)
                column = self.expect_id()
                return ("col", name, column)
            return ("col", None, name)
        raise SyntaxError("expected expression")
