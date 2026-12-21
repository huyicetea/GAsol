from dataclasses import dataclass
import math
from typing import Any, Callable

import numpy as np

class EquationParseError(ValueError):
    """Raised when an equation is not a supported mathematical expression."""

#Chuẩn hóa các hàm
_FUNCTIONS: dict[str, tuple[str, tuple[int, ...], Callable[..., Any]]] = {
    "Abs": ("abs", (1,), np.abs),
    "abs": ("abs", (1,), np.abs),
    "acos": ("acos", (1,), np.arccos),
    "asin": ("asin", (1,), np.arcsin),
    "atan": ("atan", (1,), np.arctan),
    "ceil": ("ceil", (1,), np.ceil),
    "ceiling": ("ceil", (1,), np.ceil),
    "cos": ("cos", (1,), np.cos),
    "cosh": ("cosh", (1,), np.cosh),
    "exp": ("exp", (1,), np.exp),
    "floor": ("floor", (1,), np.floor),
    "ln": ("ln", (1,), np.log),
    "log": ("log", (1, 2), lambda x, b=None: np.log(x) if b is None else np.log(x) / np.log(b)),
    "sin": ("sin", (1,), np.sin),
    "sinh": ("sinh", (1,), np.sinh),
    "sqrt": ("sqrt", (1,), np.sqrt),
    "tan": ("tan", (1,), np.tan),
    "tanh": ("tanh", (1,), np.tanh),
}

#Chuẩn hóa hằng số
_CONSTANTS: dict[str, float] = {"E": math.e, "pi": math.pi}
#Chuẩn hóa kỹ hiệu dấu toán học
_BINARY_OPS: dict[str, Callable[[Any, Any], Any]] = {
    "+": np.add,
    "-": np.subtract,
    "*": np.multiply,
    "/": np.true_divide,
    "**": np.power,
}

_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2, "unary": 3, "**": 4}
_RESERVED = frozenset({"True", "False", "None"})
#Giớn hạn xâu, số lượng node ast, độ sâu ast
_MAX_EQUATION_LENGTH = 512
_MAX_EXPRESSION_NODES = 128
_MAX_NESTING_DEPTH = 64


# --- 1. Lexer: tách chuỗi thành token ---


@dataclass(frozen=True)
class _Token:
    kind: str
    lexeme: str
    value: float = 0.0

#Tách xâu thành các token
def _tokenize(source: str) -> list[_Token]:
    tokens: list[_Token] = []
    i, n = 0, len(source)

    while i < n:
        ch = source[i]
        if ch in " \t\n\r": #Bỏ qua các dấu cách
            i += 1
            continue

        # Số nguyên, số thực và ký hiệu khoa học (vd: 5, .5, 1e-6)
        if ("0" <= ch <= "9") or (ch == "." and i + 1 < n and "0" <= source[i + 1] <= "9"):
            start = i
            while i < n and "0" <= source[i] <= "9":
                i += 1
            has_dot = i < n and source[i] == "."
            if has_dot:
                i += 1
                while i < n and "0" <= source[i] <= "9":
                    i += 1
            has_exp = i < n and source[i] in "eE"
            if has_exp:
                i += 1
                if i < n and source[i] in "+-":
                    i += 1
                exp_start = i
                while i < n and "0" <= source[i] <= "9":
                    i += 1
                if i == exp_start:
                    raise EquationParseError("Cú pháp phương trình không hợp lệ.")
            if i < n and (source[i] == "." or source[i].isalpha() or source[i] == "_"):
                raise EquationParseError("Cú pháp phương trình không hợp lệ.")

            raw = source[start:i]
            try:
                val = float(raw)
            except ValueError as exc:
                raise EquationParseError("Cú pháp phương trình không hợp lệ.") from exc
            if not math.isfinite(val):
                raise EquationParseError("Hằng số phải là số hữu hạn.")
            lexeme = (raw.lstrip("0") or "0") if not (has_dot or has_exp) else format(val, ".15g")
            tokens.append(_Token("NUMBER", lexeme, val))
            continue

        # Định danh (biến, hằng số, tên hàm)
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ch == "_":
            start = i
            i += 1
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            ident = source[start:i]
            if ident in _RESERVED:
                raise EquationParseError("Chỉ hỗ trợ hằng số thực.")
            tokens.append(_Token("IDENT", ident))
            continue

        # Toán tử & dấu phân cách
        if ch == "*" and i + 1 < n and source[i + 1] == "*":
            tokens.append(_Token("OP", "**"))
            i += 2
        elif ch == "/" and i + 1 < n and source[i + 1] == "/":
            raise EquationParseError("Toán tử này không được hỗ trợ.")
        elif ch == "^":
            tokens.append(_Token("OP", "**"))
            i += 1
        elif ch in "+-*/(),=":
            kind = "OP" if ch in "+-*/" else ch
            tokens.append(_Token(kind, ch))
            i += 1
        else:
            raise EquationParseError("Cú pháp phương trình không hợp lệ.")

    #kết thúc chuỗi
    tokens.append(_Token("EOF", ""))
    return tokens


