"""A small arithmetic expression evaluator written by hand (no eval/exec/ast).

Grammar (loosest to tightest binding):

    additive   := mult (('+' | '-') mult)*
    mult       := unary (('*' | '/') unary)*
    unary      := ('+' | '-') unary | power
    power      := primary ('^' unary)?          # right associative
    primary    := NUM | NAME | NAME '(' args ')' | '(' additive ')'

Because ``unary`` is nested inside the right operand of ``^``, ``2^-1`` is
accepted, while ``-2^2`` still evaluates to ``-4`` (the minus applies to the
whole power).
"""

from math import sqrt as _math_sqrt

__all__ = ["CalcError", "evaluate"]

_DIGITS = frozenset("0123456789")
_ALPHA = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_NAME_START = _ALPHA | frozenset("_")
_NAME_CONT = _NAME_START | _DIGITS
_OPS = frozenset("+-*/^()")
_FUNCS = frozenset(("min", "max", "abs", "sqrt"))


class CalcError(ValueError):
    """Raised on any syntax or evaluation error.

    ``pos`` is the 0-based index of the offending character, or ``len(s)``
    when the input ended too early.
    """

    def __init__(self, message, pos):
        super().__init__("%s (position %d)" % (message, int(pos)))
        self.pos = int(pos)


class _Token:
    __slots__ = ("kind", "text", "value", "pos")

    def __init__(self, kind, text, value, pos):
        self.kind = kind      # 'num', 'name', or one of "+-*/^()"
        self.text = text
        self.value = value    # float for numbers
        self.pos = pos

    def __repr__(self):
        return "_Token(%r, %r, %r)" % (self.kind, self.text, self.pos)


def _tokenize(s):
    tokens = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c.isspace():
            i += 1
            continue
        # number: 12 | 3.5 | .5 | 1e3 | 2.5E-2 | 5.e3
        if c in _DIGITS or (c == "." and i + 1 < n and s[i + 1] in _DIGITS):
            start = i
            j = i
            while j < n and s[j] in _DIGITS:
                j += 1
            if j < n and s[j] == ".":
                j += 1
                while j < n and s[j] in _DIGITS:
                    j += 1
            if j < n and s[j] in "eE":
                k = j + 1
                if k < n and s[k] in "+-":
                    k += 1
                if k < n and s[k] in _DIGITS:
                    j = k
                    while j < n and s[j] in _DIGITS:
                        j += 1
            text = s[start:j]
            tokens.append(_Token("num", text, float(text), start))
            i = j
            continue
        # identifier: [A-Za-z_][A-Za-z0-9_]*
        if c in _NAME_START:
            start = i
            j = i + 1
            while j < n and s[j] in _NAME_CONT:
                j += 1
            tokens.append(_Token("name", s[start:j], None, start))
            i = j
            continue
        if c in _OPS:
            tokens.append(_Token(c, c, None, i))
            i += 1
            continue
        raise CalcError("unexpected character %r" % c, i)
    return tokens


