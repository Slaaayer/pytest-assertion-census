"""Read a test function's bytecode to tell how its checks can be counted.

pytest rewrites the ``assert`` statements of test modules. A rewritten assert
calls the helper ``_format_explanation``; when ``enable_assertion_pass_hook``
was on at rewrite time it also calls ``_check_if_assertion_pass_impl``. pytest
caches rewritten modules without recording that setting, so a module rewritten
before the setting was turned on keeps asserts that never report a pass. These
names tell the two cases apart without running the test.
"""

from __future__ import annotations

import dis
import inspect
import opcode
import os
import site
import sys
import sysconfig
import types
from dataclasses import dataclass

REWRITTEN_ASSERT = "_format_explanation"
PASS_HOOK = "_check_if_assertion_pass_impl"

# Names whose presence means the test checks something without a plain assert.
OTHER_CHECKS = {
    "raises": "pytest.raises",
    "warns": "pytest.warns",
    "deprecated_call": "pytest.deprecated_call",
    "fail": "pytest.fail",
    "expect": "expect()",
    "check": "pytest-check",
}


@dataclass(frozen=True)
class CodeFacts:
    has_assert: bool
    """The test's own code contains at least one ``assert`` statement."""
    measured: bool
    """Every ``assert`` in the test's own code reports its passes."""
    other_checks: tuple[str, ...]
    """Checks this version does not count: pytest.raises, unittest, mock, ..."""


UNKNOWN = CodeFacts(has_assert=False, measured=True, other_checks=())


# A plain `assert` loads AssertionError with its own opcode up to Python 3.13,
# and from 3.14 with LOAD_COMMON_CONSTANT, whose argument indexes this table.
_COMMON_CONSTANTS = getattr(opcode, "_common_constants", [AssertionError])
_ASSERTION_ERROR_INDEX = (
    _COMMON_CONSTANTS.index(AssertionError) if AssertionError in _COMMON_CONSTANTS else 0
)


def _loads_assertion_error(ins: dis.Instruction) -> bool:
    if ins.opname == "LOAD_ASSERTION_ERROR":
        return True
    return ins.opname == "LOAD_COMMON_CONSTANT" and ins.arg == _ASSERTION_ERROR_INDEX


def _code_objects(code: types.CodeType):
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _code_objects(const)


def read_test_code(function: object) -> CodeFacts:
    function = inspect.unwrap(function) if callable(function) else function
    code = getattr(function, "__code__", None)
    if code is None:
        return UNKNOWN

    names: set[str] = set()
    plain_assert = False
    for each in _code_objects(code):
        names.update(each.co_names)
        if not plain_assert:
            plain_assert = any(map(_loads_assertion_error, dis.get_instructions(each)))

    rewritten = REWRITTEN_ASSERT in names
    hooked = PASS_HOOK in names
    other = {label for name, label in OTHER_CHECKS.items() if name in names}
    if any(name.startswith("assert") for name in names):
        other.add("assert* methods (unittest, mock)")

    return CodeFacts(
        has_assert=rewritten or plain_assert,
        measured=not plain_assert and (hooked or not rewritten),
        other_checks=tuple(sorted(other)),
    )


# pytest also rewrites the modules of installed pytest plugins (every module of
# a distribution with a pytest11 entry point), so the internal asserts of
# Hypothesis, anyio, ... report passes too, for whichever test is running.
# Only asserts written outside installed packages belong to the test.

_PASS_CALLER = "_call_assertion_pass"
# Taken at import: a test may remove or patch sys._getframe while it runs.
_getframe = getattr(sys, "_getframe", None)


def assert_filename() -> str | None:
    """File of the assert that is reporting a pass, read from the call stack."""
    if _getframe is None:
        return None
    frame = _getframe(1)
    while frame is not None:
        if frame.f_code.co_name == _PASS_CALLER and frame.f_back is not None:
            return frame.f_back.f_code.co_filename
        frame = frame.f_back
    return None


def installed_dirs() -> tuple[str, ...]:
    """Directories where installed packages live, for the running interpreter."""
    paths = sysconfig.get_paths()
    dirs = {paths["purelib"], paths["platlib"], *site.getsitepackages()}
    user = site.getusersitepackages()
    if isinstance(user, str):
        dirs.add(user)
    return tuple(os.path.join(os.path.realpath(d), "") for d in dirs if d)


def is_installed(filename: str, dirs: tuple[str, ...]) -> bool:
    return os.path.realpath(filename).startswith(dirs)
