"""A tiny arithmetic expression evaluator built with a hand-written recursive
descent parser (no eval/exec/ast).

Grammar (tightest binding first)::

    primary  := number | name | name '(' [expr {',' expr}] ')' | '(' expr ')'
    power    := primary [ '^' unary ]            # right associative
    unary    := ('+' | '-') unary | power        # looser than '^'
    term     := unary { ('*' | '/') unary }
    expr     := term { ('+' | '-') term }

Supported names: ``min(a, b, ...)`` (>= 2 args), ``max(a, b, ...)`` (>= 2 args),
``abs(x)`` and ``sqrt(x)`` (exactly 1 arg).  Any other identifier is looked up
in ``env``.
"""

from __future__ import annotations

import math
import re
from collections import namedtuple

__all__ = ["CalcError", "evaluate"]


class CalcError(ValueError):
    """Raised for every syntax/semantic problem found in an expression.

    ``pos`` is the 0-based index in the original string of the offending
    character (``len(s)`` when the input ends too early).
    """

    def __init__(self, message: str, pos: int) -> None:
        super().__init__("%s (position %d)" % (message, int(pos)))
        self.pos = int(pos)


_Tok = namedtuple("_Tok", "kind value pos")

_TOKEN_RE = re.compile(
    r"(?P<num>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?)"
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<op>[-+*/^(),])"
)
_WS_RE = re.compile(r"\s+")

_FUNCTIONS = ("min", "max", "abs", "sqrt")


def _describe(tok: "_Tok") -> str:
    if tok.kind == "num":
        return "number %r" % (tok.value,)
    if tok.kind == "name":
        return "name '%s'" % (tok.value,)
    return "character '%s'" % (tok.value,)


def _tokenize(text: str) -> list:
    toks = []
    i = 0
    n = len(text)
    while i < n:
        m = _WS_RE.match(text, i)
        if m:
            i = m.end()
            continue
        m = _TOKEN_RE.match(text, i)
        if m is None:
            raise CalcError("unexpected character '%s'" % text[i], i)
        kind = m.lastgroup
        raw = m.group(kind)
        pos = m.start()
        if kind == "num":
            toks.append(_Tok("num", float(raw), pos))
        elif kind == "name":
            toks.append(_Tok("name", raw, pos))
        else:
            toks.append(_Tok("op", raw, pos))
        i = m.end()
    return toks