class _Parser:
    def __init__(self, tokens, env, end):
        self.tokens = tokens
        self.env = env
        self.end = end
        self.i = 0

    # -- token helpers ---------------------------------------------------
    def _peek(self):
        if self.i < len(self.tokens):
            return self.tokens[self.i]
        return None

    def _advance(self):
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def _fail(self, message, tok=None):
        if tok is None:
            raise CalcError(message, self.end)
        raise CalcError(message, tok.pos)

    def _expect_close(self):
        tok = self._peek()
        if tok is None:
            self._fail("expected ')'")
        if tok.kind != ")":
            self._fail("expected ')'", tok)
        self._advance()

    # -- expression parsing ---------------------------------------------
    def parse(self):
        value = self._additive()
        tok = self._peek()
        if tok is not None:
            self._fail("unexpected token %r" % tok.text, tok)
        return value

    def _additive(self):
        value = self._multiplicative()
        while True:
            tok = self._peek()
            if tok is None or tok.kind not in ("+", "-"):
                return value
            self._advance()
            rhs = self._multiplicative()
            value = value + rhs if tok.kind == "+" else value - rhs

    def _multiplicative(self):
        value = self._unary()
        while True:
            tok = self._peek()
            if tok is None or tok.kind not in ("*", "/"):
                return value
            self._advance()
            rhs = self._unary()
            if tok.kind == "/":
                if rhs == 0:
                    self._fail("division by zero", tok)
                value = value / rhs
            else:
                value = value * rhs

    def _unary(self):
        tok = self._peek()
        if tok is not None and tok.kind in ("+", "-"):
            self._advance()
            value = self._unary()
            return -value if tok.kind == "-" else value
        return self._power()

    def _power(self):
        base = self._primary()
        tok = self._peek()
        if tok is not None and tok.kind == "^":
            self._advance()
            exponent = self._unary()      # allows 2^-1 and right association
            try:
                result = base ** exponent
            except ZeroDivisionError:
                self._fail("0 raised to a negative power", tok)
            except (OverflowError, ValueError) as exc:
                self._fail("power failed: %s" % exc, tok)
            if isinstance(result, complex):
                self._fail("negative base with fractional exponent", tok)
            return float(result)
        return base

    def _primary(self):
        tok = self._peek()
        if tok is None:
            self._fail("unexpected end of expression")
        kind = tok.kind
        if kind == "num":
            self._advance()
            return tok.value
        if kind == "name":
            self._advance()
            nxt = self._peek()
            if nxt is not None and nxt.kind == "(":
                return self._call(tok)
            return self._lookup(tok)
        if kind == "(":
            self._advance()
            value = self._additive()
            self._expect_close()
            return value
        self._fail("unexpected token %r" % tok.text, tok)

    # -- names and functions --------------------------------------------
    def _lookup(self, tok):
        name = tok.text
        if name not in self.env:
            self._fail("unknown name %r" % name, tok)
        try:
            return float(self.env[name])
        except (TypeError, ValueError):
            self._fail("name %r is not numeric" % name, tok)

    def _call(self, tok):
        name = tok.text
        pos = tok.pos
        self._advance()  # consume '('
        args = []
        nxt = self._peek()
        if nxt is not None and nxt.kind != ")":
            args.append(self._additive())
            while True:
                t = self._peek()
                if t is not None and t.kind == ",":
                    self._advance()
                    args.append(self._additive())
                else:
                    break
        self._expect_close()

        key = name.lower()
        try:
            if key == "min":
                if not args:
                    raise CalcError("min() needs at least one argument", pos)
                return min(args)
            if key == "max":
                if not args:
                    raise CalcError("max() needs at least one argument", pos)
                return max(args)
            if key == "abs":
                if len(args) != 1:
                    raise CalcError("abs() takes exactly one argument", pos)
                return abs(args[0])
            if key == "sqrt":
                if len(args) != 1:
                    raise CalcError("sqrt() takes exactly one argument", pos)
                if args[0] < 0:
                    raise CalcError("sqrt() of a negative number", pos)
                return _math_sqrt(args[0])
        except CalcError:
            raise
        except (ValueError, OverflowError) as exc:
            raise CalcError(str(exc), pos)
        raise CalcError("unknown function %r" % name, pos)


def evaluate(s: str, env: dict | None = None) -> float:
    """Evaluate arithmetic expression ``s`` and return it as a float.

    Supported: numbers (``12``, ``3.5``, ``.5``, ``1e3``, ``2.5E-2``), names
    from ``env``, ``+ - * / ^``, unary ``+``/``-``, parentheses and the
    functions ``min``, ``max``, ``abs``, ``sqrt``.  Whitespace is ignored.
    Raises :class:`CalcError` with an integer ``pos`` attribute.
    """
    if not isinstance(s, str):
        raise CalcError("expression must be a string", 0)
    if env is None:
        env = {}
    elif not isinstance(env, dict):
        try:
            env = dict(env)
        except (TypeError, ValueError):
            raise CalcError("env must be a mapping", 0)
    tokens = _tokenize(s)
    return float(_Parser(tokens, env, len(s)).parse())


if __name__ == "__main__":  # tiny demo
    print(evaluate(" 2.5E-2 + .5 * 3 "))          # 1.575
    print(evaluate("-2^2"))                      # -4.0
    print(evaluate("2^-1"))                      # 0.5
    print(evaluate("2^3^2"))                     # 512.0
    print(evaluate("max(1, min(4, 3), abs(-7)) + sqrt(16)"))  # 11.0
    try:
        evaluate("1 +")
    except CalcError as e:
        print("error:", e, e.pos)
