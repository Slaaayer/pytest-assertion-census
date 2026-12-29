"""Sort a passed assert into what kind of thing it checked, from its source text.

pytest gives the pass hook the text of the asserted expression. Parsing it
with ``ast`` tells a status check (``r.status_code == 200``) from a presence
check (``x is not None``) from a comparison with an expected value
(``total == 42``). This reads the expression only: it cannot know whether the
expected value is right.
"""

from __future__ import annotations

import ast
import re
from functools import lru_cache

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
# A call is a predicate when its name says it answers a question; any other
# call in an assert only checks that its result is truthy.
PREDICATE_CALLS = frozenset({
    "all", "any", "startswith", "endswith", "exists", "match", "fullmatch", "search",
    "isdisjoint", "issubset", "issuperset",
})
PREDICATE_CALL_PREFIXES = ("is", "has_", "should_", "can_", "contains", "equal")
PREDICATE_ATTR_PREFIXES = ("is_", "has_")
TEXT_CALLS = frozenset({"str", "repr", "format_exc"})
TEXT_ATTRS = frozenset({"text", "content", "message", "stdout", "stderr", "output"})
KEY = re.compile(r"[\w.-]*")
EMPTY_LITERALS = (ast.List, ast.Dict, ast.Tuple, ast.Set)


@lru_cache(maxsize=4096)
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
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _category(expr.operand)
    if isinstance(expr, ast.Compare):
        if any(map(_is_status, [expr.left, *expr.comparators])):
            return STATUS
        return _comparison(expr)
    if _is_status(expr):
        return STATUS
    if isinstance(expr, ast.Call):
        if _is_len(expr):
            return NON_EMPTY
        name = _name(expr.func)
        if name in PRESENCE_CALLS:
            return EXISTENCE
        if name in PREDICATE_CALLS or name.startswith(PREDICATE_CALL_PREFIXES):
            return PREDICATE
        return EXISTENCE
    if _name(expr).startswith(PREDICATE_ATTR_PREFIXES):
        return PREDICATE
    return EXISTENCE


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _is_status(node: ast.expr) -> bool:
    """The checked value itself is a status: ``r.status_code``, ``r.ok``, ``status``."""
    return _name(node) in STATUS_NAMES


def _comparison(expr: ast.Compare) -> str:
    if len(expr.ops) != 1:
        return VALUE
    left, op, right = expr.left, expr.ops[0], expr.comparators[0]
    if isinstance(op, (ast.In, ast.NotIn)):
        # "x in (1, 2)" compares with expected values and "'not found' in str(e)"
        # looks for expected text; "key in body" only checks presence.
        if isinstance(right, EMPTY_LITERALS) or _searches_text(left, right):
            return VALUE
        return EXISTENCE
    if isinstance(op, (ast.Is, ast.IsNot)) and _is_none(right):
        return EXISTENCE
    if _is_len(left) and _says_non_empty(op, right):
        return NON_EMPTY
    if isinstance(op, ast.NotEq) and _is_empty(right):
        return NON_EMPTY
    return VALUE


def _searches_text(left: ast.expr, right: ast.expr) -> bool:
    if isinstance(right, ast.Call) and _name(right.func) in TEXT_CALLS:
        return True
    if _name(right) in TEXT_ATTRS:
        return True
    # A key looks like "id" or "Content-Length"; "already exists" is text.
    if isinstance(left, ast.Constant) and isinstance(left.value, (str, bytes)):
        text = left.value.decode("latin-1") if isinstance(left.value, bytes) else left.value
        return KEY.fullmatch(text) is None
    return False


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
