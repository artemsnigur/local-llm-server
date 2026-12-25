"""A tiny arithmetic expression evaluator written without eval/exec/ast.

Grammar (lowest precedence first)::

    expr     := product (('+' | '-') product)*
    product  := unary (('*' | '/') unary)*
    unary    := ('+' | '-') unary | power          # unary minus binds looser than ^
    power    := primary ('^' unary)?              # right associative
    primary  := NUMBER | NAME | '(' expr ')' | FUNC '(' [expr (',' expr)*] ')'

Whitespace is ignored.  Any problem raises :class:`CalcError`, which carries an
integer ``pos`` attribute: the 0-based index of the offending character, or
``len(s)`` when the input simply ends too early.
"""

from __future__ import annotations

import math

__all__ = ["CalcError", "evaluate"]


# --------------------------------------------------------------------------- #
# character sets (ASCII only, deliberately)
# --------------------------------------------------------------------------- #
_DIGITS = frozenset("0123456789")
_LOWER = frozenset("abcdefghijklmnopqrstuvwxyz")
_UPPER = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
_WHITESPACE = frozenset(" \t\n\r\v\f")
_OPERATORS = frozenset("+-*/^")


class CalcError(ValueError):
    """Syntax / evaluation error.  ``pos`` is the 0-based character index."""

    def __init__(self, message: str, pos: int) -> None:
        super().__init__("%s (at position %d)" % (message, pos))
        self.pos = int(pos)


# --------------------------------------------------------------------------- #
# tokens
# --------------------------------------------------------------------------- #
class _Token:
    __slots__ = ("kind", "text", "value", "pos")

    def __init__(self, kind: str, text: str, value, pos: int) -> None:
        self.kind = kind      # 'num' | 'name' | 'op' | '(' | ')' | ','
        self.text = text
        self.value = value
        self.pos = pos

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "_Token(%r, %r, %r, %d)" % (self.kind, self.text, self.value, self.pos)


def _tokenize(s: str) -> list:
    toks = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]

        if c in _WHITESPACE:
            i += 1
            continue

        # number: 12 | 3.5 | .5 | 1e3 | 2.5E-2
        if c in _DIGITS or (c == "." and i + 1 < n and s[i + 1] in _DIGITS):
            start = i
            while i < n and s[i] in _DIGITS:
                i += 1
            if i < n and s[i] == ".":
                i += 1
                while i < n and s[i] in _DIGITS:
                    i += 1
            if i < n and s[i] in ("e", "E"):
                j = i + 1
                if j < n and s[j] in ("+", "-"):
                    j += 1
                if j < n and s[j] in _DIGITS:
                    i = j
                    while i < n and s[i] in _DIGITS:
                        i += 1
                else:
                    raise CalcError("malformed number", i if j < n else n)
            toks.append(_Token("num", s[start:i], float(s[start:i]), start))
            continue

        # name: [A-Za-z_][A-Za-z0-9_]*
        if c in _LOWER or c in _UPPER or c == "_":
            start = i
            while i < n and (s[i] in _DIGITS or s[i] in _LOWER or s[i] in _UPPER or s[i] == "_"):
                i += 1
            toks.append(_Token("name", s[start:i], s[start:i], start))
            continue

        if c in _OPERATORS:
            toks.append(_Token("op", c, c, i))
            i += 1
            continue
        if c == "(":
            toks.append(_Token("(", c, c, i))
            i += 1
            continue
        if c == ")":
            toks.append(_Token(")", c, c, i))
            i += 1
            continue
        if c == ",":
            toks.append(_Token(",", c, c, i))
            i += 1
            continue

        raise CalcError("unexpected character %r" % c, i)

    return toks


# --------------------------------------------------------------------------- #
# functions
# --------------------------------------------------------------------------- #
def _fn_abs(args, pos):
    return float(abs(args[0]))


def _fn_sqrt(args, pos):
    x = args[0]
    if x < 0:
        raise CalcError("sqrt() of a negative number", pos)
    return math.sqrt(x)


def _fn_min(args, pos):
    return float(min(args))


def _fn_max(args, pos):
    return float(max(args))


# name -> (min_args, max_args_or_None, callable(args, pos) -> float)
_FUNCS = {
    "min": (1, None, _fn_min),
    "max": (1, None, _fn_max),
    "abs": (1, 1, _fn_abs),
    "sqrt": (1, 1, _fn_sqrt),
}


def _as_number(name, value, pos):
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        raise CalcError("value of '%s' is not a number" % name, pos) from None


