# pytest-assertion-census

Count the assertions each pytest test **actually runs**, and list the tests
that passed without checking anything.

```
============================ assertion census =============================
1204 passed tests, 3877 assertions passed

23 passed without running any assertion:
  tests/api/test_export.py::test_export_report
  tests/api/test_orders.py::test_bulk_cancel   (has asserts, none ran)
  ...

5 checked only through calls this version does not count: assert* methods (unittest, mock), pytest.raises
```

A green test only tells you nothing failed. A test that never reached an
assertion is green too: an `assert` inside a loop over an empty list, an early
`return`, a forgotten `assert` on the line that matters. Reading the code
can't tell you how many checks run. Counting them at run time can.

---

## Installation

```bash
pip install pytest-assertion-census
```

Python 3.10+, pytest 7+.

## Setup: one setting, once

The plugin uses pytest's `pytest_assertion_pass` hook, which pytest only calls
when this setting is on:

```ini
# pytest.ini (or [tool.pytest.ini_options] in pyproject.toml)
[pytest]
enable_assertion_pass_hook = true
```

pytest caches rewritten test modules **without recording this setting**, so
after turning it on, delete that cache once:

```bash
find . -name '*-pytest-*.pyc' -delete
```

If you forget, the plugin doesn't report wrong zeros: those tests show up as
*not measured*, with this fix.

For a single run without touching the configuration:

```bash
pytest --census -o enable_assertion_pass_hook=true
```

## Usage

```bash
pytest --census                       # summary at the end of the run
pytest --census -v                    # list every test, no cut at 20
pytest --census-json census.json      # per-test counts as JSON (implies --census)
```

Works with pytest-xdist (`-n auto`): counts are made in the workers and
reported once.

## What you get for each test

| Verdict | Meaning |
|---|---|
| **counted** | At least one `assert` passed. The number is in the JSON. |
| **no assertion** | Passed, and no `assert` ran. Marked *(has asserts, none ran)* when the test contains `assert` statements that were never reached. |
| **other checks** | No `assert` ran, but the test checks through calls this version doesn't count yet: `pytest.raises`, `pytest.warns`, `pytest.fail`, unittest's `self.assert*`, mock's `assert_called*`, Playwright's `expect()`, pytest-check. |
| **not measured** | The test's asserts can't report passes: its module was cached before the setting was on, or pytest doesn't rewrite it. |

Only **passed** tests are judged. Failed, skipped and xfailed tests are in the
JSON with their outcome, and left out of the summary.

Asserts in fixtures and `conftest.py` count for the test that uses them.

### JSON

```json
{
  "tool": "pytest-assertion-census",
  "version": "0.1.0",
  "summary": {"passed_tests": 3, "assertions": 6, "counted": 1,
              "no_assertion": 1, "other_checks": 1, "not_measured": 0},
  "tests": [
    {"nodeid": "tests/test_orders.py::test_cancel", "outcome": "passed",
     "assertions": 1, "has_assert": true, "measured": true,
     "other_checks": [], "verdict": "counted"}
  ]
}
```

## Limits

- **Asserts in helper modules** (page objects, step functions, `utils.py`)
  aren't rewritten by pytest, so they aren't counted. A test whose only
  asserts live there is listed as *no assertion*. Register those modules for
  rewriting, before they are imported (e.g. at the top of your root
  `conftest.py`):

  ```python
  import pytest
  pytest.register_assert_rewrite("tests.pages", "tests.helpers")
  ```

- **It counts checks, it doesn't judge them.** `assert response.status_code == 200`
  counts as one assertion, as does a full comparison of the response body. A
  test with many assertions can still check the wrong thing.

## How it knows a zero is real

pytest rewrites the `assert` statements of test modules. The plugin reads each
test function's bytecode: a rewritten assert calls pytest's
`_format_explanation` helper, and one rewritten with the hook on also calls
`_check_if_assertion_pass_impl`. An assert without the second, or a plain
unrewritten assert, means the test's passes can't be seen, so the test is
reported as *not measured* instead of *no assertion*.

## License

MIT
