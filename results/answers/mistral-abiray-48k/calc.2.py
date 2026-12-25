import math


class CalcError(ValueError):
    def __init__(self, message: str, pos: int) -> None:
        super().__init__(message)
        self.pos = pos


def _is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def _is_name_start(c: str) -> bool:
    return c == "_" or "A" <= c <= "Z" or "a" <= c <= "z"


class _Token:
    __slots__ = ("kind", "value", "pos")

    def __init__(self, kind: str, value, pos: int) -> None:
        self.kind = kind
        self.value = value
        self.pos = pos


class _Lexer:
    def __init__(self, s: str) -> None:
        self.s = s
        self.n = len(s)
        self.i = 0

    def _number(self) -> _Token:
        s = self.s
        n = self.n
        i = self.i
        start = i

        if s[i] == ".":
            i += 1
            while i < n and _is_digit(s[i]):
                i += 1
        else:
            while i < n and _is_digit(s[i]):
                i += 1
            if i < n and s[i] == ".":
                i += 1
                while i < n and _is_digit(s[i]):
                    i += 1

        if i < n and s[i] in "eE":
            i += 1
            if i < n and s[i] in "+-":
                i += 1
            if i >= n:
                raise CalcError("invalid number", n)
            if not _is_digit(s[i]):
                raise CalcError("invalid number", i)
            while i < n and _is_digit(s[i]):
                i += 1

        self.i = i
        return _Token("NUMBER", float(s[start:i]), start)

    def next(self) -> _Token:
        s = self.s
        n = self.n
        i = self.i

        while i < n and s[i].isspace():
            i += 1
        self.i = i

        if i >= n:
            return _Token("EOF", None, n)

        c = s[i]
        if _is_digit(c) or (c == "." and i + 1 < n and _is_digit(s[i + 1])):
            return self._number()

        if _is_name_start(c):
            j = i + 1
            while j < n and (_is_name_start(s[j]) or _is_digit(s[j])):
                j += 1
            self.i = j
            return _Token("NAME", s[i:j], i)

        if c in "+-*/^(),":
            self.i = i + 1
            return _Token(c, c, i)

        raise CalcError(f"unexpected character {c!r}", i)


class _Parser:
    _function_names = frozenset(("min", "max", "abs", "sqrt"))

    def __init__(self, s: str, env: dict) -> None:
        self.env = env
        self.lexer = _Lexer(s)
        self.tok = self.lexer.next()

    def _advance(self) -> None:
        self.tok = self.lexer.next()

    def _fail(self, message: str, pos=None) -> None:
        raise CalcError(message, self.tok.pos if pos is None else pos)

    def parse(self) -> float:
        value = self._additive()
        if self.tok.kind != "EOF":
            self._fail("unexpected token")
        return float(value)

    def _additive(self) -> float:
        value = self._multiplicative()
        while self.tok.kind in ("+", "-"):
            op = self.tok.kind
            self._advance()
            rhs = self._multiplicative()
            value = value + rhs if op == "+" else value - rhs
        return value

    def _multiplicative(self) -> float:
        value = self._unary()
        while self.tok.kind in ("*", "/"):
            op = self.tok
            self._advance()
            rhs = self._unary()
            if op.kind == "*":
                value *= rhs
            else:
                if rhs == 0.0:
                    raise CalcError("division by zero", op.pos)
                value /= rhs
        return value

    def _unary(self) -> float:
        if self.tok.kind in ("+", "-"):
            op = self.tok.kind
            self._advance()
            value = self._unary()
            return value if op == "+" else -value
        return self._power()

    def _power(self) -> float:
        value = self._atom()
        if self.tok.kind == "^":
            self._advance()
            rhs = self._unary()
            value = value ** rhs
        return value

    def _atom(self) -> float:
        tok = self.tok

        if tok.kind == "NUMBER":
            self._advance()
            return tok.value

        if tok.kind == "(":
            self._advance()
            value = self._additive()
            if self.tok.kind != ")":
                self._fail("expected ')'")
            self._advance()
            return value

        if tok.kind == "NAME":
            name = tok.value
            name_pos = tok.pos
            self._advance()

            if self.tok.kind != "(":
                if name not in self.env:
                    self._fail(f"unknown name {name!r}", name_pos)
                return float(self.env[name])

            if name not in self._function_names:
                self._fail(f"unknown function {name!r}", name_pos)

            self._advance()
            args = []
            if self.tok.kind != ")":
                args.append(self._additive())
                while self.tok.kind == ",":
                    self._advance()
                    args.append(self._additive())

            if self.tok.kind != ")":
                self._fail("expected ')'")

            if name in ("abs", "sqrt"):
                if len(args) != 1:
                    self._fail(f"wrong argument count for {name}", name_pos)
            elif len(args) < 2:
                self._fail(f"wrong argument count for {name}", name_pos)

            self._advance()
            if name == "min":
                return float(min(args))
            if name == "max":
                return float(max(args))
            if name == "abs":
                return float(abs(args[0]))
            return math.sqrt(args[0])

        self._fail("expected expression")


def evaluate(s: str, env: dict | None = None) -> float:
    return _Parser(s, {} if env is None else env).parse()