# --------------------------------------------------------------------------- #
# parser (direct evaluation, no AST objects needed)
# --------------------------------------------------------------------------- #
class _Parser:
    def __init__(self, tokens: list, text: str, env: dict | None) -> None:
        self._tokens = tokens
        self._end = len(text)
        self._env = env if env is not None else {}
        self._i = 0

    # -- token helpers -------------------------------------------------
    def _peek(self):
        return self._tokens[self._i] if self._i < len(self._tokens) else None

    def _pos_of(self, tok):
        return tok.pos if tok is not None else self._end

    # -- grammar -------------------------------------------------------
    def parse(self) -> float:
        value = self._expr()
        rest = self._peek()
        if rest is not None:
            raise CalcError("unexpected token %r" % rest.text, rest.pos)
        return float(value)

    def _expr(self) -> float:
        value = self._product()
        while True:
            t = self._peek()
            if t is None or t.kind != "op" or t.text not in ("+", "-"):
                return value
            self._i += 1
            rhs = self._product()
            value = value + rhs if t.text == "+" else value - rhs

    def _product(self) -> float:
        value = self._unary()
        while True:
            t = self._peek()
            if t is None or t.kind != "op" or t.text not in ("*", "/"):
                return value
            self._i += 1
            rhs = self._unary()
            if t.text == "/":
                if rhs == 0:
                    raise CalcError("division by zero", t.pos)
                value = value / rhs
            else:
                value = value * rhs

    def _unary(self) -> float:
        t = self._peek()
        if t is not None and t.kind == "op" and t.text in ("+", "-"):
            self._i += 1
            v = self._unary()
            return -v if t.text == "-" else v
        return self._power()

    def _power(self) -> float:
        base = self._primary()
        t = self._peek()
        if t is not None and t.kind == "op" and t.text == "^":
            self._i += 1
            return base ** self._unary()   # right-associative
        return base

    def _primary(self) -> float:
        t = self._peek()
        if t is None:
            raise CalcError("unexpected end of expression", self._end)

        if t.kind == "num":
            self._i += 1
            return t.value

        if t.kind == "(":
            self._i += 1
            value = self._expr()
            close = self._peek()
            if close is None or close.kind != ")":
                raise CalcError("expected ')'", self._pos_of(close))
            self._i += 1
            return value

        if t.kind == "name":
            return self._name(t)

        raise CalcError("unexpected token %r" % t.text, t.pos)

    def _name(self, tok):
        self._i += 1
        name = tok.text
        nxt = self._peek()

        if nxt is not None and nxt.kind == "(":
            spec = _FUNCS.get(name)
            if spec is None:
                raise CalcError("unknown function '%s'" % name, tok.pos)
            self._i += 1  # consume '('

            args = []
            head = self._peek()
            if head is not None and head.kind == ")":
                self._i += 1
            else:
                args.append(self._expr())
                while True:
                    sep = self._peek()
                    if sep is None:
                        raise CalcError("expected ')' or ','", self._end)
                    if sep.kind == ",":
                        self._i += 1
                        args.append(self._expr())
                    elif sep.kind == ")":
                        self._i += 1
                        break
                    else:
                        raise CalcError("expected ')' or ','", sep.pos)

            lo, hi, fn = spec
            if len(args) < lo or (hi is not None and len(args) > hi):
                if lo == hi:
                    detail = "takes exactly %d argument%s" % (lo, "" if lo == 1 else "s")
                else:
                    detail = "takes at least %d argument%s" % (lo, "" if lo == 1 else "s")
                raise CalcError("%s() %s, got %d" % (name, detail, len(args)), tok.pos)
            return fn(args, tok.pos)

        if name not in self._env:
            raise CalcError("unknown name '%s'" % name, tok.pos)
        return _as_number(name, self._env[name], tok.pos)


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def evaluate(s: str, env: dict | None = None) -> float:
    """Evaluate the arithmetic expression ``s`` and return a ``float``.

    Supported: numbers (``12``, ``3.5``, ``.5``, ``1e3``, ``2.5E-2``), names
    from ``env``, ``+ - * / ^`` (``^`` right-associative, lower precedence than
    unary minus so ``-2^2 == -4`` while ``2^-1 == 0.5``), parentheses and the
    functions ``min``, ``max``, ``abs`` and ``sqrt``.

    Raises :class:`CalcError` (a :class:`ValueError`) whose ``pos`` attribute is
    the 0-based index of the offending character, or ``len(s)`` if the input
    ends too early.
    """
    if not isinstance(s, str):
        raise CalcError("expression must be a string", 0)
    if env is not None and not isinstance(env, dict):
        raise CalcError("environment must be a dict or None", 0)
    return _Parser(_tokenize(s), s, env).parse()


if __name__ == "__main__":  # pragma: no cover
    print(evaluate("2^-1"))                       # 0.5
    print(evaluate("-2^2"))                      # -4.0
    print(evaluate("  2 * (3 + .5) / 4  "))       # 1.75
    print(evaluate("max(1, 2^3, sqrt(16))"))      # 8.0
    print(evaluate("a^b", {"a": 3, "b": 2}))      # 9.0
    try:
        evaluate("1/0")
    except CalcError as exc:
        print(exc, exc.pos)                       # position of '/'