class _Parser:
    def __init__(self, text: str, env: dict) -> None:
        self.text = text
        self.env = env
        self.toks = _tokenize(text)
        self.i = 0

    # ---------------------------------------------------------------- tokens
    def _peek(self):
        if self.i < len(self.toks):
            return self.toks[self.i]
        return None

    def _at_op(self, *ops) -> bool:
        t = self._peek()
        return t is not None and t.kind == "op" and t.value in ops

    def _expect_op(self, op: str, message: str) -> "_Tok":
        t = self._peek()
        if t is None:
            raise CalcError(message, len(self.text))
        if t.kind != "op" or t.value != op:
            raise CalcError(message + ", found " + _describe(t), t.pos)
        self.i += 1
        return t

    # --------------------------------------------------------------- rules
    def parse(self) -> float:
        if not self.toks:
            raise CalcError("empty expression", len(self.text))
        value = self._expr()
        t = self._peek()
        if t is not None:
            raise CalcError("unexpected " + _describe(t), t.pos)
        return float(value)

    def _expr(self) -> float:
        value = self._term()
        while self._at_op("+", "-"):
            t = self.toks[self.i]
            self.i += 1
            rhs = self._term()
            value = value + rhs if t.value == "+" else value - rhs
        return value

    def _term(self) -> float:
        value = self._unary()
        while self._at_op("*", "/"):
            t = self.toks[self.i]
            self.i += 1
            rhs = self._unary()
            if t.value == "/":
                if rhs == 0:
                    raise CalcError("division by zero", t.pos)
                value = value / rhs
            else:
                value = value * rhs
        return value

    def _unary(self) -> float:
        if self._at_op("+", "-"):
            t = self.toks[self.i]
            self.i += 1
            value = self._unary()
            return -value if t.value == "-" else value
        return self._power()

    def _power(self) -> float:
        base = self._primary()
        if self._at_op("^"):
            t = self.toks[self.i]
            self.i += 1
            exponent = self._unary()          # right associative, unary allowed
            try:
                base = base ** exponent
            except (OverflowError, ValueError, ZeroDivisionError) as exc:
                raise CalcError("power failed (%s)" % exc, t.pos)
        return base

    def _primary(self) -> float:
        t = self._peek()
        if t is None:
            raise CalcError("unexpected end of input", len(self.text))
        if t.kind == "num":
            self.i += 1
            return float(t.value)
        if t.kind == "name":
            self.i += 1
            nxt = self._peek()
            if nxt is not None and nxt.kind == "op" and nxt.value == "(":
                return self._call(t)
            return self._lookup(t)
        if t.kind == "op" and t.value == "(":
            self.i += 1
            value = self._expr()
            self._expect_op(")", "expected ')'")
            return value
        raise CalcError("unexpected " + _describe(t), t.pos)

    # ------------------------------------------------------------ helpers
    def _lookup(self, tok: "_Tok") -> float:
        name = tok.value
        try:
            raw = self.env[name]
        except KeyError:
            raise CalcError("unknown name '%s'" % name, tok.pos)
        try:
            return float(raw)
        except (TypeError, ValueError):
            raise CalcError("value of '%s' is not a number" % name, tok.pos)

    def _call(self, tok: "_Tok") -> float:
        name = tok.value
        if name not in _FUNCTIONS:
            raise CalcError("unknown function '%s'" % name, tok.pos)
        self.i += 1  # consume '('

        args = []
        if not self._at_op(")"):
            args.append(self._expr())
            while self._at_op(","):
                self.i += 1
                args.append(self._expr())
        self._expect_op(")", "expected ')' to close %s(" % name)

        if name in ("abs", "sqrt"):
            if len(args) != 1:
                want = "one argument"
                raise CalcError(
                    "%s() takes %s, got %d" % (name, want, len(args)), tok.pos
                )
        else:  # min / max
            if len(args) < 2:
                raise CalcError(
                    "%s() needs at least 2 arguments, got %d" % (name, len(args)),
                    tok.pos,
                )

        if name == "min":
            return float(min(args))
        if name == "max":
            return float(max(args))
        if name == "abs":
            return float(abs(args[0]))
        if args[0] < 0:
            raise CalcError("sqrt() of a negative number", tok.pos)
        return float(math.sqrt(args[0]))


def evaluate(s: str, env: dict | None = None) -> float:
    """Evaluate the arithmetic expression ``s`` and return a float.

    ``env`` maps identifier names to numeric values (anything ``float()``
    accepts).  Raises :class:`CalcError` (a ``ValueError`` subclass with an
    integer ``pos`` attribute) on any problem.
    """
    if not isinstance(s, str):
        raise CalcError("expression must be a string", 0)
    if env is None:
        env = {}
    return _Parser(s, env).parse()


if __name__ == "__main__":  # minimal demonstration
    tests = [
        ("12", {}), ("3.5", {}), (".5", {}), ("1e3", {}), ("2.5E-2", {}),
        ("  2 +3* x ", {"x": -4}), ("-2^2", {}), ("2^-1", {}),
        ("2^3^2", {}), ("min(3, 1, 2)", {}), ("max(2, 5)", {}),
        ("abs(-7) + sqrt(16)", {}), ("(1+2)*(3-4)^2", {}),
    ]
    for expr, e in tests:
        print("%-22r -> %r" % (expr, evaluate(expr, e)))
    for bad in ("2 +", "(2+3", "2 & 3", "foo + 1", "min(1)", "1/0", "1 2"):
        try:
            evaluate(bad)
        except CalcError as exc:
            print("%-10r -> pos=%d: %s" % (bad, exc.pos, exc))
