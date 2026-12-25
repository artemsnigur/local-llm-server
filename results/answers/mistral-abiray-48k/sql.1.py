from dataclasses import dataclass
from functools import cmp_to_key
from typing import Any, Optional


_UNKNOWN = object()
_AGGREGATES = {"COUNT", "SUM", "AVG", "MIN", "MAX"}
_COMPARISONS = {"=", "!=", "<>", "<", "<=", ">", ">="}
_TABLE_ALIAS_STOP = {
    "SELECT", "DISTINCT", "FROM", "WHERE", "GROUP", "BY", "HAVING",
    "ORDER", "LIMIT", "OFFSET", "LEFT", "JOIN", "ON", "ASC", "DESC",
    "AND", "OR", "NOT", "IS", "IN", "LIKE", "NULL",
}


@dataclass
class _Token:
    kind: str
    text: str
    value: Any
    start: int
    end: int


@dataclass
class _Column:
    qualifier: Optional[str]
    name: str


@dataclass
class _Literal:
    value: Any


@dataclass
class _Unary:
    op: str
    expr: Any


@dataclass
class _Binary:
    op: str
    left: Any
    right: Any


@dataclass
class _Aggregate:
    func: str
    arg: Any
    distinct: bool
    star: bool


@dataclass
class _IsNull:
    expr: Any
    negated: bool


@dataclass
class _In:
    expr: Any
    values: list
    negated: bool


@dataclass
class _Like:
    left: Any
    right: Any
    negated: bool


@dataclass
class _SelectItem:
    expr: Any
    alias: Optional[str]
    text: str
    star: bool


@dataclass
class _OrderItem:
    expr: Any
    desc: bool


@dataclass
class _TableRef:
    name: str
    alias: str


@dataclass
class _JoinSpec:
    ref: _TableRef
    cond: Any
    left: bool


@dataclass
class _ParsedQuery:
    distinct: bool
    items: list
    base: _TableRef
    joins: list
    where: Any
    group_by: Optional[list]
    having: Any
    order_by: list
    limit: Optional[int]
    offset: int


@dataclass
class _Source:
    alias: str
    table: str
    schema: dict


def _lex(sql: str) -> list:
    tokens = []
    i = 0
    n = len(sql)
    while i < n:
        if sql[i].isspace():
            i += 1
            continue
        start = i
        ch = sql[i]

        if ch == "'":
            i += 1
            chars = []
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        chars.append("'")
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    chars.append(sql[i])
                    i += 1
            else:
                raise SyntaxError("unterminated string literal")
            tokens.append(_Token("STRING", sql[start:i], "".join(chars), start, i))
            continue

        if ch.isdigit() or (ch == "." and i + 1 < n and sql[i + 1].isdigit()):
            is_float = False
            if ch == ".":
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
                j = i + 1
                if j < n and sql[j] in "+-":
                    j += 1
                k = j
                while k < n and sql[k].isdigit():
                    k += 1
                if k == j:
                    raise SyntaxError("invalid numeric literal")
                i = k
                is_float = True
            text = sql[start:i]
            value = float(text) if is_float else int(text)
            tokens.append(_Token("NUMBER", text, value, start, i))
            continue

        if ch.isalpha() or ch == "_":
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            text = sql[start:i]
            tokens.append(_Token("NAME", text, text, start, i))
            continue

        two = sql[i:i + 2]
        if two in ("!=", "<>", "<=", ">="):
            i += 2
            tokens.append(_Token("OP", two, two, start, i))
            continue
        if ch in "=,<>+-*/(),.;":
            i += 1
            kind = "OP" if ch in "=<>+-*/" else "PUNCT"
            tokens.append(_Token(kind, ch, ch, start, i))
            continue
        raise SyntaxError("invalid character in SQL")
    return tokens


