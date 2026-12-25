"""A tiny arithmetic expression evaluator that uses no ``eval``/``exec``/``ast``.

Supported syntax
================

* numbers      -- ``12``, ``3.5``, ``.5``, ``1e3``, ``2.5E-2``.  An ``e``/``E``
                  is only absorbed into a number when at least one digit
                  (optionally signed) follows it, otherwise it starts a name.
* names        -- ``[A-Za-z_][A-Za-z0-9_]*``, resolved in the ``env`` mapping.
* operators    -- binary ``+ - * /``, power ``^`` (right associative),
                  unary ``+`` and ``-``.
* parentheses  -- ``(`` ... ``)``.
* functions    -- ``min``, ``max`` (two or more arguments), ``abs``, ``sqrt``.

Grammar (whitespace is insignificant and is simply skipped)::

    expression := term (('+' | '-') term)*        # additive
    term       := unary (('*' | '/') unary)*      # multiplicative
    unary      := ('+' | '-') unary | power       # unary minus binds *looser*
                                                  # than '^', hence -2^2 == -4
    power      := primary ('^' unary)?            # right associative, and the
                                                  # exponent may be unary,
                                                  # hence 2^-1 == 0.5
    primary    := NUMBER | NAME | NAME '(' args ')' | '(' expression ')'

Errors
======

Every problem raises :class:`CalcError`, a :class:`ValueError` subclass carrying
an integer ``pos`` attribute: the 0-based index of the offending character, or
``len(s)`` when the input ends too early.

    >>> evaluate("2 + 3 * 4")
    14.0
    >>> evaluate("2^3^2")
    512.0
    >>> evaluate("-2^2"), evaluate("(-2)^2")
    (-4.0, 4.0)
    >>> evaluate("2^-1")
    0.5
    >>> evaluate(".5 + 1e3 + 2.5E-2 * 0")
    1000.5
    >>> evaluate("min(3, 1.5, -2)")
    -2.0
    >>> evaluate("abs(-2.5) + sqrt(9)")
    5.5
    >>> evaluate("x ^ y + 1", {"x": 3, "y": 2})
    10.0
    >>> try:
    ...     evaluate("1 / 0")
    ... except CalcError as exc:
    ...     exc.pos
    ...
    2
    >>> try:
    ...     evaluate("(1 + 2")
    ... except CalcError as exc:
    ...     exc.pos
    ...
    3
    >>> try:
    ...     evaluate("nope + 1")
    ... except CalcError as exc:
    ...     exc.pos
    ...
    0
    >>> try:
    ...     evaluate("abs(1, 2)")
    ... except CalcError as exc:
    ...     exc.pos
    ...
    0
"""

from __future__ import annotations

import math
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

__all__ = ["CalcError", "evaluate", "FUNCTIONS"]

# --------------------------------------------------------------------------- #
# character classes
# --------------------------------------------------------------------------- #

_DIGITS = frozenset("0123456789")
_NAME_START = frozenset("abcdefghijklmnopqrstuvwxyz" "ABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_NAME_CHARS = _NAME_START | _DIGITS
_SYMBOLS = frozenset("+-*/^(),")

_MAX_DEPTH = 200  # guards against pathological nesting (RecursionError)


class CalcError(ValueError):
    """Raised for every syntax, name, arity and numeric problem.

    Attributes:
        pos: 0-based index of the offending character; ``len(s)`` is used when
            the input ends too early.
        message: the human readable error text.
    """

    def __init__(self, message: str, pos: int) -> None:
        self.message = str(message)
        self.pos = int(pos)
        super().__init__("{} (at position {})".format(self.message, self.pos))


class _Token:
    """A lexical token: kind is ``'num'``, ``'name'`` or ``'op'``."""

    __slots__ = ("kind", "text", "pos", "value")

    def __init__(self, kind: str, text: str, pos: int,
                 value: Optional[float] = None) -> None:
        self.kind = kind
        self.text = text
        self.pos = pos
        self.value = value

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "_Token({!r}, {!r}, {})".format(self.kind, self.text, self.pos)


# --------------------------------------------------------------------------- #
# lexer
# --------------------------------------------------------------------------- #

def _tokenize(source: str) -> List[_Token]:
    """Split *source* into tokens; whitespace is dropped silently."""
    tokens: List[_Token] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]

        if ch.isspace():
            i += 1
            continue

        # ---- number --------------------------------------------------------
        if ch in _DIGITS or (ch == "." and i + 1 < n and source[i + 1] in _DIGITS):
            start = i
            while i < n and source[i] in _DIGITS:          # integer part
                i += 1
            if i < n and source[i] == ".":                 # fractional part
                i += 1
                while i < n and source[i] in _DIGITS:
                    i += 1
            if i < n and source[i] in ("e", "E"):          # exponent part
                j = i + 1
                if j < n and source[j] in ("+", "-"):
                    j += 1
                if j < n and source[j] in _DIGITS:
                    while j < n and source[j] in _DIGITS:
                        j += 1
                    i = j
            text = source[start:i]
            tokens.append(_Token("num", text, start, float(text)))
            continue

        # ---- name ----------------------------------------------------------
        if ch in _NAME_START:
            start = i
            while i < n and source[i] in _NAME_CHARS:
                i += 1
            tokens.append(_Token("name", source[start:i], start))
            continue

        # ---- operator / punctuation ----------------------------------------
        if ch in _SYMBOLS:
            tokens.append(_Token("op", ch, i))
            i += 1
            continue

        raise CalcError("unexpected character {!r}".format(ch), i)

    return tokens


