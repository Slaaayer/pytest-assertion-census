"""End-to-end tests: each one runs pytest in a subprocess with the plugin."""

from __future__ import annotations

import json

import pytest

pytest_plugins = "pytester"

HOOK_ON = "[pytest]\nenable_assertion_pass_hook = true\n"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("COLUMNS", "120")
    for var in ("PYTEST_ADDOPTS", "PYTHONDONTWRITEBYTECODE"):
        monkeypatch.delenv(var, raising=False)


def run(pytester: pytest.Pytester, *args: str) -> pytest.RunResult:
    return pytester.runpytest_subprocess("-p", "no:cacheprovider", *args)


def census(pytester: pytest.Pytester, *args: str) -> dict:
    """Run with --census-json and return the JSON, keyed by test name."""
    path = pytester.path / "census.json"
    run(pytester, "--census-json", str(path), *args)
    data = json.loads(path.read_text())
    data["by_name"] = {t["nodeid"].split("::")[-1]: t for t in data["tests"]}
    return data


# ── switching it on ───────────────────────────────────────────────────────────


def test_inactive_without_flag(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    assert 1\n")
    result = run(pytester)
    result.assert_outcomes(passed=1)
    assert "assertion census" not in result.stdout.str()


def test_hook_off_is_a_usage_error_with_the_fix(pytester):
    pytester.makepyfile("def test_a():\n    assert 1\n")
    result = run(pytester, "--census")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*enable_assertion_pass_hook = true*", "*-pytest-*.pyc*"])


def test_hook_can_be_turned_on_from_the_command_line(pytester):
    pytester.makepyfile("def test_a():\n    assert 1\n")
    result = run(pytester, "--census", "-o", "enable_assertion_pass_hook=true")
    result.stdout.fnmatch_lines(["*assertion census*", "1 passed tests, 1 assertions passed"])


def test_plain_assert_mode_is_a_usage_error(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    assert 1\n")
    result = run(pytester, "--census", "--assert=plain")
    assert result.ret == pytest.ExitCode.USAGE_ERROR


# ── counting ──────────────────────────────────────────────────────────────────


def test_counts_each_assert_that_runs(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        def test_two():
            x = 3
            assert x > 1
            assert x == 3

        def test_in_a_loop():
            for i in range(4):
                assert i >= 0

        def test_none():
            x = 3
    """)
    data = census(pytester)
    by_name = data["by_name"]
    assert by_name["test_two"]["assertions"] == 2
    assert by_name["test_in_a_loop"]["assertions"] == 4
    assert by_name["test_none"]["assertions"] == 0
    assert by_name["test_none"]["verdict"] == "no assertion"
    assert data["summary"]["assertions"] == 6
    assert data["summary"]["no_assertion"] == 1


def test_lists_the_tests_that_passed_without_an_assertion(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        def test_checked():
            assert 1 + 1 == 2

        def test_no_assert():
            x = 3

        def test_asserts_never_reached():
            for item in []:
                assert item
    """)
    result = run(pytester, "--census")
    result.assert_outcomes(passed=3)
    result.stdout.fnmatch_lines([
        "*assertion census*",
        "3 passed tests, 1 assertions passed",
        "2 passed without running any assertion:",
        "*::test_asserts_never_reached   (has asserts, none ran)",
        "*::test_no_assert",
    ])
    assert "test_checked" not in result.stdout.str().split("assertion census")[1]


def test_parametrized_cases_are_counted_separately(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import pytest

        @pytest.mark.parametrize("n", [0, 2])
        def test_n(n):
            for i in range(n):
                assert i < n
    """)
    data = census(pytester)
    assert data["by_name"]["test_n[0]"]["assertions"] == 0
    assert data["by_name"]["test_n[2]"]["assertions"] == 2


def test_asserts_in_fixtures_and_conftest_count_for_the_test(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makeconftest("""
        import pytest

        @pytest.fixture
        def user():
            u = {"name": "bob"}
            assert u["name"]
            yield u
            assert u["name"] == "bob"
    """)
    pytester.makepyfile("def test_a(user):\n    assert user['name'] == 'bob'\n")
    assert census(pytester)["by_name"]["test_a"]["assertions"] == 3


def test_only_passed_tests_are_judged(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import pytest

        def test_fails():
            assert 1 == 2

        @pytest.mark.skip
        def test_skipped():
            pass

        @pytest.mark.xfail
        def test_xfails():
            assert 0

        def test_ok():
            pass
    """)
    data = census(pytester)
    outcomes = {name: t["outcome"] for name, t in data["by_name"].items()}
    assert outcomes == {
        "test_fails": "failed",
        "test_skipped": "skipped",
        "test_xfails": "xfailed",
        "test_ok": "passed",
    }
    assert data["summary"]["passed_tests"] == 1
    assert data["summary"]["no_assertion"] == 1


def test_failing_fixture_is_an_error(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import pytest

        @pytest.fixture
        def broken():
            raise RuntimeError

        def test_a(broken):
            pass
    """)
    assert census(pytester)["by_name"]["test_a"]["outcome"] == "error"


# ── checks that are not plain asserts ─────────────────────────────────────────


def test_other_checks_are_reported_apart(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import unittest
        from unittest import mock

        import pytest

        def test_raises():
            with pytest.raises(ZeroDivisionError):
                1 / 0

        def test_mock():
            m = mock.Mock()
            m(1)
            m.assert_called_once_with(1)

        class TestCase(unittest.TestCase):
            def test_unittest(self):
                self.assertEqual(1, 1)
    """)
    data = census(pytester)
    for name in ("test_raises", "test_mock", "test_unittest"):
        assert data["by_name"][name]["verdict"] == "other checks", name
    assert data["by_name"]["test_raises"]["other_checks"] == ["pytest.raises"]
    assert data["summary"]["no_assertion"] == 0

    result = run(pytester, "--census")
    result.stdout.fnmatch_lines([
        "3 checked only through calls this version does not count: "
        "assert* methods (unittest, mock), pytest.raises",
    ])


# ── never report a wrong zero ─────────────────────────────────────────────────


def test_test_from_a_module_pytest_does_not_rewrite_is_not_measured(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile(helpers="def test_shared():\n    x = 2\n    assert x == 2\n")
    pytester.makepyfile("from helpers import test_shared\n")
    pytester.syspathinsert()
    data = census(pytester)
    record = data["by_name"]["test_shared"]
    assert record["verdict"] == "not measured"
    assert data["summary"]["no_assertion"] == 0


def test_module_cached_before_the_hook_was_on_is_not_measured(pytester):
    pytester.makepyfile("def test_a():\n    assert 1 + 1 == 2\n")
    run(pytester).assert_outcomes(passed=1)  # caches the rewrite without the hook
    assert list(pytester.path.glob("__pycache__/*-pytest-*.pyc"))

    pytester.makeini(HOOK_ON)
    result = run(pytester, "--census")
    result.stdout.fnmatch_lines([
        "1 not measured: their asserts do not report passes.",
        "*-pytest-*.pyc' -delete*",
    ])
    assert "passed without running any assertion" not in result.stdout.str()


# ── output ────────────────────────────────────────────────────────────────────


def test_long_lists_are_cut_unless_verbose(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import pytest

        @pytest.mark.parametrize("n", range(25))
        def test_empty(n):
            pass
    """)
    result = run(pytester, "--census")
    result.stdout.fnmatch_lines(["*... and 5 more (-v lists all)"])
    assert "more (-v lists all)" not in run(pytester, "--census", "-v").stdout.str()


def test_json_file(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    assert 1\n")
    data = census(pytester)
    assert data["tool"] == "pytest-assertion-census"
    assert data["summary"] == {
        "passed_tests": 1,
        "assertions": 1,
        "counted": 1,
        "no_assertion": 0,
        "other_checks": 0,
        "not_measured": 0,
    }
    assert data["tests"][0] == {
        "nodeid": "test_json_file.py::test_a",
        "outcome": "passed",
        "assertions": 1,
        "has_assert": True,
        "measured": True,
        "other_checks": [],
        "verdict": "counted",
    }


def test_xdist_gives_the_same_counts(pytester):
    pytest.importorskip("xdist")
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import pytest

        @pytest.mark.parametrize("n", range(6))
        def test_n(n):
            for i in range(n):
                assert i < n
    """)
    data = census(pytester, "-n", "2")
    assert data["summary"]["assertions"] == 15
    assert data["summary"]["no_assertion"] == 1
    assert data["by_name"]["test_n[5]"]["assertions"] == 5
