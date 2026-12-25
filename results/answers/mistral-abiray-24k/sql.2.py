```python
import re
from functools import cmp_to_key


class _Token:
    __slots__ = ("kind", "value", "start", "end")

    def __init__(self, kind, value, start, end):
        self.kind = kind
        self.value = value
        self.start = start
        self.end = end


_NUMBER = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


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
            tokens.append(_Token("string", "".join(value), start, i))
        elif c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            match = _NUMBER.match(sql, i)
            if match is None:
                raise SyntaxError("invalid number")
            text = match.group(0)
            i = match.end()
            if "." in text or "e" in text or "E" in text:
                value = float(text)
            else:
                value = int(text)
            tokens.append(_Token("number", value, start, i))
        elif c.isalpha() or c == "_":
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            tokens.append(_Token("word", sql[start:i], start, i))
        else:
            two = sql[i:i + 2]
            if two in ("!=", "<>", "<=", ">="):
                i += 2
                tokens.append(_Token("op", two, start, i))
            elif c in "+-*/=<>(),.;":
                i += 1
                tokens.append(_Token("op", c, start, i))
            else:
                raise SyntaxError("invalid character %r" % c)
    tokens.append(_Token("eof", None, n, n))
    return tokens


class _Parser:
    _CLAUSE_WORDS = {
        "FROM", "JOIN", "LEFT", "ON", "WHERE", "GROUP", "HAVING",
        "ORDER", "LIMIT", "OFFSET", "ASC", "DESC", "SELECT",
    }

    def __init__(self, sql):
        self.sql = sql
        self.tokens = _tokenize(sql)
        self.pos = 0

    def peek(self, offset=0):
        return self.tokens[min(self.pos + offset, len(self.tokens) - 1)]

    def is_kw(self, word, offset=0):
        token = self.peek(offset)
        return token.kind == "word" and token.value.upper() == word

    def is_op(self, op, offset=0):
        token = self.peek(offset)
        return token.kind == "op" and token.value == op

    def accept_kw(self, word):
        if self.is_kw(word):
            self.pos += 1
            return True
        return False

    def expect_kw(self, word):
        if not self.accept_kw(word):
            raise SyntaxError("expected %s" % word)

    def accept_op(self, op):
        if self.is_op(op):
            self.pos += 1
            return True
        return False

    def expect_op(self, op):
        if not self.accept_op(op):
            raise SyntaxError("expected %r" % op)

    def identifier(self):
        token = self.peek()
        if token.kind != "word":
            raise SyntaxError("expected identifier")
        self.pos += 1
        return token.value

    def parse(self):
        self.expect_kw("SELECT")
        distinct = self.accept_kw("DISTINCT")
        items = []
        if self.is_kw("FROM"):
            raise SyntaxError("empty select list")
        while True:
            items.append(self.parse_select_item())
            if not self.accept_op(","):
                break
        self.expect_kw("FROM")

        specs = []
        name = self.identifier()
        alias = self.optional_alias()
        specs.append({"name": name, "alias": alias, "join": None, "on": None})
        while True:
            left = self.accept_kw("LEFT")
            if left:
                self.expect_kw("JOIN")
            elif not self.accept_kw("JOIN"):
                break
            name = self.identifier()
            alias = self.optional_alias()
            self.expect_kw("ON")
            condition = self.parse_expression()
            specs.append({
                "name": name, "alias": alias, "join": "LEFT" if left else "INNER",
                "on": condition,
            })

        where = None
        group_by = None
        having = None
        order_by = None
        limit = None
        offset = 0
        if self.accept_kw("WHERE"):
            where = self.parse_expression()
        if self.accept_kw("GROUP"):
            self.expect_kw("BY")
            group_by = [self.parse_expression()]
            while self.accept_op(","):
                group_by.append(self.parse_expression())
        if self.accept_kw("HAVING"):
            having = self.parse_expression()
        if self.accept_kw("ORDER"):
            self.expect_kw("BY")
            order_by = []
            while True:
                expression = self.parse_expression()
                direction = "ASC"
                if self.accept_kw("DESC"):
                    direction = "DESC"
                else:
                    self.accept_kw("ASC")
                order_by.append((expression, direction))
                if not self.accept_op(","):
                    break
        if self.accept_kw("LIMIT"):
            token = self.peek()
            if token.kind != "number" or not isinstance(token.value, int):
                raise SyntaxError("LIMIT requires an integer")
            self.pos += 1
            if token.value < 0:
                raise SyntaxError("negative LIMIT")
            limit = token.value
            if self.accept_kw("OFFSET"):
                token = self.peek()
                if token.kind != "number" or not isinstance(token.value, int):
                    raise SyntaxError("OFFSET requires an integer")
                self.pos += 1
                if token.value < 0:
                    raise SyntaxError("negative OFFSET")
                offset = token.value
        self.accept_op(";")
        if self.peek().kind != "eof":
            raise SyntaxError("unexpected trailing input")
        return {
            "distinct": distinct, "items": items, "specs": specs,
            "where": where, "group_by": group_by, "having": having,
            "order_by": order_by, "limit": limit, "offset": offset,
        }

    def optional_alias(self):
        token = self.peek()
        if token.kind == "word" and token.value.upper() not in self._CLAUSE_WORDS:
            self.pos += 1
            return token.value
        return None

    def parse_select_item(self):
        if self.accept_op("*"):
            return {"star": None, "node": None, "alias": None, "raw": "*"}
        if (self.peek().kind == "word" and self.is_op(".", 1)
                and self.is_op("*", 2)):
            qualifier = self.identifier()
            self.expect_op(".")
            self.expect_op("*")
            return {"star": qualifier, "node": None, "alias": None, "raw": "*"}
        start = self.peek().start
        node = self.parse_expression()
        end = self.tokens[self.pos - 1].end
        raw = self.sql[start:end].strip()
        alias = None
        if self.accept_kw("AS"):
            alias = self.identifier()
        return {"star": None, "node": node, "alias": alias, "raw": raw}

    def parse_expression(self):
        return self.parse_or()

    def parse_or(self):
        node = self.parse_and()
        while self.accept_kw("OR"):
            node = ("logic", "OR", node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_not()
        while self.accept_kw("AND"):
            node = ("logic", "AND", node, self.parse_not())
        return node

    def parse_not(self):
        if self.accept_kw("NOT"):
            return ("not", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self):
        node = self.parse_additive()
        while True:
            token = self.peek()
            if token.kind == "op" and token.value in ("=", "!=", "<>", "<", "<=", ">", ">="):
                self.pos += 1
                node = ("cmp", token.value, node, self.parse_additive())
            elif self.accept_kw("IS"):
                negated = self.accept_kw("NOT")
                self.expect_kw("NULL")
                node = ("isnull", node, negated)
            elif self.is_kw("IN") or (self.is_kw("NOT") and self.is_kw("IN", 1)):
                negated = self.is_kw("NOT")
                if negated:
                    self.pos += 1
                self.expect_kw("IN")
                self.expect_op("(")
                values = []
                if not self.is_op(")"):
                    values.append(self.parse_expression())
                    while self.accept_op(","):
                        values.append(self.parse_expression())
                self.expect_op(")")
                node = ("in", node, values, negated)
            elif self.is_kw("LIKE") or (self.is_kw("NOT") and self.is_kw("LIKE", 1)):
                negated = self.is_kw("NOT")
                if negated:
                    self.pos += 1
                self.expect_kw("LIKE")
                node = ("like", node, self.parse_additive(), negated)
            else:
                break
        return node

    def parse_additive(self):
        node = self.parse_multiplicative()
        while self.peek().kind == "op" and self.peek().value in ("+", "-"):
            op = self.peek().value
            self.pos += 1
            node = ("bin", op, node, self.parse_multiplicative())
        return node

    def parse_multiplicative(self):
        node = self.parse_unary()
        while self.peek().kind == "op" and self.peek().value in ("*", "/"):
            op = self.peek().value
            self.pos += 1
            node = ("bin", op, node, self.parse_unary())
        return node

    def parse_unary(self):
        if self.peek().kind == "op" and self.peek().value in ("+", "-"):
            op = self.peek().value
            self.pos += 1
            return ("unary", op, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self):
        token = self.peek()
        if token.kind == "number" or token.kind == "string":
            self.pos += 1
            return ("lit", token.value)
        if self.accept_kw("NULL"):
            return ("lit", None)
        if self.accept_op("("):
            node = self.parse_expression()
            self.expect_op(")")
            return node
        if token.kind != "word":
            raise SyntaxError("expected expression")
        word = token.value
        upper = word.upper()
        if upper in ("COUNT", "SUM", "AVG", "MIN", "MAX") and self.is_op("(", 1):
            self.pos += 1
            self.expect_op("(")
            star = False
            distinct = False
            argument = None
            if upper == "COUNT" and self.accept_op("*"):
                star = True
            else:
                distinct = self.accept_kw("DISTINCT")
                argument = self.parse_expression()
            self.expect_op(")")
            return ("agg", upper, argument, distinct, star)
        self.pos += 1
        qualifier = None
        name = word
        if self.accept_op("."):
            name = self.identifier()
            qualifier = word
        return ("col", qualifier, name)


class _Ref:
    __slots__ = ("ident", "name", "alias", "columns", "rows")

    def __init__(self, ident, name, alias, columns, rows):
        self.ident = ident
        self.name = name
        self.alias = alias
        self.columns = columns
        self.rows = rows


class _Row:
    __slots__ = ("refs", "values")

    def __init__(self, refs, values):
        self.refs = refs
        self.values = values


def _children(node):
    tag = node[0]
    if tag in ("col", "lit"):
        return ()
    if tag == "unary":
        return (node[2],)
    if tag in ("bin", "cmp", "logic"):
        return (node[2], node[3])
    if tag in ("not", "isnull"):
        return (node[1],)
    if tag == "in":
        return (node[1],) + tuple(node[2])
    if tag == "like":
        return (node[1], node[2])
    if tag == "agg":
        return () if node[4] else (node[2],)
    return ()


def _contains_aggregate(node):
    if node[0] == "agg":
        return True
    return any(_contains_aggregate(child) for child in _children(node))


def _find_ref(refs, qualifier):
    for ref in refs:
        if ref.name == qualifier or (ref.alias is not None and ref.alias == qualifier):
            return ref
    raise KeyError(qualifier)


def _resolve_column(refs, qualifier, name):
    if qualifier is not None:
        ref = _find_ref(refs, qualifier)
        if name not in ref.columns:
            raise KeyError(name)
        return ref, name
    matches = [ref for ref in refs if name in ref.columns]
    if not matches:
        raise KeyError(name)
    if len(matches) > 1:
        raise KeyError("ambiguous column %s" % name)
    return matches[0], name


def _validate(node, refs, aliases=None):
    tag = node[0]
    if tag == "col":
        qualifier, name = node[1], node[2]
        if qualifier is None and aliases and name in aliases:
            return
        _resolve_column(refs, qualifier, name)
        return
    for child in _children(node):
        _validate(child, refs, aliases)


def _truth(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def _like(value, pattern):
    # Dynamic programming makes % and _ wildcard matching case-sensitive.
    if value is None or pattern is None:
        return None
    value = str(value)
    pattern = str(pattern)
    previous = [False] * (len(value) + 1)
    previous[0] = True
    for char in pattern:
        current = [False] * (len(value) + 1)
        if char == "%":
            current[0] = previous[0]
            for j in range(1, len(value) + 1):
                current[j] = previous[j] or current[j - 1]
        elif char == "_":
            for j in range(1, len(value) + 1):
                current[j] = previous[j - 1]
        else:
            for j in range(1, len(value) + 1):
                current[j] = previous[j - 1] and value[j - 1] == char
        previous = current
    return previous[-1]


def _freeze(value):
    if value is None:
        return ("null",)
    if isinstance(value, (str, int, float, bool)):
        return (type(value).__name__, value)
    try:
        hash(value)
        return (type(value).__name__, value)
    except TypeError:
        if isinstance(value, (list, tuple)):
            return (type(value).__name__, tuple(_freeze(v) for v in value))
        if isinstance(value, dict):
            return (type(value).__name__, tuple(sorted((k, _freeze(v)) for k, v in value.items())))
        return (type(value).__name__, repr(value))


def _eval(node, row, group, aliases=None):
    tag = node[0]
    if tag == "lit":
        return node[1]
    if tag == "col":
        qualifier, name = node[1], node[2]
        if qualifier is None and aliases is not None and name in aliases:
            return aliases[name]
        ref, name = _resolve_column(row.refs, qualifier, name)
        return row.values.get((ref.ident, name))
    if tag == "unary":
        value = _eval(node[2], row, group, aliases)
        if value is None:
            return None
        return value if node[1] == "+" else -value
    if tag == "bin":
        left = _eval(node[2], row, group, aliases)
        right = _eval(node[3], row, group, aliases)
        if left is None or right is None:
            return None
        op = node[1]
        if op == "+":
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        return left / right
    if tag == "cmp":
        left = _eval(node[2], row, group, aliases)
        right = _eval(node[3], row, group, aliases)
        if left is None or right is None:
            return None
        op = node[1]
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
        return left >= right
    if tag == "logic":
        left = _truth(_eval(node[2], row, group, aliases))
        right = _truth(_eval(node[3], row, group, aliases))
        if node[1] == "AND":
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
    if tag == "not":
        value = _truth(_eval(node[1], row, group, aliases))
        return None if value is None else not value
    if tag == "isnull":
        value = _eval(node[1], row, group, aliases)
        result = value is None
        return not result if node[2] else result
    if tag == "in":
        value = _eval(node[1], row, group, aliases)
        if value is None:
            return None
        found = False
        has_null = False
        for item in node[2]:
            other = _eval(item, row, group, aliases)
            if other is None:
                has_null = True
            elif value == other:
                found = True
                break
        if found:
            result = True
        elif has_null:
            result = None
        else:
            result = False
        return not result if node[3] and result is not None else result
    if tag == "like":
        value = _eval(node[1], row, group, aliases)
        pattern = _eval(node[2], row, group, aliases)
        result = _like(value, pattern)
        if result is not None and node[3]:
            result = not result
        return result
    if tag == "agg":
        function, argument, distinct, star = node[1], node[2], node[3], node[4]
        rows = group if group is not None else []
        if star:
            return len(rows)
        values = [_eval(argument, item, None) for item in rows]
        values = [value for value in values if value is not None]
        if function == "COUNT":
            if distinct:
                return len({_freeze(value) for value in values})
            return len(values)
        if not values:
            return None
        if distinct:
            unique = {}
            for value in values:
                unique.setdefault(_freeze(value), value)
            values = list(unique.values())
        if function == "SUM":
            return sum(values)
        if function == "AVG":
            return sum(values) / len(values)
        if function == "MIN":
            return min(values)
        return max(values)
    raise SyntaxError("invalid expression")


def _make_ref(tables, spec, ident):
    name = spec["name"]
    if name not in tables:
        raise KeyError(name)
    rows = tables[name]
    columns = []
    seen = set()
    for row in rows:
        for column in row:
            if column not in seen:
                seen.add(column)
                columns.append(column)
    return _Ref(ident, name, spec["alias"], columns, rows)


def _base_values(ref, source):
    return {(ref.ident, column): source.get(column) for column in ref.columns}


def _build_rows(tables, specs):
    refs = []
    rows = []
    for index, spec in enumerate(specs):
        ref = _make_ref(tables, spec, index)
        if index == 0:
            refs = [ref]
            rows = [_Row(refs, _base_values(ref, source)) for source in ref.rows]
            continue
        _validate(spec["on"], refs + [ref])
        new_refs = refs + [ref]
        new_rows = []
        for left in rows:
            matched = False
            for source in ref.rows:
                values = dict(left.values)
                values.update(_base_values(ref, source))
                combined = _Row(new_refs, values)
                if _truth(_eval(spec["on"], combined, None)) is True:
                    matched = True
                    new_rows.append(combined)
            if not matched and spec["join"] == "LEFT":
                values = dict(left.values)
                for column in ref.columns:
                    values[(ref.ident, column)] = None
                new_rows.append(_Row(new_refs, values))
        refs = new_refs
        rows = new_rows
    return refs, rows


def _compare_values(left, right, descending):
    if left is None or right is None:
        if left is None and right is None:
            return 0
        if left is None:
            return 1 if descending else -1
        return -1 if descending else 1
    if left == right:
        return 0
    try:
        result = -1 if left < right else 1
    except TypeError:
        result = -1 if str(left) < str(right) else 1
    return -result if descending else result


def query(sql: str, tables: dict[str, list[dict]]) -> list[dict]:
    parsed = _Parser(sql).parse()
    refs, rows = _build_rows(tables, parsed["specs"])

    select_nodes = [item["node"] for item in parsed["items"] if item["node"] is not None]
    output_names = set()
    for item in parsed["items"]:
        if item["alias"] is not None:
            output_names.add(item["alias"])
        elif item["node"] is not None and item["node"][0] == "col":
            output_names.add(item["node"][2])
    for node in select_nodes:
        _validate(node, refs)
    if parsed["where"] is not None:
        _validate(parsed["where"], refs)
    if parsed["group_by"] is not None:
        for node in parsed["group_by"]:
            _validate(node, refs)
    if parsed["having"] is not None:
        _validate(parsed["having"], refs)
    if parsed["order_by"] is not None:
        for node, _ in parsed["order_by"]:
            _validate(node, refs, output_names)
    for item in parsed["items"]:
        if item["star"] is not None:
            _find_ref(refs, item["star"])

    if parsed["where"] is not None:
        rows = [
            row for row in rows
            if _truth(_eval(parsed["where"], row, None)) is True
        ]

    aggregate_query = parsed["group_by"] is not None
    aggregate_query = aggregate_query or any(_contains_aggregate(node) for node in select_nodes)
    if parsed["having"] is not None:
        aggregate_query = aggregate_query or _contains_aggregate(parsed["having"])
    if parsed["order_by"] is not None:
        aggregate_query = aggregate_query or any(_contains_aggregate(node) for node, _ in parsed["order_by"])

    if parsed["group_by"] is not None:
        groups = {}
        for row in rows:
            key = tuple(_freeze(_eval(node, row, None)) for node in parsed["group_by"])
            if key not in groups:
                groups[key] = []
            groups[key].append(row)
        groups = list(groups.values())
    elif aggregate_query:
        groups = [rows]
    else:
        groups = [[row] for row in rows]

    records = []
    empty_row = _Row(refs, {})
    for group in groups:
        row = group[0] if group else empty_row
        if parsed["having"] is not None:
            if _truth(_eval(parsed["having"], row, group)) is not True:
                continue
        output = {}
        for item in parsed["items"]:
            if item["star"] is not None:
                if item["star"] is None:
                    selected_refs = refs
                else:
                    selected_refs = [_find_ref(refs, item["star"])]
                for ref in selected_refs:
                    for column in ref.columns:
                        output[column] = row.values.get((ref.ident, column))
                continue
            node = item["node"]
            value = _eval(node, row, group)
            if item["alias"] is not None:
                key = item["alias"]
            elif node[0] == "col":
                key = node[2]
            else:
                key = item["raw"]
            output[key] = value
        sort_values = [
            _eval(node, row, group, output)
            for node, _ in (parsed["order_by"] or [])
        ]
        records.append((output, sort_values))

    if parsed["distinct"]:
        seen = set()
        unique = []
        for record in records:
            output = record[0]
            key = tuple((name, _freeze(value)) for name, value in output.items())
            if key not in seen:
                seen.add(key)
                unique.append(record)
        records = unique

    if parsed["order_by"]