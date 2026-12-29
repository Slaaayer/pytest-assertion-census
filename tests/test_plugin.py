"""End-to-end tests: each one runs pytest in a subprocess with the plugin."""

from __future__ import annotations

import json
import os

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
            total = 2
            assert total == 2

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


def test_asserts_inside_installed_packages_do_not_count(pytester):
    # pytest rewrites installed pytest plugins too (Hypothesis, anyio, ...):
    # their internal asserts would otherwise count for the running test.
    lib = pytester.mkdir("site-packages")
    (lib / "fakeplugin.py").write_text("def run():\n    x = 1\n    assert x == 1\n")
    pytester.makeconftest(f"""
        import sys
        import pytest

        sys.path.insert(0, {str(lib)!r})
        pytest.register_assert_rewrite("fakeplugin")

        def pytest_sessionstart(session):
            census = session.config.pluginmanager.get_plugin("assertion-census")
            census.library_dirs = ({os.path.join(os.path.realpath(lib), "")!r},)
    """)
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import fakeplugin

        def test_only_the_library_asserts():
            fakeplugin.run()

        def test_own_assert():
            fakeplugin.run()
            y = 2
            assert y == 2
    """)
    data = census(pytester)
    assert data["by_name"]["test_only_the_library_asserts"]["verdict"] == "no assertion"
    assert data["by_name"]["test_own_assert"]["assertions"] == 1


def test_a_test_that_removes_sys_getframe_still_passes(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        import sys

        def test_a(monkeypatch):
            monkeypatch.delattr(sys, "_getframe")
            x = 1
            assert x == 1
    """)
    result = run(pytester, "--census")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["1 passed tests, 1 assertions passed"])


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
    pytester.makepyfile("""
        def test_a():
            total = 2
            assert total == 2
            assert total is not None
    """)
    data = census(pytester)
    assert data["tool"] == "pytest-assertion-census"
    assert data["summary"] == {
        "passed_tests": 1,
        "assertions": 2,
        "counted": 1,
        "shallow": 0,
        "no_assertion": 0,
        "other_checks": 0,
        "not_measured": 0,
        "checks": {
            "value": 1,
            "predicate": 0,
            "non-empty": 0,
            "existence": 1,
            "status": 0,
            "constant": 0,
            "unparsed": 0,
        },
    }
    assert data["tests"][0] == {
        "nodeid": "test_json_file.py::test_a",
        "outcome": "passed",
        "assertions": 2,
        "has_assert": True,
        "measured": True,
        "other_checks": [],
        "checks": {"value": 1, "existence": 1},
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


# ── what the assertions check ─────────────────────────────────────────────────


@pytest.mark.parametrize(("expr", "kind"), [
    ("total == 42", "value"),
    ("a < b", "value"),
    ("0 < a < b", "value"),
    ("len(items) == 3", "value"),
    ("user.name.startswith('A')", "predicate"),
    ("all(i.valid for i in items)", "predicate"),
    ("len(items) > 0", "non-empty"),
    ("len(items) >= 1", "non-empty"),
    ("len(items)", "non-empty"),
    ("items != []", "non-empty"),
    ("user", "existence"),
    ("not errors", "existence"),
    ("user is not None", "existence"),
    ("'id' in body", "existence"),
    ("isinstance(body, dict)", "existence"),
    ("r.status_code == 200", "status"),
    ("response.ok", "status"),
    ("True", "constant"),
    ("1 + 1 == 2", "constant"),
    ("r.ok and body == {'id': 1}", "value"),
    ("user or fallback == 3", "existence"),
    ("(\n    total\n    == 42\n)", "value"),
    ("'a' in d; assert len(d) > 0", "unparsed"),
    ("state in {'open', 'closed'}", "value"),
    ("not r.ok", "status"),
    ("not is_valid_cidr(value)", "predicate"),
    ("r.history[0].is_redirect", "predicate"),
    ("inspect.isabstract(C)", "predicate"),
    ("next(iter(r))", "existence"),
    ("hash(C(1))", "existence"),
    ("200 == r.status_code", "status"),
    ("exc.request.url.path == f'/status/{status_code}'", "value"),
    ("'not found' in str(exc_info.value)", "value"),
    ("'username=\"Mufasa\"' in headers['Authorization']", "value"),
    ("b'Authorization:' not in raw", "value"),
    ("expected in r.text", "value"),
    ("'Content-Length' in r.headers", "existence"),
    ("'Cookie' in r.json()['headers']", "existence"),
])
def test_classify(expr, kind):
    from pytest_assertion_census._strength import classify

    assert classify(expr) == kind


def test_shallow_tests_are_listed_with_what_they_checked(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        class Response:
            status_code = 200
            body = {"id": 1}

        def test_status_only():
            r = Response()
            assert r.status_code == 200
            assert r.body

        def test_checks_the_body():
            r = Response()
            assert r.status_code == 200
            assert r.body == {"id": 1}
    """)
    result = run(pytester, "--census")
    result.stdout.fnmatch_lines([
        "2 passed tests, 4 assertions passed",
        "  1 value, 1 existence, 2 status",
        "1 passed without comparing anything with an expected value:",
        "  *::test_status_only   (existence, status)",
    ])
    assert "test_checks_the_body" not in result.stdout.str().split("assertion census")[1]


def test_asserts_in_one_line_are_counted_but_unparsed(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    x = 1; assert x; assert x == 1\n")
    record = census(pytester)["by_name"]["test_a"]
    assert record["checks"] == {"unparsed": 2}
    assert record["verdict"] == "counted"


# ── JUnit properties ──────────────────────────────────────────────────────────


def test_junit_properties(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        def test_a():
            total = 2
            assert total == 2
            assert total

        def test_b():
            pass
    """)
    run(pytester, "--census-junit", "--junitxml", "out.xml").assert_outcomes(passed=2)
    xml = (pytester.path / "out.xml").read_text()
    assert '<property name="census.assertions" value="2" />' in xml
    assert '<property name="census.value" value="1" />' in xml
    assert '<property name="census.existence" value="1" />' in xml
    assert '<property name="census.verdict" value="counted" />' in xml
    assert '<property name="census.verdict" value="no assertion" />' in xml


def test_no_junit_properties_without_the_flag(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    assert 1\n")
    run(pytester, "--census", "--junitxml", "out.xml").assert_outcomes(passed=1)
    assert "census." not in (pytester.path / "out.xml").read_text()


def test_junit_properties_with_xdist(pytester):
    pytest.importorskip("xdist")
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    x = 1\n    assert x == 1\n")
    run(pytester, "--census-junit", "--junitxml", "out.xml", "-n", "2")
    assert '<property name="census.value" value="1" />' in (pytester.path / "out.xml").read_text()


# ── failing the run ───────────────────────────────────────────────────────────


def test_fail_on_no_assertion(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("""
        def test_checked():
            x = 1
            assert x == 1

        def test_empty():
            pass
    """)
    result = run(pytester, "--census-fail-on", "no-assertion")
    result.assert_outcomes(passed=2)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["--census-fail-on: 1 passed tests are no assertion; the run fails."])


def test_fail_on_passes_when_no_test_matches(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    x = 1\n    assert x == 1\n")
    result = run(pytester, "--census-fail-on", "no-assertion,shallow")
    assert result.ret == pytest.ExitCode.OK
    assert "--census-fail-on" not in result.stdout.str()


def test_fail_on_keeps_a_failing_run_failing(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    pass\n\ndef test_b():\n    assert 0\n")
    result = run(pytester, "--census-fail-on", "no-assertion")
    assert result.ret == pytest.ExitCode.TESTS_FAILED


def test_fail_on_unknown_verdict_is_a_usage_error(pytester):
    pytester.makeini(HOOK_ON)
    pytester.makepyfile("def test_a():\n    assert 1\n")
    result = run(pytester, "--census-fail-on", "nothing")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*unknown verdict nothing*no-assertion*"])
