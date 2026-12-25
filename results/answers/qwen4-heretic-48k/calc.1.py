"""A tiny arithmetic expression evaluator.

Pure standard library, no eval/exec/ast.  Supports:

    numbers      12, 3.5, .5, 1e3, 2.5E-2
    names        [A-Za-z_][A-Za-z0-9_]*  (looked up in ``env``)
    operators    + - * / and ^ (right associative, binds tighter than
                 unary minus so that -2^2 == -4, but 2^-1 == 0.5 works)
    parentheses  (...)
    functions    min(a,b,...), max(a,b,...), abs(x), sqrt(x)

Every error is reported as a :class:`CalcError` carrying the 0-based index of
the offending character (``len(s)`` when the input ends too early).
"""

import math

__all__ = ["CalcError", "evaluate"]

_DIGITS = "0123456789"
_SPACE = " \t\n\r\f\v"
_LOWER = "abcdefghijklmnopqrstuvwxyz"
_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_OPS = "+-*/^(),"


class CalcError(ValueError):
    """Arithmetic/syntax/name/arity/division-by-zero error."""

    def __init__(self, message, pos):
        super().__init__("%s (at position %d)" % (message, int(pos)))
        self.pos = int(pos)


# --------------------------------------------------------------------------
# character helpers (ASCII only, as required by the spec)
# --------------------------------------------------------------------------

def _is_digit(c):
    return '0' <= c <= '9'


def _is_alpha(c):
    return ('a' <= c <= 'z') or ('A' <= c <= 'Z') or c == '_'


def _is_alnum(c):
    return _is_digit(c) or _is_alpha(c)


def _is_space(c):
    return c in _SPACE


# --------------------------------------------------------------------------
# tokens
# --------------------------------------------------------------------------

class _Token(object):
    __slots__ = ("kind", "value", "pos")

    def __init__(self, kind, value, pos):
        self.kind = kind      # 'NUM' | 'NAME' | 'OP'
        self.value = value
        self.pos = pos        # 0-based index of first character

    def __repr__(self):
        return "_Token(%r, %r, %d)" % (self.kind, self.value, self.pos)


def _tokenize(s):
    toks = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]

        if _is_space(c):
            i += 1
            continue

        # ---- number -----------------------------------------------------
        if _is_digit(c) or c == '.':
            start = i
            j = i
            if c == '.':
                j += 1
                if j >= n or not _is_digit(s[j]):
                    raise CalcError("digit expected after '.'", j if j < n else n)
                while j < n and _is_digit(s[j]):
                    j += 1
            else:
                while j < n and _is_digit(s[j]):
                    j += 1
                if j < n and s[j] == '.':
                    j += 1
                    while j < n and _is_digit(s[j]):
                        j += 1
            # optional exponent
            if j < n and (s[j] == 'e' or s[j] == 'E'):
                k = j + 1
                if k < n and (s[k] == '+' or s[k] == '-'):
                    k += 1
                if k >= n or not _is_digit(s[k]):
                    raise CalcError("digits expected in exponent", k if k < n else n)
                while k < n and _is_digit(s[k]):
                    k += 1
                j = k
            toks.append(_Token('NUM', float(s[start:j]), start))
            i = j
            continue

        # ---- name -------------------------------------------------------
        if _is_alpha(c):
            j = i
            while j < n and _is_alnum(s[j]):
                j += 1
            toks.append(_Token('NAME', s[i:j], i))
            i = j
            continue

        # ---- operator / punctuation -------------------------------------
        if c in _OPS:
            toks.append(_Token('OP', c, i))
            i += 1
            continue

        raise CalcError("unexpected character %r" % c, i)

    return toks


# --------------------------------------------------------------------------
# helpers used while evaluating
# --------------------------------------------------------------------------

def _power(base, exp, pos):
    try:
        r = base ** exp
    except ZeroDivisionError:
        raise CalcError("division by zero", pos)
    except OverflowError:
        raise CalcError("numeric overflow", pos)
    if isinstance(r, complex):
        if abs(r.imag) <= 1e-9 * max(1.0, abs(r.real)):
            r = r.real
        else:
            raise CalcError("negative base with fractional exponent", pos)
    return float(r)


def _lookup(name, pos, env):
    if name not in env:
        raise CalcError("unknown name %r" % name, pos)
    v = env[name]
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        raise CalcError("name %r is not a number" % name, pos)


