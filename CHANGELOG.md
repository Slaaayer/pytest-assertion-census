# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