class _Parser:
    def __init__(self, sql: str):
        self.sql = sql
        self.tokens = _lex(sql)
        self.i = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def peek_kw(self, word: str) -> bool:
        t = self.peek()
        return t is not None and t.kind == "NAME" and t.text.upper() == word

    def match_kw(self, word: str) -> bool:
        if self.peek_kw(word):
            self.i += 1
            return True
        return False

    def expect_kw(self, word: str):
        if not self.match_kw(word):
            raise SyntaxError("expected " + word)

    def match_text(self, text: str) -> bool:
        t = self.peek()
        if t is not None and t.text == text:
            self.i += 1
            return True
        return False

    def expect_text(self, text: str):
        if not self.match_text(text):
            raise SyntaxError("expected " + text)

    def expect_name(self) -> _Token:
        t = self.peek()
        if t is None or t.kind != "NAME":
            raise SyntaxError("expected identifier")
        self.i += 1
        return t

    def parse(self) -> _ParsedQuery:
        self.expect_kw("SELECT")
        distinct = self.match_kw("DISTINCT")
        items = []
        while True:
            if self.match_text("*"):
                items.append(_SelectItem(None, None, "*", True))
            else:
                t = self.peek()
                if t is None:
                    raise SyntaxError("missing select expression")
                start = t.start
                expr = self.parse_expr()
                end = self.tokens[self.i - 1].end
                text = self.sql[start:end].strip()
                alias = None
                if self.match_kw("AS"):
                    alias = self.expect_name().text
                items.append(_SelectItem(expr, alias, text, False))
            if not self.match_text(","):
                break

        self.expect_kw("FROM")
        base = self.parse_table_ref()
        joins = []
        while self.peek_kw("LEFT") or self.peek_kw("JOIN"):
            left = False
            if self.match_kw("LEFT"):
                left = True
                self.expect_kw("JOIN")
            else:
                self.expect_kw("JOIN")
            ref = self.parse_table_ref()
            self.expect_kw("ON")
            cond = self.parse_expr()
            joins.append(_JoinSpec(ref, cond, left))

        where = None
        if self.match_kw("WHERE"):
            where = self.parse_expr()

        group_by = None
        if self.match_kw("GROUP"):
            self.expect_kw("BY")
            group_by = []
            while True:
                group_by.append(self.parse_expr())
                if not self.match_text(","):
                    break

        having = None
        if self.match_kw("HAVING"):
            having = self.parse_expr()

        order_by = []
        if self.match_kw("ORDER"):
            self.expect_kw("BY")
            while True:
                expr = self.parse_expr()
                desc = False
                if self.match_kw("DESC"):
                    desc = True
                elif self.match_kw("ASC"):
                    pass
                order_by.append(_OrderItem(expr, desc))
                if not self.match_text(","):
                    break

        limit = None
        offset = 0
        if self.match_kw("LIMIT"):
            limit = self.parse_nonnegative_int()
            if self.match_kw("OFFSET"):
                offset = self.parse_nonnegative_int()

        self.match_text(";")
        if self.i != len(self.tokens):
            raise SyntaxError("unexpected trailing SQL")
        return _ParsedQuery(
            distinct, items, base, joins, where, group_by, having,
            order_by, limit, offset
        )

    def parse_table_ref(self) -> _TableRef:
        name = self.expect_name().text
        alias = name
        if self.match_kw("AS"):
            alias = self.expect_name().text
        else:
            t = self.peek()
            if (t is not None and t.kind == "NAME"
                    and t.text.upper() not in _TABLE_ALIAS_STOP):
                alias = self.expect_name().text
        return _TableRef(name, alias)

    def parse_nonnegative_int(self) -> int:
        t = self.peek()
        if (t is None or t.kind != "NUMBER"
                or not isinstance(t.value, int) or t.value < 0):
            raise SyntaxError("expected nonnegative integer")
        self.i += 1
        return t.value

    def parse_expr(self):
        return self.parse_or()

    def parse_or(self):
        node = self.parse_and()
        while self.match_kw("OR"):
            node = _Binary("OR", node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_not()
        while self.match_kw("AND"):
            node = _Binary("AND", node, self.parse_not())
        return node

    def parse_not(self):
        if self.match_kw("NOT"):
            return _Unary("NOT", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self):
        left = self.parse_add()

        if self.match_kw("IS"):
            negated = self.match_kw("NOT")
            self.expect_kw("NULL")
            return _IsNull(left, negated)

        negated = False
        if self.match_kw("NOT"):
            negated = True
            if self.match_kw("IN"):
                return self.parse_in(left, True)
            if self.match_kw("LIKE"):
                return _Like(left, self.parse_add(), True)
            raise SyntaxError("expected IN or LIKE after NOT")

        if self.match_kw("IN"):
            return self.parse_in(left, False)
        if self.match_kw("LIKE"):
            return _Like(left, self.parse_add(), False)

        t = self.peek()
        if t is not None and t.text in _COMPARISONS:
            self.i += 1
            return _Binary(t.text, left, self.parse_add())
        return left

    def parse_in(self, left, negated: bool):
        self.expect_text("(")
        values = []
        if not self.match_text(")"):
            while True:
                values.append(self.parse_expr())
                if not self.match_text(","):
                    break
            self.expect_text(")")
        return _In(left, values, negated)

    def parse_add(self):
        node = self.parse_mul()
        while True:
            t = self.peek()
            if t is None or t.text not in ("+", "-"):
                break
            self.i += 1
            node = _Binary(t.text, node, self.parse_mul())
        return node

    def parse_mul(self):
        node = self.parse_unary()
        while True:
            t = self.peek()
            if t is None or t.text not in ("*", "/"):
                break
            self.i += 1
            node = _Binary(t.text, node, self.parse_unary())
        return node

    def parse_unary(self):
        t = self.peek()
        if t is not None and t.text in ("+", "-"):
            self.i += 1
            return _Unary(t.text, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        t = self.peek()
        if t is None:
            raise SyntaxError("missing expression")
        if t.kind in ("NUMBER", "STRING"):
            self.i += 1
            return _Literal(t.value)
        if t.text == "(":
            self.i += 1
            node = self.parse_expr()
            self.expect_text(")")
            return node
        if t.kind != "NAME":
            raise SyntaxError("invalid expression")

        upper = t.text.upper()
        if upper == "NULL":
            self.i += 1
            return _Literal(None)
        if (self.i + 1 < len(self.tokens)
                and self.tokens[self.i + 1].text == "("):
            if upper not in _AGGREGATES:
                raise SyntaxError("unknown function")
            return self.parse_aggregate()

        self.i += 1
        qualifier = None
        name = t.text
        if self.match_text("."):
            qualifier = t.text
            name = self.expect_name().text
        return _Column(qualifier, name)

    def parse_aggregate(self):
        func = self.expect_name().text.upper()
        self.expect_text("(")
        if func == "COUNT" and self.match_text("*"):
            self.expect_text(")")
            return _Aggregate(func, None, False, True)
        distinct = self.match_kw("DISTINCT")
        arg = self.parse_expr()
        self.expect_text(")")
        return _Aggregate(func, arg, distinct, False)


def _truth(value):
    if value is None or value is _UNKNOWN:
        return _UNKNOWN
    if isinstance(value, bool):
        return value
    return bool(value)


def _sql_not(value):
    value = _truth(value)
    if value is _UNKNOWN:
        return _UNKNOWN
    return not value


def _nullish(value) -> bool:
    return value is None or value is _UNKNOWN


def _freeze(value):
    if value is _UNKNOWN:
        value = None
    try:
        hash(value)
    except TypeError:
        return ("repr", repr(value))
    return ("value", value)


def _like(value, pattern) -> bool:
    value = str(value)
    pattern = str(pattern)
    n = len(value)
    dp = [False] * (n + 1)
    dp[0] = True
    for p in pattern:
        new = [False] * (n + 1)
        if p == "%":
            seen = False
            for j in range(n + 1):
                seen = seen or dp[j]
                new[j] = seen
        else:
            for j in range(1, n + 1):
                if dp[j - 1] and (p == "_" or p == value[j - 1]):
                    new[j] = True
        dp = new
    return dp[n]


def _validate(node, sources: list, aliases=None):
    if aliases is None:
        aliases = set()
    if isinstance(node, _Literal):
        return
    if isinstance(node, _Column):
        if node.qualifier is None and node.name in aliases:
            return
        if node.qualifier is not None:
            for source in sources:
                if source.alias == node.qualifier:
                    if node.name not in source.schema:
                        raise KeyError(node.name)
                    return
            raise KeyError(node.qualifier)
        for source in sources:
            if node.name in source.schema:
                return
        raise KeyError(node.name)
        return
    if isinstance(node, _Unary):
        _validate(node.expr, sources, aliases)
        return
    if isinstance(node, _Binary):
        _validate(node.left, sources, aliases)
        _validate(node.right, sources, aliases)
        return
    if isinstance(node, _Aggregate):
        if not node.star:
            _validate(node.arg, sources, aliases)
        return
    if isinstance(node, _IsNull):
        _validate(node.expr, sources, aliases)
        return
    if isinstance(node, _In):
        _validate(node.expr, sources, aliases)
        for value in node.values:
            _validate(value, sources, aliases)
        return
    if isinstance(node, _Like):
        _validate(node.left, sources, aliases)
        _validate(node.right, sources, aliases)
        return
    raise SyntaxError("invalid expression")


def _contains_aggregate(node) -> bool:
    if isinstance(node, _Aggregate):
        return True
    if isinstance(node, _Unary):
        return _contains_aggregate(node.expr)
    if isinstance(node, _Binary):
        return _contains_aggregate(node.left) or _contains_aggregate(node.right)
    if isinstance(node, _IsNull):
        return _contains_aggregate(node.expr)
    if isinstance(node, _In):
        return _contains_aggregate(node.expr) or any(
            _contains_aggregate(value) for value in node.values
        )
    if isinstance(node, _Like):
        return _contains_aggregate(node.left) or _contains_aggregate(node.right)
    return False


def _eval(node, env: dict, sources: list, group_rows, aliases: dict):
    if isinstance(node, _Literal):
        return node.value

    if isinstance(node, _Column):
        if node.qualifier is None and node.name in aliases:
            return aliases[node.name]
        if node.qualifier is not None:
            for source in sources:
                if source.alias == node.qualifier:
                    row = env.get(source.alias)
                    if row is None:
                        return None
                    return row.get(node.name)
            raise KeyError(node.qualifier)
        for source in sources:
            if node.name in source.schema:
                row = env.get(source.alias)
                if row is None:
                    return None
                return row.get(node.name)
        raise KeyError(node.name)

    if isinstance(node, _Unary):
        value = _eval(node.expr, env, sources, group_rows, aliases)
        if node.op == "NOT":
            return _sql_not(value)
        if _nullish(value):
            return None
        return value if node.op == "+" else -value

    if isinstance(node, _Binary):
        if node.op in ("AND", "OR"):
            left = _truth(_eval(node.left, env, sources, group_rows, aliases))
            right = _truth(_eval(node.right, env, sources, group_rows, aliases))
            if node.op == "AND":
                if left is False or right is False:
                    return False
                if left is _UNKNOWN or right is _UNKNOWN:
                    return _UNKNOWN
                return True
            if left is True or right is True:
                return True
            if left is _UNKNOWN or right is _UNKNOWN:
                return _UNKNOWN
            return False

        left = _eval(node.left, env, sources, group_rows, aliases)
        right = _eval(node.right, env, sources, group_rows, aliases)
        if node.op in _COMPARISONS:
            if _nullish(left) or _nullish(right):
                return _UNKNOWN
            if node.op == "=":
                return left == right
            if node.op in ("!=", "<>"):
                return left != right
            if node.op == "<":
                return left < right
            if node.op == "<=":
                return left <= right
            if node.op == ">":
                return left > right
            return left >= right

        if _nullish(left) or _nullish(right):
            return None
        if node.op == "+":
            return left + right
        if node.op == "-":
            return left - right
        if node.op == "*":
            return left * right
        return left / right

    if isinstance(node, _Aggregate):
        rows = group_rows if group_rows is not None else [env]
        if node.star:
            return len(rows)
        values = []
        for row_env in rows:
            value = _eval(node.arg, row_env, sources, None, aliases)
            if not _nullish(value):
                values.append(value)
        if node.distinct:
            seen = set()
            distinct_values = []
            for value in values:
                key = _freeze(value)
                if key not in seen:
                    seen.add(key)
                    distinct_values.append(value)
            values = distinct_values
        func = node.func
        if func == "COUNT":
            return len(values)
        if not values:
            return None
        if func == "SUM":
            return sum(values)
        if func == "AVG":
            return sum(values) / len(values)
        if func == "MIN":
            return min(values)
        return max(values)

    if isinstance(node, _IsNull):
        value = _eval(node.expr, env, sources, group_rows, aliases)
        result = value is None
        return not result if node.negated else result

    if isinstance(node, _In):
        left = _eval(node.expr, env, sources, group_rows, aliases)
        if _nullish(left):
            return _UNKNOWN
        has_null = False
        result = False
        for value_node in node.values:
            value = _eval(value_node, env, sources, group_rows, aliases)
            if _nullish(value):
                has_null = True
            elif left == value:
                result = True
                break
        if not result and has_null:
            result = _UNKNOWN
        return _sql_not(result) if node.negated else result

    if isinstance(node, _Like):
        left = _eval(node.left, env, sources, group_rows, aliases)
        right = _eval(node.right, env, sources, group_rows, aliases)
        if _nullish(left) or _nullish(right):
            return _UNKNOWN
        result = _like(left, right)
        return not result if node.negated else result

    raise SyntaxError("invalid expression")


def _keep(value) -> bool:
    return _truth(value) is True


def _make_source(tables: dict, ref: _TableRef, used_aliases: set) -> _Source:
    if ref.name not in tables:
        raise KeyError(ref.name)
    if ref.alias in used_aliases:
        raise SyntaxError("duplicate table alias")
    used_aliases.add(ref.alias)
    schema = {}
    for row in tables[ref.name]:
        for key in row:
            if key not in schema:
                schema[key] = None
    return _Source(ref.alias, ref.name, schema)


def _item_key(item: _SelectItem) -> str:
    if item.alias is not None:
        return item.alias
    if isinstance(item.expr, _Column):
        return item.expr.name
    return item.text


def _compare_order_values(a, b, desc: bool) -> int:
    a_null = _nullish(a)
    b_null = _nullish(b)
    if a_null and b_null:
        return 0
    if a_null:
        return 1 if desc else -1
    if b_null:
        return -1 if desc else 1
    try:
        if a == b:
            return 0
        result = -1 if a < b else 1
    except (TypeError, ValueError):
        a = str(a)
        b = str(b)
        if a == b:
            return 0
        result = -1 if a < b else 1
    return -result if desc else result


def query(sql: str, tables: dict[str, list[dict]]) -> list[dict]:
    parsed = _Parser(sql).parse()

    used_aliases = set()
    base_source = _make_source(tables, parsed.base, used_aliases)
    sources = [base_source]
    join_info = []
    for join in parsed.joins:
        right_source = _make_source(tables, join.ref, used_aliases)
        _validate(join.cond, sources + [right_source])
        join_info.append((join, right_source))
        sources.append(right_source)

    for item in parsed.items:
        if not item.star:
            _validate(item.expr, sources)
    if parsed.where is not None:
        _validate(parsed.where, sources)
    if parsed.group_by is not None:
        for expr in parsed.group_by:
            _validate(expr, sources)

    output_aliases = set()
    for item in parsed.items:
        if item.star:
            for source in sources:
                output_aliases.update(source.schema)
        else:
            output_aliases.add(_item_key(item))

    if parsed.having is not None:
        _validate(parsed.having, sources, output_aliases)
    for order in parsed.order_by:
        _validate(order.expr, sources, output_aliases)

    envs = [{base_source.alias: row} for row in tables[base_source.table]]
    for join, right_source in join_info:
        right_rows = tables[right_source.table]
        new_envs = []
        for left_env in envs:
            matched = False
            for right_row in right_rows:
                combined = dict(left_env)
                combined[right_source.alias] = right_row
                condition = _eval(join.cond, combined, sources, None, {})
                if _keep(condition):
                    new_envs.append(combined)
                    matched = True
            if not matched and join.left:
                unmatched = dict(left_env)
                unmatched[right_source.alias] = None
                new_envs.append(unmatched)
        envs = new_envs

    if parsed.where is not None:
        envs = [
            env for env in envs
            if _keep(_eval(parsed.where, env, sources, None, {}))
        ]

    def make_candidate(env, group_rows):
        out = {}
        aliases = {}
        for item in parsed.items:
            if item.star:
                for source in sources:
                    row = env.get(source.alias)
                    for column in source.schema:
                        value = None if row is None else row.get(column)
                        out[column] = value
                        aliases[column] = value
            else:
                value = _eval(item.expr, env, sources, group_rows, {})
                key = _item_key(item)
                out[key] = value
                aliases[key] = value

        if parsed.having is not None:
            condition = _eval(parsed.having, env, sources, group_rows, aliases)
            if not _keep(condition):
                return None

        sort_values = [
            _eval(order.expr, env, sources, group_rows, aliases)
            for order in parsed.order_by
        ]
        return out, sort_values

    candidates = []
    if parsed.group_by is not None:
        groups = {}
        for env in envs:
            values = [
                _eval(expr, env, sources, None, {})
                for expr in parsed.group_by
            ]
            key = tuple(_freeze(value) for value in values)
            if key not in groups:
                groups[key] = []
            groups[key].append(env)
        for group in groups.values():
            candidate = make_candidate(group[0], group)
            if candidate is not None:
                candidates.append(candidate)
    else:
        global_group = parsed.having is not None
        for item in parsed.items:
            if not item.star and _contains_aggregate(item.expr):
                global_group = True
        for order in parsed.order_by:
            if _contains_aggregate(order.expr):
                global_group = True

        if global_group:
            env = envs[0] if envs else {}
            candidate = make_candidate(env, envs)
            if candidate is not None:
                candidates.append(candidate)
        else:
            for env in envs:
                candidate = make_candidate(env, None)
                if candidate is not None:
                    candidates.append(candidate)

    if parsed.distinct:
        seen = set()
        unique = []
        for candidate in candidates:
            key = tuple(_freeze(value) for value in candidate[0].values())
            if key not in seen:
                seen.add(key)
                unique.append(candidate)
        candidates = unique

    if parsed.order_by:
        def compare_candidates(a, b):
            for index, order in enumerate(parsed.order_by):
                result = _compare_order_values(
                    a[1][index], b[1][index], order.desc
                )
                if result:
                    return result
            return 0

        candidates.sort(key=cmp_to_key(compare_candidates))

    start = parsed.offset
    if parsed.limit is None:
        selected = candidates[start:]
    else:
        selected = candidates[start:start + parsed.limit]
    return [candidate[0] for candidate in selected]
