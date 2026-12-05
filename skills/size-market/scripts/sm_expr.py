"""Expression mini-language shared by the engine, the workbook builder and the app.

Grammar (case-sensitive identifiers, function names upper-case):
    expr    := add (cmpop add)?
    add     := mul (('+'|'-') mul)*
    mul     := unary (('*'|'/') unary)*
    unary   := ('-'|'+') unary | power
    power   := primary ('^' unary)?
    primary := NUMBER | ID | FUNC '(' args? ')' | '(' expr ')' | '[' args? ']'

Identifiers: source IDs (S...), assumption IDs (A...) and engine node IDs
(lower-case dotted names such as pl.P01.rev.2025).
Functions: SUM MIN MAX AVERAGE MEDIAN ABS EXP LN IF DIV0 SUMPRODUCT SUMSQ LARGESUM.
DIV0(a, b) returns 0 when b is 0 (Excel: IFERROR(a/b,0)).
LARGESUM(vector, k) sums the k largest items (k must be a literal integer).
Comparisons return 1 or 0.
"""

from __future__ import annotations

import math
import re

TOKEN_RE = re.compile(
    r"\s*(?:(?P<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)|(?P<id>[A-Za-z_][A-Za-z0-9_.]*)|(?P<op><=|>=|<>|[-+*/^(),\[\]<>=]))"
)
FUNCS = {"SUM", "MIN", "MAX", "AVERAGE", "MEDIAN", "ABS", "EXP", "LN", "IF", "DIV0", "SUMPRODUCT", "SUMSQ", "LARGESUM"}
CMP_OPS = {"<", "<=", ">", ">=", "=", "<>"}
# Literals allowed without an assumption ID: unit conversions and structural constants.
ALLOWED_LITERALS = {0, 1, 2, 3, 4, 7, 10, 12, 24, 30, 52, 100, 365, 1000, 1e4, 1e6, 1e8, 1e9, 1e12}


class ExprError(ValueError):
    pass


class EvalError(ArithmeticError):
    pass


def tokenize(text: str):
    pos, out = 0, []
    text = str(text)
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        m = TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise ExprError(f"cannot parse near '{text[pos:pos + 12]}' in expression '{text}'")
        pos = m.end()
        for kind in ("num", "id", "op"):
            if m.group(kind) is not None:
                out.append((kind, m.group(kind)))
                break
    return out


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.toks = tokenize(text)
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, value=None):
        tok = self.peek()
        if tok[0] is None:
            raise ExprError(f"unexpected end of expression '{self.text}'")
        if value is not None and tok[1] != value:
            raise ExprError(f"expected '{value}' but found '{tok[1]}' in '{self.text}'")
        self.i += 1
        return tok

    def parse(self):
        node = self.expr()
        if self.i != len(self.toks):
            raise ExprError(f"unexpected '{self.peek()[1]}' in '{self.text}'")
        return node

    def expr(self):
        left = self.add()
        kind, val = self.peek()
        if kind == "op" and val in CMP_OPS:
            self.take()
            right = self.add()
            return ("bin", val, left, right)
        return left

    def add(self):
        node = self.mul()
        while self.peek()[0] == "op" and self.peek()[1] in "+-":
            op = self.take()[1]
            node = ("bin", op, node, self.mul())
        return node

    def mul(self):
        node = self.unary()
        while self.peek()[0] == "op" and self.peek()[1] in "*/":
            op = self.take()[1]
            node = ("bin", op, node, self.unary())
        return node

    def unary(self):
        kind, val = self.peek()
        if kind == "op" and val == "-":
            self.take()
            return ("neg", self.unary())
        if kind == "op" and val == "+":
            self.take()
            return self.unary()
        return self.power()

    def power(self):
        base = self.primary()
        if self.peek() == ("op", "^"):
            self.take()
            return ("bin", "^", base, self.unary())
        return base

    def args(self, close):
        items = []
        if self.peek() == ("op", close):
            self.take()
            return items
        while True:
            items.append(self.expr())
            if self.peek() == ("op", ","):
                self.take()
                continue
            self.take(close)
            return items

    def primary(self):
        kind, val = self.take()
        if kind == "num":
            return ("num", float(val))
        if kind == "id":
            if self.peek() == ("op", "("):
                if val not in FUNCS:
                    raise ExprError(f"unknown function {val} in '{self.text}'")
                self.take()
                return ("call", val, self.args(")"))
            return ("ref", val)
        if val == "(":
            node = self.expr()
            self.take(")")
            return node
        if val == "[":
            return ("vec", self.args("]"))
        raise ExprError(f"unexpected '{val}' in '{self.text}'")


_CACHE: dict[str, tuple] = {}


def parse(text) -> tuple:
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return ("num", float(text))
    key = str(text)
    if key not in _CACHE:
        _CACHE[key] = _Parser(key).parse()
    return _CACHE[key]