# --------------------------------------------------------------------------- #
# helper functions (min, max, abs, sqrt)
# --------------------------------------------------------------------------- #

def _func_min(args: List[float], pos: int) -> float:
    return min(args)


def _func_max(args: List[float], pos: int) -> float:
    return max(args)


def _func_abs(args: List[float], pos: int) -> float:
    return abs(args[0])


def _func_sqrt(args: List[float], pos: int) -> float:
    value = args[0]
    if value < 0:
        raise CalcError("sqrt() argument must not be negative", pos)
    return math.sqrt(value)


#: name -> (minimum arguments, maximum arguments or None, implementation)
FUNCTIONS: Dict[str, Tuple[int, Optional[int], Callable[[List[float], int], float]]] = {
    "min": (2, None, _func_min),
    "max": (2, None, _func_max),
    "abs": (1, 1, _func_abs),
    "sqrt": (1, 1, _func_sqrt),
}


def _arity_message(name: str, low: int, high: Optional[int], count: int) -> str:
    if high is None:
        return "{}() takes at least {} arguments, got {}".format(name, low, count)
    if low == high:
        word = "" if low == 1 else "s"
        return "{}() takes {} argument{}, got {}".format(name, low, word, count)
    return "{}() takes {} to {} arguments, got {}".format(name, low, high, count)


def _power(base: float, exponent: float, pos: int) -> float:
    """``base ** exponent`` with well behaved error reporting."""
    try:
        result = base ** exponent
    except ZeroDivisionError:
        raise CalcError("zero raised to a negative power", pos) from None
    except OverflowError:
        raise CalcError("overflow computing '^'", pos) from None
    if isinstance(result, complex):
        if result.imag == 0.0:
            result = result.real
        else:
            raise CalcError("non-real result of '^'", pos)
    try:
        return float(result)
    except OverflowError:                      # huge exact integer -> +-inf
        return math.inf if result > 0 else -math.inf
    except (TypeError, ValueError):            # pragma: no cover - defensive
        raise CalcError("bad result of '^'", pos) from None


# --------------------------------------------------------------------------- #
# parser + evaluator
# --------------------------------------------------------------------------- #

