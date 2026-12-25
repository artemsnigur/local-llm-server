import math


class CalcError(ValueError):
    def __init__(self, message: str, pos: int) -> None:
        super().__init__(message)
        self.pos = pos


def _is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def _is_name_start(c: str) -> bool:
    return c == "_" or "A" <= c <= "Z" or "a" <= c <= "z"


def _is_name_part(c: str) -> bool:
    return _is_name_start(c) or _is_digit(c)


class _Parser:
    def __init__(self, s: str, env: dict) -> None:
        self.s = s
        self.env = env
        self.n = len(s)
        self.i = 0

    def _skip_whitespace(self) -> None:
        while self.i < self.n and self.s[self.i].isspace():
            self.i += 1

    def parse(self) -> float:
        value = self.parse_add()
        self._skip_whitespace()
        if self.i != self.n:
            raise CalcError(
                f"Unexpected character {self.s[self.i]!r}", self.i
            )
        return float(value)

    def parse_add(self) -> float:
        value = self.parse_mul()
        while True:
            self._skip_whitespace()
            if self.i >= self.n or self.s[self.i] not in "+-":
                break
            op = self.s[self.i]
            self.i += 1
            right = self.parse_mul()
            value = value + right if op == "+" else value - right
        return value

    def parse_mul(self) -> float:
        value = self.parse_unary()
        while True:
            self._skip_whitespace()
            if self.i >= self.n or self.s[self.i] not in "*/":
                break
            op = self.s[self.i]
            op_pos = self.i
            self.i += 1
            right = self.parse_unary()
            if op == "*":
                value *= right
            else:
                if right == 0:
                    raise CalcError("Division by zero", op_pos)
                value /= right
        return value

    def parse_unary(self) -> float:
        self._skip_whitespace()
        if self.i < self.n and self.s[self.i] in "+-":
            op = self.s[self.i]
            self.i += 1
            value = self.parse_unary()
            return value if op == "+" else -value
        return self.parse_power()

    def parse_power(self) -> float:
        value = self.parse_primary()
        self._skip_whitespace()
        if self.i < self.n and self.s[self.i] == "^":
            self.i += 1
            exponent = self.parse_unary()  # Right-associative; permits 2^-1.
            value = math.pow(value, exponent)
        return value

    def parse_primary(self) -> float:
        self._skip_whitespace()
        if self.i >= self.n:
            raise CalcError("Expected expression", self.n)

        c = self.s[self.i]
        if c == "(":
            self.i += 1
            value = self.parse_add()
            self._skip_whitespace()
            if self.i >= self.n:
                raise CalcError("Expected ')'", self.n)
            if self.s[self.i] != ")":
                raise CalcError(
                    f"Expected ')' or got {self.s[self.i]!r}", self.i
                )
            self.i += 1
            return value

        if _is_digit(c) or c == ".":
            return self.parse_number()

        if _is_name_start(c):
            return self.parse_name_or_function()

        raise CalcError(f"Unexpected character {c!r}", self.i)

    def parse_number(self) -> float:
        start = self.i

        if self.s[self.i] == ".":
            self.i += 1
            if self.i >= self.n or not _is_digit(self.s[self.i]):
                raise CalcError("Invalid number", self.i)
            while self.i < self.n and _is_digit(self.s[self.i]):
                self.i += 1
        else:
            while self.i < self.n and _is_digit(self.s[self.i]):
                self.i += 1
            if self.i < self.n and self.s[self.i] == ".":
                self.i += 1
                while self.i < self.n and _is_digit(self.s[self.i]):
                    self.i += 1

        if self.i < self.n and self.s[self.i] in "eE":
            self.i += 1
            if self.i < self.n and self.s[self.i] in "+-":
                self.i += 1
            if self.i >= self.n or not _is_digit(self.s[self.i]):
                raise CalcError("Invalid number", self.i)
            while self.i < self.n and _is_digit(self.s[self.i]):
                self.i += 1

        token = self.s[start:self.i]
        try:
            return float(token)
        except ValueError:
            raise CalcError("Invalid number", start) from None

    def parse_name_or_function(self) -> float:
        start = self.i
        self.i += 1
        while self.i < self.n and _is_name_part(self.s[self.i]):
            self.i += 1
        name = self.s[start:self.i]

        self._skip_whitespace()
        if self.i < self.n and self.s[self.i] == "(":
            self.i += 1
            if name not in ("min", "max", "abs", "sqrt"):
                raise CalcError(f"Unknown function {name!r}", start)
            args = self.parse_arguments()
            return self.call_function(name, args, start)

        if name not in self.env:
            raise CalcError(f"Unknown name {name!r}", start)
        return float(self.env[name])

    def parse_arguments(self) -> list[float]:
        args: list[float] = []
        self._skip_whitespace()
        if self.i < self.n and self.s[self.i] == ")":
            self.i += 1
            return args

        while True:
            args.append(self.parse_add())
            self._skip_whitespace()
            if self.i >= self.n:
                raise CalcError("Expected ',' or ')'", self.n)

            c = self.s[self.i]
            if c == ")":
                self.i += 1
                return args
            if c == ",":
                self.i += 1
                continue
            raise CalcError(f"Expected ',' or ')'", self.i)

    def call_function(
        self, name: str, args: list[float], name_pos: int
    ) -> float:
        if name in ("min", "max"):
            if len(args) < 2:
                raise CalcError(
                    f"Wrong argument count for {name!r}", name_pos
                )
            return min(args) if name == "min" else max(args)

        if len(args) != 1:
            raise CalcError(f"Wrong argument count for {name!r}", name_pos)

        if name == "abs":
            return abs(args[0])
        return math.sqrt(args[0])


def evaluate(s: str, env: dict | None = None) -> float:
    return _Parser(s, {} if env is None else env).parse()
