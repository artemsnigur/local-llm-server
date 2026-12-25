import math


class CalcError(ValueError):
    def __init__(self, pos: int):
        self.pos = pos
        super().__init__(f"error at position {pos}")


class _Token:
    __slots__ = ("kind", "value", "pos")

    def __init__(self, kind, value, pos):
        self.kind = kind
        self.value = value
        self.pos = pos


def _digit(c):
    return "0" <= c <= "9"


def _letter(c):
    return "A" <= c <= "Z" or "a" <= c <= "z"


class _Parser:
    def __init__(self, s, env):
        self.s = s
        self.n = len(s)
        self.i = 0
        self.env = {} if env is None else env
        self.tok = None
        self._next()

    def _next(self):
        s = self.s
        n = self.n
        i = self.i

        while i < n and s[i].isspace():
            i += 1
        self.i = i

        if i >= n:
            self.tok = _Token("eof", None, n)
            return

        c = s[i]

        if _digit(c) or (c == "." and i + 1 < n and _digit(s[i + 1])):
            self._number(i)
            return

        if c == "_" or _letter(c):
            start = i
            i += 1
            while i < n:
                c = s[i]
                if c == "_" or _letter(c) or _digit(c):
                    i += 1
                else:
                    break
            self.i = i
            self.tok = _Token("name", s[start:i], start)
            return

        if c in "+-*/^(),":
            self.i = i + 1
            self.tok = _Token(c, c, i)
            return

        self.i = i + 1
        self.tok = _Token("bad", c, i)

    def _number(self, i):
        s = self.s
        n = self.n
        start = i

        if s[i] == ".":
            i += 1
            while i < n and _digit(s[i]):
                i += 1
        else:
            while i < n and _digit(s[i]):
                i += 1
            if i < n and s[i] == ".":
                i += 1
                while i < n and _digit(s[i]):
                    i += 1

        if i < n and s[i] in "eE":
            i += 1
            if i < n and s[i] in "+-":
                i += 1
            first = i
            while i < n and _digit(s[i]):
                i += 1
            if i == first:
                raise CalcError(i if i < n else n)

        text = s[start:i]
        try:
            value = float(text)
        except ValueError:
            raise CalcError(start)
        self.i = i
        self.tok = _Token("num", value, start)

    def _next_token(self):
        self._next()

    def _fail(self, tok=None):
        if tok is None:
            tok = self.tok
        raise CalcError(tok.pos)

    def parse(self):
        value = self.expression()
        if self.tok.kind != "eof":
            self._fail()
        return value

    def expression(self):
        value = self.term()
        while self.tok.kind in ("+", "-"):
            op = self.tok
            self._next_token()
            rhs = self.term()
            if op.kind == "+":
                value = value + rhs
            else:
                value = value - rhs
        return value

    def term(self):
        value = self.unary()
        while self.tok.kind in ("*", "/"):
            op = self.tok
            self._next_token()
            rhs = self.unary()
            if op.kind == "*":
                value = value * rhs
            else:
                if rhs == 0:
                    raise CalcError(op.pos)
                value = value / rhs
        return value

    def unary(self):
        if self.tok.kind in ("+", "-"):
            op = self.tok
            self._next_token()
            value = self.unary()
            if op.kind == "-":
                value = -value
            return value
        return self.power()

    def power(self):
        value = self.primary()
        if self.tok.kind == "^":
            self._next_token()
            exponent = self.unary()
            value = value ** exponent
        return value

    def primary(self):
        tok = self.tok

        if tok.kind == "num":
            self._next_token()
            return tok.value

        if tok.kind == "name":
            self._next_token()
            if self.tok.kind == "(":
                return self.function(tok)
            if tok.value not in self.env:
                raise CalcError(tok.pos)
            return self.env[tok.value]

        if tok.kind == "(":
            self._next_token()
            value = self.expression()
            if self.tok.kind != ")":
                self._fail()
            self._next_token()
            return value

        self._fail(tok)

    def function(self, name_tok):
        name = name_tok.value
        self._next_token()  # consume '('
        args = []

        if self.tok.kind == ")":
            self._next_token()
        else:
            while True:
                args.append(self.expression())
                if self.tok.kind == ",":
                    self._next_token()
                    continue
                if self.tok.kind != ")":
                    self._fail()
                self._next_token()
                break

        if name in ("min", "max"):
            if len(args) < 2:
                raise CalcError(name_tok.pos)
            return min(args) if name == "min" else max(args)

        if name == "abs":
            if len(args) != 1:
                raise CalcError(name_tok.pos)
            return abs(args[0])

        if name == "sqrt":
            if len(args) != 1:
                raise CalcError(name_tok.pos)
            return math.sqrt(args[0])

        raise CalcError(name_tok.pos)


def evaluate(s: str, env: dict | None = None) -> float:
    value = _Parser(s, env).parse()
    return float(value)
