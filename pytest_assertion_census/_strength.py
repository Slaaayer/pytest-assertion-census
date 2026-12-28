"""Sort a passed assert into what kind of thing it checked, from its source text.

pytest gives the pass hook the text of the asserted expression. Parsing it
with ``ast`` tells a status check (``r.status_code == 200``) from a presence
check (``x is not None``) from a comparison with an expected value
(``total == 42``). This reads the expression only: it cannot know whether the
expected value is right.
"""

from __future__ import annotations

import ast

CONSTANT = "constant"
STATUS = "status"
EXISTENCE = "existence"
NON_EMPTY = "non-empty"
VALUE = "value"
PREDICATE = "predicate"
UNPARSED = "unparsed"

CATEGORIES = (VALUE, PREDICATE, NON_EMPTY, EXISTENCE, STATUS, CONSTANT, UNPARSED)
"""Every category, from the one that says the most about the result to the least."""

SHALLOW = frozenset({CONSTANT, STATUS, EXISTENCE, NON_EMPTY})
"""Categories that never compare the result with an expected value."""

STATUS_NAMES = frozenset({"status_code", "status", "ok"})
PRESENCE_CALLS = frozenset({"isinstance", "hasattr", "callable", "bool"})
EMPTY_LITERALS = (ast.List, ast.Dict, ast.Tuple, ast.Set)


def classify(orig: str) -> str:
    """Return the category of the assert whose expression text is ``orig``."""
    expr = _parse(orig)
    return UNPARSED if expr is None else _category(expr)


def _parse(orig: str) -> ast.expr | None:
    # The text runs from after "assert" to the end of the statement. On a
    # line with several statements it runs on past the first one: those
    # cannot be told apart and stay unparsed.
    try:
        tree = ast.parse("assert " + orig.strip())
    except SyntaxError:
        return None
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Assert):
        return None
    return tree.body[0].test


def _category(expr: ast.expr) -> str:
    if not any(isinstance(node, ast.Name) for node in ast.walk(expr)):
        return CONSTANT
    if isinstance(expr, ast.BoolOp):
        # "a and b" holds both checks; "a or b" may hold only the weaker one.
        parts = [_category(value) for value in expr.values]
        pick = min if isinstance(expr.op, ast.And) else max
        return pick(parts, key=CATEGORIES.index)
    if _mentions_status(expr):
        return STATUS
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return EXISTENCE
    if isinstance(expr, ast.Compare):
        return _comparison(expr)
    if isinstance(expr, ast.Call):
        if _is_len(expr):
            return NON_EMPTY
        if isinstance(expr.func, ast.Name) and expr.func.id in PRESENCE_CALLS:
            return EXISTENCE
        return PREDICATE
    return EXISTENCE


def _mentions_status(expr: ast.expr) -> bool:
    for node in ast.walk(expr):
        if isinstance(node, ast.Attribute) and node.attr in STATUS_NAMES:
            return True
        if isinstance(node, ast.Name) and node.id in STATUS_NAMES:
            return True
    return False


def _comparison(expr: ast.Compare) -> str:
    if len(expr.ops) != 1:
        return VALUE
    left, op, right = expr.left, expr.ops[0], expr.comparators[0]
    if isinstance(op, (ast.In, ast.NotIn)):
        return EXISTENCE
    if isinstance(op, (ast.Is, ast.IsNot)) and _is_none(right):
        return EXISTENCE
    if _is_len(left) and _says_non_empty(op, right):
        return NON_EMPTY
    if isinstance(op, ast.NotEq) and _is_empty(right):
        return NON_EMPTY
    return VALUE


def _is_len(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len"


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_empty(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return node.value in ("", b"", 0)
    if isinstance(node, ast.Dict):
        return not node.keys
    if isinstance(node, EMPTY_LITERALS):
        return not node.elts
    return False


def _says_non_empty(op: ast.cmpop, right: ast.expr) -> bool:
    if not isinstance(right, ast.Constant) or not isinstance(right.value, int):
        return False
    if isinstance(op, (ast.Gt, ast.NotEq)):
        return right.value == 0
    if isinstance(op, ast.GtE):
        return right.value == 1
    return False
