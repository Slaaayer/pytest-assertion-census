"""pytest plugin: count the assertions each test actually runs."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pytest

from . import __version__
from ._inspect import assert_filename, installed_dirs, is_installed, read_test_code
from ._strength import CATEGORIES, SHALLOW, classify

REPORT_ATTR = "assertion_census"
LISTED = 20
VERDICTS = ("counted", "shallow", "no assertion", "other checks", "not measured")
FAIL_ON = {verdict.replace(" ", "-"): verdict for verdict in VERDICTS if verdict != "counted"}

HOOK_OFF = """\
--census needs pytest's assertion pass hook, which is off.
Turn it on in your pytest configuration:

    [pytest]
    enable_assertion_pass_hook = true

or for one run: pytest --census -o enable_assertion_pass_hook=true

pytest caches rewritten test modules without this setting, so delete that
cache once after turning it on:

    find . -name '*-pytest-*.pyc' -delete"""


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("assertion-census")
    group.addoption(
        "--census",
        action="store_true",
        help="Count the assertions each test runs and list the tests that passed without any.",
    )
    group.addoption(
        "--census-json",
        metavar="PATH",
        help="Write the count of every test to PATH as JSON. Implies --census.",
    )
    group.addoption(
        "--census-junit",
        action="store_true",
        help="Add each test's counts to the JUnit XML report as properties. Implies --census.",
    )
    group.addoption(
        "--census-fail-on",
        metavar="VERDICTS",
        help="Fail the run when a passed test gets one of these comma-separated verdicts: "
        + ", ".join(FAIL_ON) + ". Implies --census.",
    )


def pytest_configure(config: pytest.Config) -> None:
    options = ("census", "census_json", "census_junit", "census_fail_on")
    if not any(config.getoption(name) for name in options):
        return
    fail_on = _parse_fail_on(config.getoption("census_fail_on"))
    if config.getoption("assertmode") != "rewrite":
        raise pytest.UsageError("--census needs pytest's assert rewriting; remove --assert=plain.")
    if not config.getini("enable_assertion_pass_hook"):
        raise pytest.UsageError(HOOK_OFF)
    config.pluginmanager.register(Census(config, fail_on), "assertion-census")


def _parse_fail_on(value: str | None) -> frozenset[str]:
    names = [name.strip() for name in (value or "").split(",") if name.strip()]
    unknown = [name for name in names if name not in FAIL_ON]
    if unknown:
        raise pytest.UsageError(
            f"--census-fail-on: unknown verdict {', '.join(unknown)}; "
            f"choose from {', '.join(FAIL_ON)}."
        )
    return frozenset(FAIL_ON[name] for name in names)


@dataclass
class Record:
    nodeid: str
    outcome: str
    assertions: int
    has_assert: bool
    measured: bool
    other_checks: list[str]
    checks: dict[str, int] = field(default_factory=dict)
    """Passed assertions by kind: value, predicate, non-empty, existence, ..."""

    @property
    def verdict(self) -> str:
        if not self.measured:
            return "not measured"
        if self.assertions:
            return "shallow" if set(self.checks) <= SHALLOW else "counted"
        if self.other_checks:
            return "other checks"
        return "no assertion"


class Census:
    def __init__(self, config: pytest.Config, fail_on: frozenset[str] = frozenset()) -> None:
        self.config = config
        self.fail_on = fail_on
        self.failing: list[Record] = []
        self.counts: dict[str, Counter[str]] = {}
        self.library_dirs = installed_dirs()
        """Asserts in files under these directories are not the test's: not counted."""
        self._files: dict[str, bool] = {}
        self.outcomes: dict[str, str] = {}
        self.records: dict[str, Record] = {}

    # Counting runs where the test runs: in the main process or an xdist worker.

    @pytest.hookimpl
    def pytest_assertion_pass(self, item: pytest.Item, orig: str) -> None:
        filename = assert_filename()
        # Tests run from an installed package (--pyargs) keep every assert.
        if filename is not None and self._installed(filename) and not self._installed(str(item.path)):
            return
        self.counts.setdefault(item.nodeid, Counter())[classify(orig)] += 1

    def _installed(self, filename: str) -> bool:
        known = self._files.get(filename)
        if known is None:
            known = self._files[filename] = is_installed(filename, self.library_dirs)
        return known

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call: pytest.CallInfo):
        outcome = yield
        report = outcome.get_result()
        if report.when != "teardown":
            return
        facts = read_test_code(getattr(item, "function", None))
        checks = self.counts.pop(item.nodeid, Counter())
        census = {
            "assertions": sum(checks.values()),
            "has_assert": facts.has_assert,
            "measured": facts.measured,
            "other_checks": list(facts.other_checks),
            "checks": {kind: checks[kind] for kind in CATEGORIES if checks[kind]},
        }
        setattr(report, REPORT_ATTR, census)
        if self.config.getoption("census_junit"):
            record = Record(nodeid=item.nodeid, outcome="", **census)
            report.user_properties = [*report.user_properties, *_properties(record)]

    # Reports reach the main process, also from xdist workers: collect there.

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.failed and report.when != "call":
            self.outcomes[report.nodeid] = "error"
        elif report.when == "setup" and report.skipped:
            self.outcomes[report.nodeid] = "skipped"
        elif report.when == "call":
            xfail = hasattr(report, "wasxfail")
            if report.passed:
                self.outcomes[report.nodeid] = "xpassed" if xfail else "passed"
            elif report.skipped:
                self.outcomes[report.nodeid] = "xfailed" if xfail else "skipped"
            else:
                self.outcomes[report.nodeid] = "failed"

        census = getattr(report, REPORT_ATTR, None)
        if report.when == "teardown" and census is not None:
            self.records[report.nodeid] = Record(
                nodeid=report.nodeid,
                outcome=self.outcomes.pop(report.nodeid, "not run"),
                **census,
            )

    def passed(self) -> list[Record]:
        return [r for r in self.records.values() if r.outcome == "passed"]

    def summary(self) -> dict[str, int]:
        passed = self.passed()
        by_verdict = dict.fromkeys(VERDICTS, 0)
        by_kind = dict.fromkeys(CATEGORIES, 0)
        for record in passed:
            by_verdict[record.verdict] += 1
            for kind, count in record.checks.items():
                by_kind[kind] += count
        return {
            "passed_tests": len(passed),
            "assertions": sum(r.assertions for r in passed),
            **{key.replace(" ", "_"): value for key, value in by_verdict.items()},
            "checks": by_kind,
        }

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if hasattr(self.config, "workerinput"):
            return
        self.failing = sorted(
            (r for r in self.passed() if r.verdict in self.fail_on), key=lambda r: r.nodeid
        )
        if self.failing and session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
        path = self.config.getoption("census_json")
        if not path:
            return
        data = {
            "tool": "pytest-assertion-census",
            "version": __version__,
            "summary": self.summary(),
            "tests": [
                {**asdict(r), "verdict": r.verdict}
                for r in sorted(self.records.values(), key=lambda r: r.nodeid)
            ],
        }
        Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def pytest_terminal_summary(self, terminalreporter) -> None:
        if hasattr(self.config, "workerinput"):
            return
        tr = terminalreporter
        summary = self.summary()
        passed = sorted(self.passed(), key=lambda r: r.nodeid)
        verbose = self.config.getoption("verbose") > 0

        tr.write_sep("=", "assertion census")
        tr.write_line(
            f"{summary['passed_tests']} passed tests, "
            f"{summary['assertions']} assertions passed"
        )
        kinds = [f"{count} {kind}" for kind, count in summary["checks"].items() if count]
        if kinds:
            tr.write_line("  " + ", ".join(kinds))

        empty = [r for r in passed if r.verdict == "no assertion"]
        if empty:
            tr.write_line("")
            tr.write_line(f"{len(empty)} passed without running any assertion:", yellow=True, bold=True)
            for record in empty if verbose else empty[:LISTED]:
                note = "   (has asserts, none ran)" if record.has_assert else ""
                tr.write_line(f"  {record.nodeid}{note}")
            if not verbose and len(empty) > LISTED:
                tr.write_line(f"  ... and {len(empty) - LISTED} more (-v lists all)")

        shallow = [r for r in passed if r.verdict == "shallow"]
        if shallow:
            tr.write_line("")
            tr.write_line(
                f"{len(shallow)} passed without comparing anything with an expected value:",
                yellow=True,
            )
            for record in shallow if verbose else shallow[:LISTED]:
                kinds = ", ".join(record.checks)
                tr.write_line(f"  {record.nodeid}   ({kinds})")
            if not verbose and len(shallow) > LISTED:
                tr.write_line(f"  ... and {len(shallow) - LISTED} more (-v lists all)")

        other = [r for r in passed if r.verdict == "other checks"]
        if other:
            kinds = sorted({kind for r in other for kind in r.other_checks})
            tr.write_line("")
            tr.write_line(
                f"{len(other)} checked only through calls this version does not count: "
                + ", ".join(kinds)
            )
            if verbose:
                for record in other:
                    tr.write_line(f"  {record.nodeid}")

        unmeasured = [r for r in passed if r.verdict == "not measured"]
        if unmeasured:
            tr.write_line("")
            tr.write_line(
                f"{len(unmeasured)} not measured: their asserts do not report passes.",
                red=True,
                bold=True,
            )
            tr.write_line(
                "  Either the module was rewritten before enable_assertion_pass_hook was on"
            )
            tr.write_line(
                "  (fix: find . -name '*-pytest-*.pyc' -delete), or the test is defined"
            )
            tr.write_line(
                "  in a module pytest does not rewrite (see pytest.register_assert_rewrite)."
            )
            for record in unmeasured if verbose else unmeasured[:LISTED]:
                tr.write_line(f"  {record.nodeid}")

        if self.failing:
            verdicts = ", ".join(sorted({r.verdict for r in self.failing}))
            tr.write_line("")
            tr.write_line(
                f"--census-fail-on: {len(self.failing)} passed tests are {verdicts}; "
                "the run fails.",
                red=True,
                bold=True,
            )


def _properties(record: Record) -> list[tuple[str, object]]:
    return [
        ("census.assertions", record.assertions),
        ("census.verdict", record.verdict),
        *((f"census.{kind}", count) for kind, count in record.checks.items()),
    ]