def refs(ast) -> list[str]:
    out: list[str] = []

    def walk(n):
        t = n[0]
        if t == "ref":
            out.append(n[1])
        elif t == "bin":
            walk(n[2]); walk(n[3])
        elif t == "neg":
            walk(n[1])
        elif t in ("call",):
            for a in n[2]:
                walk(a)
        elif t == "vec":
            for a in n[1]:
                walk(a)

    walk(ast)
    return out


def literals(ast) -> list[float]:
    out = []

    def walk(n):
        t = n[0]
        if t == "num":
            out.append(n[1])
        elif t == "bin":
            walk(n[2]); walk(n[3])
        elif t == "neg":
            walk(n[1])
        elif t == "call":
            args = n[2]
            if n[1] == "LARGESUM" and len(args) == 2 and args[1][0] == "num":
                walk(args[0])
                return
            for a in args:
                walk(a)
        elif t == "vec":
            for a in n[1]:
                walk(a)

    walk(ast)
    return out


def dead_refs(ast) -> list[str]:
    """Ids that cannot change the result: multiplied by a literal 0 (e.g. (1+0*S012)) or raised to the power 0."""
    out: list[str] = []

    def is_zero(n):
        return n[0] == "num" and n[1] == 0

    def walk(n):
        t = n[0]
        if t == "bin":
            op, a, b = n[1], n[2], n[3]
            if op == "*" and (is_zero(a) or is_zero(b)):
                out.extend(refs(b if is_zero(a) else a))
                return
            if op == "^" and is_zero(b):
                out.extend(refs(a))
                return
            walk(a); walk(b)
        elif t == "neg":
            walk(n[1])
        elif t == "call":
            for x in n[2]:
                walk(x)
        elif t == "vec":
            for x in n[1]:
                walk(x)

    walk(ast)
    return out


def bad_literals(ast) -> list[float]:
    return [v for v in literals(ast) if not any(math.isclose(v, a, rel_tol=1e-12, abs_tol=1e-12) for a in ALLOWED_LITERALS)]


def _flat(vals):
    out = []
    for v in vals:
        if isinstance(v, list):
            out.extend(v)
        else:
            out.append(v)
    return out


def evaluate(ast, get):
    t = ast[0]
    if t == "num":
        return ast[1]
    if t == "ref":
        return get(ast[1])
    if t == "neg":
        return -evaluate(ast[1], get)
    if t == "vec":
        return [evaluate(a, get) for a in ast[1]]
    if t == "bin":
        op = ast[1]
        a = evaluate(ast[2], get)
        b = evaluate(ast[3], get)
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            if b == 0:
                raise EvalError("division by zero")
            return a / b
        if op == "^":
            try:
                return float(a) ** float(b)
            except (OverflowError, ZeroDivisionError) as exc:
                raise EvalError(str(exc))
        if op == "<":
            return 1.0 if a < b else 0.0
        if op == "<=":
            return 1.0 if a <= b else 0.0
        if op == ">":
            return 1.0 if a > b else 0.0
        if op == ">=":
            return 1.0 if a >= b else 0.0
        if op == "=":
            return 1.0 if abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b)) else 0.0
        if op == "<>":
            return 0.0 if abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b)) else 1.0
    if t == "call":
        name, args = ast[1], ast[2]
        if name == "IF":
            if len(args) != 3:
                raise EvalError("IF needs 3 arguments")
            return evaluate(args[1], get) if evaluate(args[0], get) != 0 else evaluate(args[2], get)
        if name == "DIV0":
            a = evaluate(args[0], get)
            b = evaluate(args[1], get)
            return 0.0 if b == 0 else a / b
        vals = [evaluate(a, get) for a in args]
        if name == "SUM":
            return float(sum(_flat(vals)))
        if name == "MIN":
            return float(min(_flat(vals)))
        if name == "MAX":
            return float(max(_flat(vals)))
        if name == "ABS":
            return abs(vals[0])
        if name == "EXP":
            try:
                return math.exp(vals[0])
            except OverflowError as exc:
                raise EvalError(str(exc))
        if name == "LN":
            if vals[0] <= 0:
                raise EvalError("LN of non-positive value")
            return math.log(vals[0])
        if name == "SUMSQ":
            return float(sum(v * v for v in _flat(vals)))
        if name in ("AVERAGE", "MEDIAN"):
            f = sorted(_flat(vals))
            if not f:
                raise EvalError(f"{name} of nothing")
            if name == "AVERAGE":
                return float(sum(f) / len(f))
            mid = len(f) // 2
            return float(f[mid] if len(f) % 2 else (f[mid - 1] + f[mid]) / 2)
        if name == "SUMPRODUCT":
            vecs = [v if isinstance(v, list) else [v] for v in vals]
            n = len(vecs[0])
            if any(len(v) != n for v in vecs):
                raise EvalError("SUMPRODUCT vectors differ in length")
            total = 0.0
            for i in range(n):
                p = 1.0
                for v in vecs:
                    p *= v[i]
                total += p
            return total
        if name == "LARGESUM":
            vec = sorted(_flat([vals[0]]), reverse=True)
            k = int(vals[1])
            return float(sum(vec[:k]))
    raise EvalError(f"cannot evaluate node {ast!r}")


