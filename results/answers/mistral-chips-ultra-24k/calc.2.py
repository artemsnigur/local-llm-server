import math


class CalcError(ValueError):
    def __init__(self, message, pos):
        super().__init__(message)
        self.pos = int(pos)


def _name_start(c):
    return c == "_" or "A" <= c <= "Z" or "a" <= c <= "z"


def _name_char(c):
    return _name_start(c) or "0" <= c <= "9"


def _digit(c):
    return "0" <= c <= "9"


class _Parser:
    def __init__(self, text, env):
        self.s = text
        self.n = len(text)
        self.i = 0
        self.env = {} if env is None else env

    def _skip_ws(self):
        while self.i < self.n and self.s[self.i].isspace():
            self.i += 1

    def _syntax(self, pos=None, message="syntax error"):
        if pos is None:
            self._skip_ws()
            pos = self.i
        raise CalcError(message, pos)

    def parse(self):
        value = self.parse_expression()
        self._skip_ws()
        if self.i != self.n:
            self._syntax(self.i, "unexpected character")
        return value

    # expression := term (('+' | '-') term)*
    def parse_expression(self):
        value = self.parse_term()
        while True:
            self._skip_ws()
            if self.i >= self.n or self.s[self.i] not in "+-":
                return value
            op_pos = self.i
            op = self.s[self.i]
            self.i += 1
            right = self.parse_term()
            if op == "+":
                value = value + right
            else:
                value = value - right

    # term := unary (('*' | '/') unary)*
    def parse_term(self):
        value = self.parse_unary()
        while True:
            self._skip_ws()
            if self.i >= self.n or self.s[self.i] not in "*/":
                return value
            op_pos = self.i
            op = self.s[self.i]
            self.i += 1
            right = self.parse_unary()
            if op == "*":
                value = value * right
            else:
                if right == 0:
                    raise CalcError("division by zero", op_pos)
                value = value / right

    # unary := ('+' | '-') unary | power
    # Keeping unary outside power gives -2^2 = -(2^2), while still
    # permitting an exponent such as 2^-1.
    def parse_unary(self):
        self._skip_ws()
        if self.i < self.n and self.s[self.i] in "+-":
            op = self.s[self.i]
            self.i += 1
            value = self.parse_unary()
            return value if op == "+" else -value
        return self.parse_power()

    # power := primary ('^' unary)?     (right associative)
    def parse_power(self):
        base = self.parse_primary()
        self._skip_ws()
        if self.i < self.n and self.s[self.i] == "^":
            self.i += 1
            exponent = self.parse_unary()
            return base ** exponent
        return base

    def parse_primary(self):
        self._skip_ws()
        if self.i >= self.n:
            self._syntax(self.n, "unexpected end of input")

        c = self.s[self.i]
        if _digit(c) or c == ".":
            return self.parse_number()

        if _name_start(c):
            return self.parse_name()

        if c == "(":
            self.i += 1
            value = self.parse_expression()
            self._skip_ws()
            if self.i >= self.n:
                self._syntax(self.n, "expected ')'")
            if self.s[self.i] != ")":
                self._syntax(self.i, "expected ')'")
            self.i += 1
            return value

        self._syntax(self.i, "unexpected character")

    def parse_number(self):
        start = self.i
        i = start
        s = self.s
        n = self.n

        if s[i] == ".":
            i += 1
            first_digit = i
            while i < n and _digit(s[i]):
                i += 1
            if i == first_digit:
                if i >= n:
                    self.i = n
                    self._syntax(n, "incomplete number")
                self.i = i
                self._syntax(i, "invalid number")
        else:
            while i < n and _digit(s[i]):
                i += 1
            if i < n and s[i] == ".":
                i += 1
                while i < n and _digit(s[i]):
                    i += 1

        # An exponent, if present, must contain at least one digit.
        if i < n and s[i] in "eE":
            i += 1
            if i < n and s[i] in "+-":
                i += 1
            exponent_start = i
            while i < n and _digit(s[i]):
                i += 1
            if i == exponent_start:
                if i >= n:
                    self.i = n
                    self._syntax(n, "incomplete exponent")
                self.i = i
                self._syntax(i, "invalid exponent")

        token = s[start:i]
        try:
            value = float(token)
        except ValueError:
            self.i = start
            self._syntax(start, "invalid number")

        self.i = i
        return value

    def parse_name(self):
        start = self.i
        i = self.i + 1
        while i < self.n and _name_char(self.s[i]):
            i += 1
        name = self.s[start:i]
        self.i = i

        self._skip_ws()
        if self.i < self.n and self.s[self.i] == "(":
            return self.parse_function(name, start)

        try:
            value = self.env[name]
        except (KeyError, TypeError):
            raise CalcError("unknown name: " + name, start)
        return float(value)

    def parse_function(self, name, name_pos):
        if name not in ("min", "max", "abs", "sqrt"):
            raise CalcError("unknown function: " + name, name_pos)

        # The opening parenthesis is the current character.
        self.i += 1
        args = []
        self._skip_ws()

        if self.i < self.n and self.s[self.i] == ")":
            self.i += 1
        else:
            while True:
                args.append(self.parse_expression())
                self._skip_ws()
                if self.i >= self.n:
                    self._syntax(self.n, "expected ')'")
                if self.s[self.i] == ")":
                    self.i += 1
                    break
                if self.s[self.i] != ",":
                    self._syntax(self.i, "expected ',' or ')'")
                self.i += 1

        if name in ("abs", "sqrt"):
            if len(args) != 1:
                raise CalcError("wrong argument count", name_pos)
            if name == "abs":
                return float(abs(args[0]))
            return float(math.sqrt(args[0]))

        # min/max are variadic, but need at least two values.
        if len(args) < 2:
            raise CalcError("wrong argument count", name_pos)
        if name == "min":
            return float(min(args))
        return float(max(args))


def evaluate(s: str, env: dict | None = None) -> float:
    return float(_Parser(s, env).parse())