def _call(name, pos, args):
    if name == "min":
        if len(args) < 2:
            raise CalcError("min() needs at least 2 arguments", pos)
        return float(min(args))
    if name == "max":
        if len(args) < 2:
            raise CalcError("max() needs at least 2 arguments", pos)
        return float(max(args))
    if name == "abs":
        if len(args) != 1:
            raise CalcError("abs() needs exactly 1 argument", pos)
        return float(abs(args[0]))
    if name == "sqrt":
        if len(args) != 1:
            raise CalcError("sqrt() needs exactly 1 argument", pos)
        if args[0] < 0:
            raise CalcError("sqrt() of a negative number", pos)
        return float(math.sqrt(args[0]))
    raise CalcError("unknown function %r" % name, pos)


# --------------------------------------------------------------------------
# recursive descent parser
#
#   expr    := term (('+'|'-') term)*
#   term    := unary (('*'|'/') unary)*
#   unary   := ('+'|'-') unary | power
#   power   := primary ('^' unary)?          (right assoc., unary exponent)
#   primary := NUM | NAME | NAME '(' args ')' | '(' expr ')'
# --------------------------------------------------------------------------

class _Parser(object):
    def __init__(self, toks, env, src):
        self.toks = toks
        self.i = 0
        self.env = env
        self.src = src

    # -- token helpers ---------------------------------------------------
    def _peek(self):
        if self.i < len(self.toks):
            return self.toks[self.i]
        return None

    def _peek_op(self, chars):
        t = self._peek()
        if t is not None and t.kind == 'OP' and t.value in chars:
            return t
        return None

    def _end_pos(self):
        return len(self.src)

    def _unexpected(self, tok, what):
        if tok is None:
            raise CalcError(what + ": unexpected end of input", self._end_pos())
        raise CalcError(what + " at %r" % tok.value, tok.pos)

    # -- grammar ---------------------------------------------------------
    def parse(self):
        value = self._expr()
        t = self._peek()
        if t is not None:
            self._unexpected(t, "trailing input")
        return value

    def _expr(self):
        value = self._term()
        while True:
            t = self._peek_op('+-')
            if t is None:
                return value
            self.i += 1
            rhs = self._term()
            if t.value == '+':
                value = value + rhs
            else:
                value = value - rhs

    def _term(self):
        value = self._unary()
        while True:
            t = self._peek_op('*/')
            if t is None:
                return value
            self.i += 1
            rhs = self._unary()
            if t.value == '/':
                if rhs == 0.0:
                    raise CalcError("division by zero", t.pos)
                value = value / rhs
            else:
                value = value * rhs

    def _unary(self):
        t = self._peek_op('+-')
        if t is None:
            return self._power()
        self.i += 1
        v = self._unary()
        return -v if t.value == '-' else v

    def _power(self):
        base = self._primary()
        t = self._peek_op('^')
        if t is None:
            return base
        self.i += 1
        exp = self._unary()          # allows 2^-1
        return _power(base, exp, t.pos)

    def _primary(self):
        t = self._peek()

        if t is None:
            self._unexpected(None, "value expected")

        if t.kind == 'NUM':
            self.i += 1
            return float(t.value)

        if t.kind == 'NAME':
            self.i += 1
            nxt = self._peek()
            if nxt is not None and nxt.kind == 'OP' and nxt.value == '(':
                if t.value not in ("min", "max", "abs", "sqrt"):
                    raise CalcError("unknown function %r" % t.value, t.pos)
                self.i += 1                    # consume '('
                args = [self._expr()]
                while True:
                    c = self._peek_op(',')
                    if c is None:
                        break
                    self.i += 1
                    args.append(self._expr())
                close = self._peek()
                if close is None or close.kind != 'OP' or close.value != ')':
                    self._unexpected(close, "')' expected")
                self.i += 1
                return _call(t.value, t.pos, args)
            return _lookup(t.value, t.pos, self.env)

        if t.kind == 'OP' and t.value == '(':
            self.i += 1
            value = self._expr()
            close = self._peek()
            if close is None or close.kind != 'OP' or close.value != ')':
                self._unexpected(close, "')' expected")
            self.i += 1
            return value

        self._unexpected(t, "value expected")


def evaluate(s: str, env: dict | None = None) -> float:
    """Evaluate the arithmetic expression ``s`` and return a float."""
    if not isinstance(s, str):
        raise CalcError("expected a string expression", 0)
    tokens = _tokenize(s)
    parser = _Parser(tokens, env if env is not None else {}, s)
    return float(parser.parse())


if __name__ == "__main__":
    print(evaluate("2^-1"))                 # 0.5
    print(evaluate("-2^2"))                 # -4.0
    print(evaluate("2^3^2"))                # 512.0
    print(evaluate(" min(.5, 1e3, 2.5E-2) "))  # 0.025
    print(evaluate("sqrt(9)*abs(-2)+x", {"x": 1}))  # 7.0
