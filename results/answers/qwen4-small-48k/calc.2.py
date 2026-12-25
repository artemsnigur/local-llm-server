"""Arithmetic expression evaluation *without* ``eval`` / ``exec`` / ``ast``.

Public API
----------
``evaluate(s: str, env: dict | None = None) -> float``
    Evaluate the arithmetic expression in ``s``.  Bare names are looked up in
    ``env`` (which defaults to an empty mapping).

``CalcError(ValueError)``
    Raised for syntax errors, unknown names/functions, wrong argument counts
    and division by zero.  Instances carry an integer attribute ``pos``: the
    0-based index of the offending character, or ``len(s)`` when the input
    ends too early.

Grammar (loosest binding first)::

    expr    := term (('+' | '-') term)*
    term    := unary (('*' | '/') unary)*
    unary   := ('+' | '-') unary | power
    power   := primary ['^' unary]          # right associative
    primary := NUMBER | NAME | NAME '(' [expr (',' expr)*] ')' | '(' expr ')'

Because ``unary`` is looser than ``power`` on the left but is allowed as the
exponent, ``-2^2 == -4`` while ``2^-1 == 0.5``.

Examples::

    evaluate("2 + 3 * 4")          # 14.0
    evaluate(".5e1 - 1e3")         # -995.0
    evaluate("-2^2")               # -4.0
    evaluate("2^3^2")              # 512.0   (right associative)
    evaluate("max(1, 2 + 3) / 5")  # 1.0
    evaluate("x^2 + abs(y)", {"x": 3, "y": -4})   # 13.0
"""

from __future__ import annotations

import collections
import math
import string

__all__ = ["CalcError", "evaluate"]


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class CalcError(ValueError):
    """Raised for every problem detected while evaluating an expression.

    Attributes
    ----------
    pos : int
        0-based index of the offending character (``len(s)`` when the input
        ends too early).
    message : str
        Human readable description, without the position suffix.
    """

    def __init__(self, message: str, pos: int = 0) -> None:
        self.message = str(message)
        self.pos = int(pos)
        super().__init__("%s (at character %d)" % (self.message, self.pos))


# --------------------------------------------------------------------------- #
# Lexer
# --------------------------------------------------------------------------- #
_Token = collections.namedtuple("_Token", ("kind", "text", "pos"))

_NUMBER = "number"
_NAME = "name"
_OP = "operator"

_OPERATORS = frozenset("+-*/^()")
_DIGITS = frozenset("0123456789")
_NAME_START = frozenset(string.ascii_letters + "_")

#: name -> (minimum arguments, maximum arguments or None, callable)
_FUNCTIONS = {
    "min": (1, None, min),
    "max": (1, None, max),
    "abs": (1, 1, abs),
    "sqrt": (1, 1, math.sqrt),
}


def _scan_number(s: str, i: int):
    """Scan the numeric literal that starts at ``s[i]``.

    Accepts ``12``, ``3.5``, ``.5``, ``1.``, ``1e3``, ``2.5E-2`` and friends.
    Returns ``(literal_text, index_after_literal)``.
    """
    n = len(s)
    start = i
    while i < n and s[i] in _DIGITS:          # integer part
        i += 1
    if i < n and s[i] == ".":                 # fractional part
        nxt = s[i + 1] if i + 1 < n else ""
        if not (nxt in _NAME_START or nxt == "."):
            i += 1
            while i < n and s[i] in _DIGITS:
                i += 1
    if i < n and s[i] in "eE":                # exponent part
        j = i + 1
        if j < n and s[j] in "+-":
            j += 1
        if j < n and s[j] in _DIGITS:
            i = j
            while i < n and s[i] in _DIGITS:
                i += 1
        else:
            raise CalcError("invalid number literal", j if j < n else n)
    text = s[start:i]
    try:
        float(text)
    except ValueError:
        raise CalcError("invalid number literal %r" % text, start)
    return text, i


