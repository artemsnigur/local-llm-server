import math


class CalcError(ValueError):
    def __init__(self, message: str, pos: int) -> None:
        super().__init__(message)
        self.pos = pos


def _is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def _is_name_start(c: str) -> bool:
    return c == "_" or "A" <= c <= "Z" or "a" <= c <= "z"


def _is_name_char(c: str) -> bool:
    return _is_name_start(c) or _is_digit(c)


class _Parser:
    def __init__(self, s: str, env: dict) -> None:
        self.s = s
        self.env = env
        self.i = 0
        self.n = len(s)

    def _fail(self, message: str, pos: int | None = None) -> None:
        if pos is None:
            pos = self.i
        raise CalcError(message, pos)

    def _skip_ws(self) -> None:
        while self.i < self.n and self.s[self.i].isspace():
            self.i += 1

    def parse(self) -> float:
        value = self._expression()
        self._skip_ws()
        if self.i != self.n:
            self._fail("unexpected character", self.i)
        return value

    def _expression(self) -> float:
        value = self._product()
        while True:
            self._skip_ws()
            if self.i >= self.n or self.s[self.i] not in "+-":
                return value
            op = self.s[self.i]
            self.i += 1
            rhs = self._product()
            value = value + rhs if op == "+" else value - rhs

    def _product(self) -> float:
        value = self._unary()
        while True:
            self._skip_ws()
            if self.i >= self.n or self.s[self.i] not in "*/":
                return value
            op_pos = self.i
            op = self.s[self.i]
            self.i += 1
            rhs = self._unary()
            if op == "*":
                value *= rhs
            else:
                if rhs == 0:
                    self._fail("division by zero", op_pos)
                value /= rhs

    def _unary(self) -> float:
        self._skip_ws()
        if self.i >= self.n:
            self._fail("expected expression", self.n)
        c = self.s[self.i]
        if c in "+-":
            self.i += 1
            value = self._unary()
            return value if c == "+" else -value
        return self._power()

    def _power(self) -> float:
        value = self._primary()
        self._skip_ws()
        if self.i < self.n and self.s[self.i] == "^":
            self.i += 1
            exponent = self._unary()
            value = value ** exponent
        return value

    def _primary(self) -> float:
        self._skip_ws()
        if self.i >= self.n:
            self._fail("expected expression", self.n)

        c = self.s[self.i]
        if _is_digit(c) or c == ".":
            return self._number()
        if _is_name_start(c):
            return self._name()
        if c == "(":
            self.i += 1
            value = self._expression()
            self._skip_ws()
            if self.i >= self.n:
                self._fail("expected ')'", self.n)
            if self.s[self.i] != ")":
                self._fail("expected ')'", self.i)
            self.i += 1
            return value
        self._fail("unexpected character", self.i)

    def _number(self) -> float:
        start = self.i
        i = start

        if self.s[i] == ".":
            i += 1
            first_digit = i
            while i < self.n and _is_digit(self.s[i]):
                i += 1
            if i == first_digit:
                self._fail("expected digit", i)
        else:
            while i < self.n and _is_digit(self.s[i]):
                i += 1
            if i < self.n and self.s[i] == ".":
                i += 1
                while i < self.n and _is_digit(self.s[i]):
                    i += 1

        if i < self.n and self.s[i] in "eE":
            i += 1
            if i < self.n and self.s[i] in "+-":
                i += 1
            first_digit = i
            while i < self.n and _is_digit(self.s[i]):
                i += 1
            if i == first_digit:
                self._fail("expected exponent digit", i)

        self.i = i
        return float(self.s[start:i])

    def _name(self) -> float:
        start = self.i
        self.i += 1
        while self.i < self.n and _is_name_char(self.s[self.i]):
            self.i += 1
        name = self.s[start:self.i]

        self._skip_ws()
        if self.i < self.n and self.s[self.i] == "(":
            if name not in {"min", "max", "abs", "sqrt"}:
                self._fail("unknown function", start)

            self.i += 1
            args = []
            self._skip_ws()
            if self.i < self.n and self.s[self.i] == ")":
                self.i += 1
            else:
                while True:
                    args.append(self._expression())
                    self._skip_ws()
                    if self.i >= self.n:
                        self._fail("expected ',' or ')'", self.n)
                    c = self.s[self.i]
                    if c == ",":
                        self.i += 1
                    elif c == ")":
                        self.i += 1
                        break
                    else:
                        self._fail("expected ',' or ')'", self.i)

            if name in {"min", "max"}:
                if len(args) < 2:
                    self._fail("wrong argument count", start)
            elif len(args) != 1:
                self._fail("wrong argument count", start)

            if name == "min":
                return float(min(args))
            if name == "max":
                return float(max(args))
            if name == "abs":
                return float(abs(args[0]))
            return math.sqrt(args[0])

        if name not in self.env:
            self._fail("unknown name", start)
        return float(self.env[name])


def evaluate(s: str, env: dict | None = None) -> float:
    parser = _Parser(s, {} if env is None else env)
    return float(parser.parse())