# ---------------------------------------------------------------- Excel output

_PREC = {"<": 0, "<=": 0, ">": 0, ">=": 0, "=": 0, "<>": 0, "+": 1, "-": 1, "*": 2, "/": 2, "^": 3}


def _num(v: float) -> str:
    if float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    return repr(float(v))


def _range(items, coords, cur_sheet):
    """Return an A1 range string when refs form one contiguous row or column."""
    if not items or any(i[0] != "ref" for i in items):
        return None
    cs = [coords(i[1]) for i in items]
    if any(c is None for c in cs):
        return None
    sheets = {c[0] for c in cs}
    if len(sheets) != 1:
        return None
    sheet = cs[0][0]
    cols = [c[1] for c in cs]
    rows = [c[2] for c in cs]
    prefix = "" if sheet == cur_sheet else f"'{sheet}'!"
    if len(set(cols)) == 1 and rows == list(range(rows[0], rows[0] + len(rows))):
        return f"{prefix}{_colname(cols[0])}{rows[0]}:{_colname(cols[0])}{rows[-1]}"
    if len(set(rows)) == 1 and cols == list(range(cols[0], cols[0] + len(cols))):
        return f"{prefix}{_colname(cols[0])}{rows[0]}:{_colname(cols[-1])}{rows[0]}"
    return None


def _colname(idx: int) -> str:
    s = ""
    while idx:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def to_excel(ast, coords, cur_sheet: str) -> str:
    """Translate AST to an Excel formula body (without '=').

    coords(id) -> (sheet, col_index, row_index) for every referenced node.
    """

    def ref(idv):
        c = coords(idv)
        if c is None:
            raise ExprError(f"node {idv} is not placed in the workbook")
        sheet, col, row = c
        cell = f"{_colname(col)}{row}"
        return cell if sheet == cur_sheet else f"'{sheet}'!{cell}"

    def vec_items(n):
        return n[1] if n[0] == "vec" else [n]

    def tx(n, parent_prec=-1, right=False, parent_op=None):
        t = n[0]
        if t == "num":
            return _num(n[1])
        if t == "ref":
            return ref(n[1])
        if t == "neg":
            return f"(-{tx(n[1], 4)})"
        if t == "vec":
            rng = _range(n[1], coords, cur_sheet)
            if rng:
                return rng
            return ",".join(tx(a) for a in n[1])
        if t == "bin":
            op = n[1]
            p = _PREC[op]
            if op == "^":
                s = f"({tx(n[2], 5)})^({tx(n[3], 5)})"
            else:
                s = f"{tx(n[2], p, False, op)}{op}{tx(n[3], p, True, op)}"
            need = (
                p < parent_prec
                or (right and p == parent_prec and parent_op in ("-", "/"))
                or (parent_prec >= 0 and p == 0)
            )
            return f"({s})" if need else s
        if t == "call":
            name, args = n[1], n[2]
            if name == "DIV0":
                return f"IFERROR(({tx(args[0])})/({tx(args[1])}),0)"
            if name == "SUMPRODUCT":
                vecs = [vec_items(a) for a in args]
                rngs = [_range(v, coords, cur_sheet) for v in vecs]
                if all(rngs):
                    return "SUMPRODUCT(" + ",".join(rngs) + ")"
                terms = []
                for i in range(len(vecs[0])):
                    terms.append("*".join(tx(v[i], 2) for v in vecs))
                return "(" + "+".join(terms) + ")" if terms else "0"
            if name == "LARGESUM":
                items = vec_items(args[0])
                rng = _range(items, coords, cur_sheet)
                if rng is None:
                    raise ExprError("LARGESUM needs a contiguous range")
                k = int(args[1][1])
                return "(" + "+".join(f"IFERROR(LARGE({rng},{i}),0)" for i in range(1, k + 1)) + ")"
            if name in ("SUM", "MIN", "MAX", "SUMSQ", "AVERAGE", "MEDIAN"):
                parts = []
                for a in args:
                    if a[0] == "vec":
                        rng = _range(a[1], coords, cur_sheet)
                        parts.append(rng if rng else ",".join(tx(x) for x in a[1]))
                    else:
                        parts.append(tx(a))
                return f"{name}(" + ",".join(parts) + ")"
            return f"{name}(" + ",".join(tx(a) for a in args) + ")"
        raise ExprError(f"cannot translate {n!r}")

    body = tx(ast)
    if ast[0] == "bin" and ast[1] in CMP_OPS:
        body = f"({body})*1"
    return body