# --- 2. AST & Recursive Descent Parser ---


@dataclass(frozen=True)
class ExprNode:
    kind: str  # 'num', 'const', 'var', 'unary', 'bin', 'call'
    op: str = ""
    value: float = 0.0
    args: tuple["ExprNode", ...] = ()

#Đệ quy hướng xuống
class _Parser:
    def __init__(self, tokens: list[_Token], variables: set[str], counts: list[int]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.variables = variables
        self.counts = counts  # [node_count, depth]

    def _cur(self) -> _Token:
        return self.tokens[self.pos]

    def _eat(self) -> _Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _node(self, kind: str, op: str = "", value: float = 0.0, args: tuple[ExprNode, ...] = ()) -> ExprNode:
        self.counts[0] += 1
        if self.counts[0] > _MAX_EXPRESSION_NODES:
            raise EquationParseError("Biểu thức quá phức tạp.")
        return ExprNode(kind, op, value, args)

    def _enter(self) -> None:
        self.counts[1] += 1
        if self.counts[1] > _MAX_NESTING_DEPTH:
            raise EquationParseError("Biểu thức quá phức tạp.")

    def _exit(self) -> None:
        self.counts[1] -= 1

    def parse(self) -> ExprNode:
        expr = self._add()
        if self._cur().kind != "EOF":
            raise EquationParseError("Cú pháp phương trình không hợp lệ.")
        return expr

    def _add(self) -> ExprNode:
        node = self._mul()
        while self._cur().kind == "OP" and self._cur().lexeme in ("+", "-"):
            op = self._eat().lexeme
            node = self._node("bin", op=op, args=(node, self._mul()))
        return node

    def _mul(self) -> ExprNode:
        node = self._unary()
        while self._cur().kind == "OP" and self._cur().lexeme in ("*", "/"):
            op = self._eat().lexeme
            node = self._node("bin", op=op, args=(node, self._unary()))
        return node

    def _unary(self) -> ExprNode:
        if self._cur().kind == "OP" and self._cur().lexeme in ("+", "-"):
            op = self._eat().lexeme
            self._enter()
            try:
                operand = self._unary()
            finally:
                self._exit()
            return self._node("unary", op=op, args=(operand,))
        return self._power()

    def _power(self) -> ExprNode:
        base = self._primary()
        if self._cur().kind == "OP" and self._cur().lexeme == "**":
            self._eat()
            self._enter()
            try:
                exp = self._unary()
            finally:
                self._exit()
            return self._node("bin", op="**", args=(base, exp))
        return base

    def _primary(self) -> ExprNode:
        tok = self._cur()
        if tok.kind == "NUMBER":
            self._eat()
            return self._node("num", op=tok.lexeme, value=tok.value)

        if tok.kind == "IDENT":
            self._eat()
            if self._cur().kind == "(":
                return self._call(tok.lexeme)
            if tok.lexeme in _CONSTANTS:
                return self._node("const", op=tok.lexeme, value=_CONSTANTS[tok.lexeme])
            self.variables.add(tok.lexeme)
            return self._node("var", op=tok.lexeme)

        if tok.kind == "(":
            self._eat()
            self._enter()
            try:
                inner = self._add()
            finally:
                self._exit()
            if self._cur().kind != ")":
                raise EquationParseError("Cú pháp phương trình không hợp lệ.")
            self._eat()
            return inner

        raise EquationParseError("Cú pháp phương trình không hợp lệ.")

    def _call(self, name: str) -> ExprNode:
        self._eat()  # '('
        spec = _FUNCTIONS.get(name)
        if spec is None or self._cur().kind == ")":
            raise EquationParseError("Hàm toán học không được hỗ trợ.")

        args: list[ExprNode] = []
        while True:
            self._enter()
            try:
                args.append(self._add())
            finally:
                self._exit()
            if self._cur().kind == ",":
                self._eat()
                continue
            break

        if self._cur().kind != ")":
            raise EquationParseError("Cú pháp phương trình không hợp lệ.")
        self._eat()
        if len(args) not in spec[1]:
            raise EquationParseError("Hàm toán học không được hỗ trợ.")
        return self._node("call", op=spec[0], args=tuple(args))


# --- 3. Chuẩn hóa chuỗi & Tính toán trực tiếp trên AST ---


def _prec(node: ExprNode) -> int:
    if node.kind == "bin":
        return _PRECEDENCE[node.op]
    return _PRECEDENCE["unary"] if node.kind == "unary" else 10


def _format_ast(node: ExprNode) -> str:
    if node.kind in ("num", "const", "var"):
        return node.op
    if node.kind == "call":
        return f"{node.op}({', '.join(_format_ast(a) for a in node.args)})"
    if node.kind == "unary":
        inner = _format_ast(node.args[0])
        if _prec(node.args[0]) < _PRECEDENCE["unary"] or node.args[0].kind == "unary":
            inner = f"({inner})"
        return f"{node.op}{inner}"

    left, right = node.args
    l_str, r_str = _format_ast(left), _format_ast(right)
    lp, rp, mp = _prec(left), _prec(right), _PRECEDENCE[node.op]

    if node.op in ("+", "-"):
        if right.kind == "unary" or (node.op == "-" and rp <= mp):
            r_str = f"({r_str})"
        return f"{l_str} {node.op} {r_str}"
    if node.op in ("*", "/"):
        if lp < mp:
            l_str = f"({l_str})"
        if right.kind == "unary" or rp < mp or (node.op == "/" and rp <= mp):
            r_str = f"({r_str})"
        return f"{l_str}{node.op}{r_str}"
    if lp <= mp:
        l_str = f"({l_str})"
    if rp < mp:
        r_str = f"({r_str})"
    return f"{l_str}**{r_str}"


def _eval_ast(node: ExprNode, env: dict[str, np.ndarray]) -> Any:
    if node.kind == "num" or node.kind == "const":
        return node.value
    if node.kind == "var":
        return env[node.op]
    if node.kind == "unary":
        val = _eval_ast(node.args[0], env)
        return -val if node.op == "-" else val
    if node.kind == "bin":
        return _BINARY_OPS[node.op](
            _eval_ast(node.args[0], env), _eval_ast(node.args[1], env)
        )
    fn = _FUNCTIONS[node.op][2]
    return fn(*(_eval_ast(arg, env) for arg in node.args))


# --- 4. Giao diện công khai cho GA Engine ---


@dataclass(frozen=True)
class ParsedEquation:
    """A normalized equation and its NumPy-vectorized objective function."""

    normalized_equation: str
    variables: tuple[str, ...]
    expression: ExprNode

    def evaluate(self, population: np.ndarray) -> np.ndarray:
        """Evaluate the residual for every row in an (individual, gene) matrix."""
        values = np.asarray(population, dtype=float)
        if values.ndim != 2 or values.shape[1] != len(self.variables):
            raise ValueError(
                "population must be a 2D array with one column per equation variable"
            )

        env = {name: values[:, idx] for idx, name in enumerate(self.variables)}
        try:
            with np.errstate(all="ignore"):
                result = _eval_ast(self.expression, env)
                residuals = np.broadcast_to(
                    np.asarray(result, dtype=float), (values.shape[0],)
                ).copy()
        except (OverflowError, TypeError, ValueError, ZeroDivisionError):
            return np.full(values.shape[0], np.inf, dtype=float)

        residuals[~np.isfinite(residuals)] = np.inf
        return residuals


def parse_equation(equation: str) -> ParsedEquation:
    """Parse `f(x, ...) = 0` or `left = right` using a hand-written lexer and parser."""
    if not isinstance(equation, str) or not equation.strip():
        raise EquationParseError("Phương trình không được để trống.")
    if len(equation) > _MAX_EQUATION_LENGTH:
        raise EquationParseError("Phương trình vượt quá độ dài cho phép.")

    tokens = _tokenize(equation)
    eq_indices = [i for i, tok in enumerate(tokens) if tok.kind == "="]
    if len(eq_indices) > 1:
        raise EquationParseError("Phương trình chỉ được chứa tối đa một dấu '='.")

    variables: set[str] = set()
    counts = [0, 0]
    eof = tokens[-1]

    if eq_indices:
        idx = eq_indices[0]
        left_tokens, right_tokens = tokens[:idx], tokens[idx + 1 : -1]
        if not left_tokens or not right_tokens:
            raise EquationParseError("Hai vế của phương trình không được để trống.")
        left_expr = _Parser([*left_tokens, eof], variables, counts).parse()
        right_expr = _Parser([*right_tokens, eof], variables, counts).parse()
        if right_expr.kind == "num" and right_expr.value == 0.0:
            expr = left_expr
        else:
            counts[0] += 1
            if counts[0] > _MAX_EXPRESSION_NODES:
                raise EquationParseError("Biểu thức quá phức tạp.")
            expr = ExprNode("bin", op="-", args=(left_expr, right_expr))
    else:
        expr = _Parser(tokens, variables, counts).parse()

    sorted_vars = tuple(sorted(variables))
    if not sorted_vars:
        raise EquationParseError("Phương trình phải chứa ít nhất một biến số.")

    return ParsedEquation(
        normalized_equation=_format_ast(expr),
        variables=sorted_vars,
        expression=expr,
    )
