"""Precondition expressions: a small, safe boolean language over the blackboard.

Used by the ``_failureIf`` / ``_successIf`` / ``_skipIf`` / ``_while`` XML
attributes and by ``TreeNode.set_precondition()`` when given a string.

The language is deliberately small::

    battery < 20
    state == 'DOCKED' && !emergency
    (x + 1) % 2 == 0 or retries >= 3

* comparisons ``== != < <= > >=`` (chains like ``0 < x <= 5`` are allowed)
* logic in BehaviorTree.CPP spelling ``&& || !`` or Python spelling
  ``and or not``
* arithmetic ``+ - * / %`` and unary ``-`` / ``+``
* literals: numbers, single- or double-quoted strings, ``true``/``false``
  (``True``/``False`` too) and ``None``
* a bare name is a blackboard key

Nothing else is accepted: no function calls, attribute access, indexing,
lambdas, comprehensions or assignment.  The text is parsed with the standard
library ``ast`` module and checked against an allow-list when it is compiled —
which happens when the tree is built, so a bad expression fails at load time,
not on the first tick.  ``eval()`` is never called.

A name that is not on the blackboard when the expression is evaluated raises
:class:`ExpressionError`, as BehaviorTree.CPP's ``Variable not found`` does.  A
typo in a key name must not quietly read as "condition false".
"""

from __future__ import annotations

import ast
import operator
from typing import TYPE_CHECKING, Any, Callable, FrozenSet

if TYPE_CHECKING:
    from bteng.blackboard.blackboard import Blackboard

__all__ = ["Expression", "ExpressionError", "compile_expression"]


class ExpressionError(ValueError):
    """A precondition expression is malformed, forbidden, or failed to evaluate."""


_MISSING = object()

_BIN_OPS = {
    ast.Add:  operator.add,
    ast.Sub:  operator.sub,
    ast.Mult: operator.mul,
    ast.Div:  operator.truediv,
    ast.Mod:  operator.mod,
}
_UNARY_OPS = {
    ast.Not:  operator.not_,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
_CMP_OPS = {
    ast.Eq:    operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt:    operator.lt,
    ast.LtE:   operator.le,
    ast.Gt:    operator.gt,
    ast.GtE:   operator.ge,
}
# BehaviorTree.CPP spells booleans in lower case; Python in title case.
_NAMED_CONSTANTS = {"true": True, "false": False, "True": True, "False": False, "None": None}

Evaluator = Callable[["Blackboard | None"], Any]


def _translate_btcpp(text: str) -> str:
    """Rewrite ``&&``, ``||`` and ``!`` to ``and``, ``or``, ``not``.

    String literals are copied untouched, and ``!=`` is left alone.  Padding the
    keywords with spaces keeps ``!x`` and ``a&&b`` valid after the rewrite.
    """
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            end = i + 1
            while end < n and text[end] != ch:
                end += 2 if text[end] == "\\" else 1
            out.append(text[i:end + 1])
            i = end + 1
        elif text.startswith("&&", i):
            out.append(" and ")
            i += 2
        elif text.startswith("||", i):
            out.append(" or ")
            i += 2
        elif ch == "!" and not text.startswith("!=", i):
            out.append(" not ")
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


class Expression:
    """A compiled precondition expression.

    Call it with a node — ``expr(node)`` — to evaluate against that node's
    blackboard; the result is a ``bool``.  ``source`` is the original text and
    ``keys`` the blackboard keys it reads.
    """

    __slots__ = ("source", "keys", "_eval")

    def __init__(self, source: str, evaluator: Evaluator, keys: FrozenSet[str]) -> None:
        self.source = source
        self.keys = keys
        self._eval = evaluator

    def evaluate(self, blackboard: "Blackboard | None") -> bool:
        return bool(self._eval(blackboard))

    def __call__(self, node: Any) -> bool:
        return self.evaluate(getattr(node, "blackboard", None))

    def __repr__(self) -> str:
        return f"Expression({self.source!r})"


def compile_expression(source: str) -> Expression:
    """Parse and check *source*; raise :class:`ExpressionError` if it is not allowed."""
    if not isinstance(source, str) or not source.strip():
        raise ExpressionError(f"empty precondition expression: {source!r}")
    text = _translate_btcpp(source).strip()
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"invalid expression {source!r}: {exc.msg}") from None
    keys: set = set()
    evaluator = _compile(tree.body, source, keys)
    return Expression(source, evaluator, frozenset(keys))


def _compile(node: ast.AST, source: str, keys: set) -> Evaluator:
    if isinstance(node, ast.Constant):
        value = node.value
        if not isinstance(value, (bool, int, float, str)) and value is not None:
            raise ExpressionError(f"{source!r}: literal {value!r} is not allowed")
        return lambda bb: value

    if isinstance(node, ast.Name):
        name = node.id
        if name in _NAMED_CONSTANTS:
            const = _NAMED_CONSTANTS[name]
            return lambda bb: const
        keys.add(name)

        def lookup(bb: "Blackboard | None") -> Any:
            value = _MISSING if bb is None else bb.get(name, _MISSING)
            if value is _MISSING:
                raise ExpressionError(f"variable not found on the blackboard: {name!r}")
            return value
        return lookup

    if isinstance(node, ast.BoolOp):
        parts = [_compile(v, source, keys) for v in node.values]
        if isinstance(node.op, ast.And):
            return lambda bb: all(p(bb) for p in parts)
        return lambda bb: any(p(bb) for p in parts)

    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        uop = _UNARY_OPS[type(node.op)]
        operand = _compile(node.operand, source, keys)
        return lambda bb: uop(operand(bb))

    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        bop = _BIN_OPS[type(node.op)]
        left = _compile(node.left, source, keys)
        right = _compile(node.right, source, keys)
        return lambda bb: bop(left(bb), right(bb))

    if isinstance(node, ast.Compare) and all(type(o) in _CMP_OPS for o in node.ops):
        first = _compile(node.left, source, keys)
        rest = [(_CMP_OPS[type(o)], _compile(c, source, keys))
                for o, c in zip(node.ops, node.comparators)]

        def compare(bb: "Blackboard | None") -> bool:
            left_val = first(bb)
            for cop, right_fn in rest:
                right_val = right_fn(bb)
                if not cop(left_val, right_val):
                    return False
                left_val = right_val
            return True
        return compare

    raise ExpressionError(
        f"{source!r}: {type(node).__name__} is not allowed in a precondition "
        f"(only comparisons, logic, arithmetic, literals and blackboard keys)"
    )
