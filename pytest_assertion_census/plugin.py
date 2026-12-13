"""pytest plugin: count the assertions each test actually runs."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import pytest

from . import __version__
from ._inspect import read_test_code

REPORT_ATTR = "assertion_census"
LISTED = 20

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


def pytest_configure(config: pytest.Config) -> None:
    if not (config.getoption("census") or config.getoption("census_json")):
        return
    if config.getoption("assertmode") != "rewrite":
        raise pytest.UsageError("--census needs pytest's assert rewriting; remove --assert=plain.")
    if not config.getini("enable_assertion_pass_hook"):
        raise pytest.UsageError(HOOK_OFF)
    config.pluginmanager.register(Census(config), "assertion-census")


@dataclass
class Record:
    nodeid: str
    outcome: str
    assertions: int
    has_assert: bool
    measured: bool
    other_checks: list[str]

    @property
    def verdict(self) -> str:
        if not self.measured:
            return "not measured"
        if self.assertions:
            return "counted"
        if self.other_checks:
            return "other checks"
        return "no assertion"


class Census:
    def __init__(self, config: pytest.Config) -> None:
        self.config = config
        self.counts: dict[str, int] = {}
        self.outcomes: dict[str, str] = {}
        self.records: dict[str, Record] = {}

    # Counting runs where the test runs: in the main process or an xdist worker.

    @pytest.hookimpl
    def pytest_assertion_pass(self, item: pytest.Item) -> None:
        self.counts[item.nodeid] = self.counts.get(item.nodeid, 0) + 1

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call: pytest.CallInfo):
        outcome = yield
        report = outcome.get_result()
        if report.when != "teardown":
            return
        facts = read_test_code(getattr(item, "function", None))
        setattr(report, REPORT_ATTR, {
            "assertions": self.counts.pop(item.nodeid, 0),
            "has_assert": facts.has_assert,
            "measured": facts.measured,
            "other_checks": list(facts.other_checks),
        })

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
        by_verdict = {v: 0 for v in ("counted", "no assertion", "other checks", "not measured")}
        for record in passed:
            by_verdict[record.verdict] += 1
        return {
            "passed_tests": len(passed),
            "assertions": sum(r.assertions for r in passed),
            **{key.replace(" ", "_"): value for key, value in by_verdict.items()},
        }

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        path = self.config.getoption("census_json")
        if not path or hasattr(self.config, "workerinput"):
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

        empty = [r for r in passed if r.verdict == "no assertion"]
        if empty:
            tr.write_line("")
            tr.write_line(f"{len(empty)} passed without running any assertion:", yellow=True, bold=True)
            for record in empty if verbose else empty[:LISTED]:
                note = "   (has asserts, none ran)" if record.has_assert else ""
                tr.write_line(f"  {record.nodeid}{note}")
            if not verbose and len(empty) > LISTED:
                tr.write_line(f"  ... and {len(empty) - LISTED} more (-v lists all)")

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
