import math


class CalcError(ValueError):
    def __init__(self, message: str, pos: int) -> None:
        super().__init__(message)
        self.pos = pos


class _Parser:
    def __init__(self, text: str, env: dict) -> None:
        self.s = text
        self.n = len(text)
        self.i = 0
        self.env = env

    @staticmethod
    def _is_digit(c: str) -> bool:
        return "0" <= c <= "9"

    @staticmethod
    def _is_name_start(c: str) -> bool:
        return c == "_" or "A" <= c <= "Z" or "a" <= c <= "z"

    @staticmethod
    def _is_name_char(c: str) -> bool:
        return _Parser._is_name_start(c) or "0" <= c <= "9"

    def _skip_space(self) -> None:
        while self.i < self.n and self.s[self.i].isspace():
            self.i += 1

    def _fail(self, pos: int, message: str = "invalid syntax") -> None:
        raise CalcError(message, pos)

    def parse(self) -> float:
        value = self._additive()
        self._skip_space()
        if self.i != self.n:
            self._fail(self.i, "unexpected character")
        return float(value)

    def _additive(self) -> float:
        value = self._multiplicative()
        while True:
            self._skip_space()
            if self.i >= self.n or self.s[self.i] not in "+-":
                break
            op = self.s[self.i]
            self.i += 1
            rhs = self._multiplicative()
            value = value + rhs if op == "+" else value - rhs
        return value

    def _multiplicative(self) -> float:
        value = self._unary()
        while True:
            self._skip_space()
            if self.i >= self.n or self.s[self.i] not in "*/":
                break
            op = self.s[self.i]
            op_pos = self.i
            self.i += 1
            rhs = self._unary()
            if op == "/":
                if rhs == 0:
                    self._fail(op_pos, "division by zero")
                value /= rhs
            else:
                value *= rhs
        return value

    def _unary(self) -> float:
        self._skip_space()
        if self.i < self.n and self.s[self.i] in "+-":
            op = self.s[self.i]
            self.i += 1
            value = self._unary()
            return value if op == "+" else -value
        return self._power()

    def _power(self) -> float:
        value = self._primary()
        self._skip_space()
        if self.i < self.n and self.s[self.i] == "^":
            self.i += 1
            # Parsing the exponent as a unary expression gives right
            # associativity while permitting unary signs such as 2^-1.
            exponent = self._unary()
            value = value ** exponent
        return value

    def _primary(self) -> float:
        self._skip_space()
        if self.i >= self.n:
            self._fail(self.n, "expected expression")

        c = self.s[self.i]
        if c == "(":
            self.i += 1
            value = self._additive()
            self._skip_space()
            if self.i >= self.n:
                self._fail(self.n, "expected ')'")
            if self.s[self.i] != ")":
                self._fail(self.i, "expected ')'")
            self.i += 1
            return value

        if self._is_digit(c) or (
            c == "." and self.i + 1 < self.n
            and self._is_digit(self.s[self.i + 1])
        ):
            return self._number()

        if self._is_name_start(c):
            return self._name()

        self._fail(self.i, "unexpected character")

    def _number(self) -> float:
        start = self.i

        if self.s[self.i] == ".":
            self.i += 1
            while self.i < self.n and self._is_digit(self.s[self.i]):
                self.i += 1
        else:
            while self.i < self.n and self._is_digit(self.s[self.i]):
                self.i += 1
            if self.i < self.n and self.s[self.i] == ".":
                self.i += 1
                while self.i < self.n and self._is_digit(self.s[self.i]):
                    self.i += 1

        if self.i < self.n and self.s[self.i] in "eE":
            self.i += 1
            if self.i < self.n and self.s[self.i] in "+-":
                self.i += 1
            if self.i >= self.n or not self._is_digit(self.s[self.i]):
                pos = self.i
                while pos < self.n and self.s[pos].isspace():
                    pos += 1
                self._fail(pos if pos < self.n else self.n, "invalid number")
            while self.i < self.n and self._is_digit(self.s[self.i]):
                self.i += 1

        return float(self.s[start:self.i])

    def _name(self) -> float:
        start = self.i
        self.i += 1
        while self.i < self.n and self._is_name_char(self.s[self.i]):
            self.i += 1
        name = self.s[start:self.i]

        self._skip_space()
        if self.i < self.n and self.s[self.i] == "(":
            return self._call(name, start)

        if name not in self.env:
            self._fail(start, f"unknown name {name!r}")
        return float(self.env[name])

    def _call(self, name: str, start: int) -> float:
        if name not in {"min", "max", "abs", "sqrt"}:
            self._fail(start, f"unknown function {name!r}")

        self.i += 1  # consume '('
        self._skip_space()
        args = []

        if self.i < self.n and self.s[self.i] == ")":
            self.i += 1
        else:
            while True:
                args.append(self._additive())
                self._skip_space()
                if self.i >= self.n:
                    self._fail(self.n, "expected ',' or ')'")

                c = self.s[self.i]
                if c == ")":
                    self.i += 1
                    break
                if c == ",":
                    self.i += 1
                    continue
                self._fail(self.i, "expected ',' or ')'")

        if name in ("min", "max"):
            if len(args) < 2:
                self._fail(start, "wrong argument count")
            return float(min(args) if name == "min" else max(args))

        if len(args) != 1:
            self._fail(start, "wrong argument count")
        return float(abs(args[0]) if name == "abs" else math.sqrt(args[0]))


def evaluate(s: str, env: dict | None = None) -> float:
    return _Parser(s, {} if env is None else env).parse()