def _tokenize(s: str):
    """Split ``s`` into tokens; whitespace is skipped."""
    tokens = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c.isspace():
            i += 1
            continue
        if c in _OPERATORS:
            tokens.append(_Token(_OP, c, i))
            i += 1
            continue
        if c in _DIGITS or (c == "." and i + 1 < n and s[i + 1] in _DIGITS):
            start = i
            text, i = _scan_number(s, i)
            tokens.append(_Token(_NUMBER, text, start))
            continue
        if c in _NAME_START:
            start = i
            i += 1
            while i < n and (s[i] in _DIGITS or s[i] in _NAME_START):
                i += 1
            tokens.append(_Token(_NAME, s[start:i], start))
            continue
        if c == ".":
            raise CalcError("expected a digit after '.'", i)
        raise CalcError("unexpected character %r" % c, i)
    return tokens


# --------------------------------------------------------------------------- #
# Parser / evaluator
# --------------------------------------------------------------------------- #
class _Parser:
    """Recursive descent parser that evaluates while parsing."""

    def __init__(self, text: str, env) -> None:
        self.text = text
        self.env = env
        self.tokens = _tokenize(text)
        self.index = 0

    # -- token helpers ---------------------------------------------------- #
    def peek(self):
        if self.index < len(self.tokens):
            return self.tokens[self.index]
        return None

    def take(self):
        tok = self.tokens[self.index]
        self.index += 1
        return tok

    def is_op(self, tok, *texts) -> bool:
        return tok is not None and tok.kind == _OP and tok.text in texts

    def fail(self, message: str, token=None):
        pos = token.pos if token is not None else len(self.text)
        raise CalcError(message, pos)

    # -- arithmetic helpers ------------------------------------------------ #
    @staticmethod
    def _binary(op: str, pos: int, left, right):
        try:
            if op == "+":
                return left + right
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            return left / right
        except ZeroDivisionError:
            raise CalcError("division by zero", pos)
        except OverflowError:
            raise CalcError("numerical overflow", pos)

    @staticmethod
    def _power(base, exponent, pos: int):
        try:
            result = base ** exponent
        except ZeroDivisionError:
            raise CalcError("zero raised to a negative power", pos)
        except OverflowError:
            raise CalcError("numerical overflow", pos)
        if isinstance(result, complex):
            scale = max(1.0, abs(result.real))
            if abs(result.imag) <= 1e-12 * scale:
                result = result.real
            else:
                raise CalcError("complex result from '^'", pos)
        return float(result)

    def _numeric(self, name: str, pos: int, value):
        if isinstance(value, complex) or isinstance(value, (str, bytes, bytearray)):
            raise CalcError("%r is not a number" % name, pos)
        try:
            return float(value)
        except (TypeError, ValueError):
            raise CalcError("%r is not a number" % name, pos)

    # -- grammar ----------------------------------------------------------- #
    def parse(self) -> float:
        value = self.expr()
        leftover = self.peek()
        if leftover is not None:
            self.fail("unexpected %r" % leftover.text, leftover)
        try:
            return float(value)
        except OverflowError:
            self.fail("numerical overflow")

    def expr(self):
        value = self.term()
        while True:
            tok = self.peek()
            if not self.is_op(tok, "+", "-"):
                return value
            self.take()
            rhs = self.term()
            value = self._binary(tok.text, tok.pos, value, rhs)

    def term(self):
        value = self.unary()
        while True:
            tok = self.peek()
            if not self.is_op(tok, "*", "/"):
                return value
            self.take()
            rhs = self.unary()
            if tok.text == "/":
                if rhs == 0:
                    raise CalcError("division by zero", tok.pos)
            value = self._binary(tok.text, tok.pos, value, rhs)

    def unary(self):
        tok = self.peek()
        if self.is_op(tok, "+", "-"):
            self.take()
            value = self.unary()
            return -value if tok.text == "-" else value
        return self.power()

    def power(self):
        value = self.primary()
        tok = self.peek()
        if self.is_op(tok, "^"):
            self.take()
            exponent = self.unary()          # allows `2^-1`, keeps `^` right associative
            value = self._power(value, exponent, tok.pos)
        return value

    def primary(self):
        tok = self.peek()
        if tok is None:
            self.fail("unexpected end of input")
        if tok.kind == _NUMBER:
            self.take()
            return float(tok.text)
        if tok.kind == _NAME:
            self.take()
            following = self.peek()
            if tok.text in _FUNCTIONS and self.is_op(following, "("):
                return self.call(tok.text, tok.pos)
            if tok.text in self.env:
                return self._numeric(tok.text, tok.pos, self.env[tok.text])
            raise CalcError("unknown name %r" % tok.text, tok.pos)
        if self.is_op(tok, "("):
            self.take()
            value = self.expr()
            closing = self.peek()
            if closing is None:
                self.fail("missing ')'")
            if not self.is_op(closing, ")"):
                self.fail("expected ')'", closing)
            self.take()
            return value
        if self.is_op(tok, ")"):
            self.fail("unexpected ')'", tok)
        self.fail("unexpected %r" % tok.text, tok)

    def call(self, name: str, name_pos: int):
        self.take()                          # '('
        args = []
        nxt = self.peek()
        if self.is_op(nxt, ")"):
            self.take()                      # empty argument list
        else:
            while True:
                args.append(self.expr())
                tok = self.peek()
                if tok is None:
                    self.fail("unterminated %s(...)" % name)
                if self.is_op(tok, ","):
                    self.take()
                    continue
                if self.is_op(tok, ")"):
                    self.take()
                    break
                self.fail("expected ',' or ')' in %s(...)" % name, tok)

        low, high, func = _FUNCTIONS[name]
        count = len(args)
        if count < low or (high is not None and count > high):
            if high is None:
                demand = "at least %d argument(s)" % low
            elif low == high:
                demand = "exactly %d argument(s)" % low
            else:
                demand = "between %d and %d arguments" % (low, high)
            raise CalcError("%s() takes %s, got %d" % (name, demand, count), name_pos)
        try:
            return float(func(*args))
        except CalcError:
            raise
        except (TypeError, ValueError) as exc:
            raise CalcError("error in %s(): %s" % (name, exc), name_pos)


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
def evaluate(s: str, env: dict | None = None) -> float:
    """Evaluate the arithmetic expression ``s`` and return a ``float``.

    ``env`` provides the values of bare names.  The functions ``min``, ``max``,
    ``abs`` and ``sqrt`` are always available.

    Raises
    ------
    CalcError
        On any syntax error, unknown name, unknown function, wrong argument
        count or division by zero; the error's ``pos`` attribute points at the
        offending character (``len(s)`` when the input ends too early).
    """
    if not isinstance(s, str):
        raise TypeError("s must be a str, not %s" % type(s).__name__)
    if env is None:
        variables = {}
    elif isinstance(env, dict) or hasattr(env, "items") and hasattr(env, "__contains__"):
        variables = env
    else:
        raise TypeError("env must be a mapping or None, not %s" % type(env).__name__)
    return _Parser(s, variables).parse()


if __name__ == "__main__":  # pragma: no cover - tiny smoke test
    assert evaluate("2 + 3 * 4") == 14.0
    assert evaluate("-2^2") == -4.0
    assert evaluate("2^-1") == 0.5
    assert evaluate("2^3^2") == 512.0
    assert evaluate(".5e1 - 1e3") == -995.0
    assert evaluate("max(1, 2 + 3) / 5") == 1.0
    assert evaluate("x^2 + abs(y) - min(3, 4)", {"x": 3, "y": -4}) == 13.0
    for bad, want in (("1 +", 3), ("(1+2", 4), ("1 2", 2), ("1/0", 1), ("foo", 0)):
        try:
            evaluate(bad)
        except CalcError as exc:
            assert exc.pos == want, (bad, exc.pos, want)
        else:
            raise AssertionError(bad)
    print("ok")