class _Parser:
    """Recursive descent parser that evaluates while parsing."""

    def __init__(self, tokens: List[_Token], env: Mapping[str, Any],
                 source: str) -> None:
        self._tokens = tokens
        self._env = env
        self._source = source
        self._index = 0
        self._depth = 0

    # ---------------- token helpers ---------------------------------- #

    def _peek(self) -> Optional[_Token]:
        return self._tokens[self._index] if self._index < len(self._tokens) else None

    def _skip(self) -> None:
        self._index += 1

    @staticmethod
    def _is_op(token: Optional[_Token], *texts: str) -> bool:
        return token is not None and token.kind == "op" and token.text in texts

    def _error(self, token: Optional[_Token],
               message: Optional[str] = None) -> CalcError:
        if token is None:
            return CalcError(message or "unexpected end of input", len(self._source))
        return CalcError(message or "unexpected {!r}".format(token.text), token.pos)

    # ---------------- entry point ------------------------------------ #

    def parse(self) -> float:
        value = self._expression()
        token = self._peek()
        if token is not None:
            raise self._error(token)
        return value

    # ---------------- grammar ---------------------------------------- #

    def _expression(self) -> float:
        value = self._term()
        while True:
            token = self._peek()
            if not self._is_op(token, "+", "-"):
                return value
            self._skip()
            rhs = self._term()
            value = value + rhs if token.text == "+" else value - rhs

    def _term(self) -> float:
        value = self._unary()
        while True:
            token = self._peek()
            if not self._is_op(token, "*", "/"):
                return value
            self._skip()
            rhs = self._unary()
            if token.text == "/":
                if rhs == 0:
                    raise CalcError("division by zero", token.pos)
                value = value / rhs
            else:
                value = value * rhs

    def _unary(self) -> float:
        if self._depth >= _MAX_DEPTH:
            token = self._peek()
            pos = token.pos if token is not None else len(self._source)
            raise CalcError("expression nested too deeply", pos)
        self._depth += 1
        try:
            token = self._peek()
            if self._is_op(token, "+", "-"):
                self._skip()
                value = self._unary()
                return -value if token.text == "-" else value
            return self._power()
        finally:
            self._depth -= 1

    def _power(self) -> float:
        value = self._primary()
        token = self._peek()
        if self._is_op(token, "^"):
            self._skip()
            # right associative, and the exponent may itself be unary (2^-1)
            exponent = self._unary()
            value = _power(value, exponent, token.pos)
        return value

    def _primary(self) -> float:
        token = self._peek()
        if token is None:
            raise self._error(None)
        self._skip()

        if token.kind == "num":
            return token.value

        if token.kind == "name":
            if self._is_op(self._peek(), "("):
                return self._call(token)
            return self._variable(token)

        if token.kind == "op" and token.text == "(":
            value = self._expression()
            closing = self._peek()
            if closing is None:
                raise CalcError("unmatched '('", len(self._source))
            if closing.text != ")":
                raise CalcError("expected ')'", closing.pos)
            self._skip()
            return value

        raise self._error(token)

    # ---------------- names and calls -------------------------------- #

    def _variable(self, token: _Token) -> float:
        name = token.text
        if name not in self._env:
            raise CalcError("unknown name {!r}".format(name), token.pos)
        raw = self._env[name]
        try:
            return float(raw)
        except (TypeError, ValueError):
            raise CalcError(
                "value of {!r} is not a number".format(name), token.pos) from None

    def _call(self, name_token: _Token) -> float:
        name = name_token.text
        self._skip()                                 # consume '('

        spec = FUNCTIONS.get(name)
        if spec is None:
            raise CalcError("unknown function {!r}".format(name), name_token.pos)
        low, high, func = spec

        args: List[float] = []
        if self._is_op(self._peek(), ")"):           # zero arguments
            self._skip()
        else:
            while True:
                args.append(self._expression())
                sep = self._peek()
                if self._is_op(sep, ","):
                    self._skip()
                    continue
                if self._is_op(sep, ")"):
                    self._skip()
                    break
                if sep is None:
                    raise CalcError("unmatched '('", len(self._source))
                raise self._error(sep, "expected ',' or ')'")

        count = len(args)
        if count < low or (high is not None and count > high):
            raise CalcError(_arity_message(name, low, high, count), name_token.pos)
        return func(args, name_token.pos)


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #

def evaluate(s: str, env: Optional[Mapping[str, Any]] = None) -> float:
    """Evaluate the arithmetic expression *s* and return a ``float``.

    Names are looked up in *env* (``None`` means an empty environment).
    Raises :class:`CalcError` -- a ``ValueError`` with an integer ``pos``
    attribute -- on any syntax error, unknown name or function, wrong argument
    count, division by zero or non-real result.
    """
    if not isinstance(s, str):
        raise TypeError("s must be a str, not {}".format(type(s).__name__))
    if env is None:
        env = {}
    if not hasattr(env, "__contains__") or not hasattr(env, "__getitem__"):
        raise TypeError("env must be a mapping")

    tokens = _tokenize(s)
    return _Parser(tokens, env, s).parse()


# --------------------------------------------------------------------------- #
# small command line front end (for manual poking)
# --------------------------------------------------------------------------- #

def _main(argv: List[str]) -> int:
    lines = argv[1:] if len(argv) > 1 else sys.stdin.read().splitlines()
    status = 0
    for line in lines:
        try:
            print(repr(evaluate(line)))
        except CalcError as exc:
            print("{}: {}".format(exc.pos, exc.message), file=sys.stderr)
            status = 1
    return status


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main(sys.argv))
