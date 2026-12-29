# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.1] - 2026-12-29

Found by running the census on the test suites of requests, httpx and attrs.

### Fixed
- Asserts inside installed packages no longer count. pytest rewrites every
  module of an installed pytest plugin, so the internal asserts of Hypothesis
  (1.19 million in attrs' suite) and anyio counted for the running test, and
  a test that asserted nothing but used anyio was reported as counted.
- A test that removes `sys._getframe` no longer fails because of the plugin.

### Changed
- `x in {...}` with literal expected values, and a search for text
  (`"not found" in str(e)`, `expected in r.text`, `"a b" in s`), count as
  **value** instead of **existence**.
- **predicate** needs a name that asks a question (`is_*`, `has_*`,
  `startswith`, `all`, ...); the truth of any other call counts as
  **existence**. `r.is_redirect` counts as **predicate**.
- **status** needs the status to be the checked value: `r.status_code == 200`,
  not `url.path == f"/status/{status_code}"`.

## [0.2.0] - 2026-12-28

### Added
- Each passed assert is sorted by what it checks, parsed from its text with
  `ast`: value, predicate, non-empty, existence, status, constant, unparsed.
  The summary shows the totals; the JSON has them per test.
- Verdict **shallow**: asserts passed, but none compared the result with a
  value or called a predicate. Listed in the summary with what they checked.
- `--census-junit`: each test's count, verdict and kinds as `<property>`
  elements in the `--junitxml` report.
- `--census-fail-on VERDICTS`: exit code 1 when a passed test gets one of the
  given verdicts (`shallow`, `no-assertion`, `other-checks`, `not-measured`).

### Changed
- Tests whose asserts only checked a status, existence, non-emptiness or a
  constant are now **shallow** instead of **counted**.
- JSON: `summary` gains `shallow` and `checks`; each test gains `checks`.

## [0.1.0] - 2026-12-13

### Added
- `--census`: counts the `assert` statements each test runs, through pytest's
  `pytest_assertion_pass` hook, and lists the passed tests that ran none.
- `--census-json PATH`: the count, outcome and verdict of every test as JSON.
- Verdicts: counted, no assertion, other checks (`pytest.raises`, unittest,
  mock, `expect()`, pytest-check), not measured.
- Tests rewritten before `enable_assertion_pass_hook` was on, or not rewritten
  at all, are reported as not measured instead of as zeros.
- A usage error with the fix when the hook setting is off.
- pytest-xdist support.
