# pytest-assertion-census

Count the assertions each pytest test **actually runs**, see what kind of
thing they check, and list the tests that passed without checking anything.

```
============================ assertion census =============================
1204 passed tests, 3877 assertions passed
  2410 value, 312 predicate, 188 non-empty, 701 existence, 266 status

41 passed without comparing anything with an expected value:
  tests/api/test_users.py::test_create_user   (existence, status)
  ...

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
pytest --census-junit --junitxml out.xml   # per-test counts as JUnit properties
pytest --census-fail-on no-assertion,shallow   # fail the run if a test gets one of these
```

`--census-junit`, `--census-json` and `--census-fail-on` each turn on `--census`.

Works with pytest-xdist (`-n auto`): counts are made in the workers and
reported once.

## What you get for each test

| Verdict | Meaning |
|---|---|
| **counted** | At least one `assert` passed, and at least one of them compared the result with a value (or called a predicate). |
| **shallow** | Asserts passed, but they only checked a status, that something exists, that something isn't empty, or a constant. |
| **no assertion** | Passed, and no `assert` ran. Marked *(has asserts, none ran)* when the test contains `assert` statements that were never reached. |
| **other checks** | No `assert` ran, but the test checks through calls this version doesn't count yet: `pytest.raises`, `pytest.warns`, `pytest.fail`, unittest's `self.assert*`, mock's `assert_called*`, Playwright's `expect()`, pytest-check. |
| **not measured** | The test's asserts can't report passes: its module was cached before the setting was on, or pytest doesn't rewrite it. |

Only **passed** tests are judged. Failed, skipped and xfailed tests are in the
JSON with their outcome, and left out of the summary.

Asserts in fixtures and `conftest.py` count for the test that uses them.
Asserts inside installed packages don't: pytest rewrites installed pytest
plugins too, so without this filter Hypothesis or anyio would add their own
internal asserts (over a million in attrs' test suite) to the tests that use them.

### What kind of thing each assert checks

pytest passes the text of every assert that passes to the plugin, which parses
it with `ast`:

| Kind | Examples |
|---|---|
| **value** | `total == 42`, `len(items) == 3`, `state in {"open", "closed"}`, `"not found" in str(e)` |
| **predicate** | a call or attribute whose name asks a question: `name.startswith("A")`, `all(...)`, `is_sorted(rows)`, `r.is_redirect` |
| **non-empty** | `len(items) > 0`, `len(items)`, `items != []` |
| **existence** | `user`, `not errors`, `x is not None`, `"id" in body`, `isinstance(x, dict)`, the truth of any other call: `next(it)` |
| **status** | `status_code`, `status` or `ok` is the checked value: `r.status_code == 200`, `not r.ok` |
| **constant** | no variable at all: `True`, `1 + 1 == 2` |
| **unparsed** | several statements on one line (`x = 1; assert x`): pytest gives their text together |

`a and b` takes the stronger kind of the two, `a or b` the weaker.

This is a reading of the expression, not of what it means. `order.status == "shipped"`
is a real value check, but it reads `status` and counts as **status**.
`assert result == expected` counts as **value** even when `expected` was copied
from the output it checks.

### JUnit properties

With `--census-junit`, each `<testcase>` of the `--junitxml` report gets:

```xml
<properties>
  <property name="census.assertions" value="2" />
  <property name="census.verdict" value="counted" />
  <property name="census.value" value="1" />
  <property name="census.existence" value="1" />
</properties>
```

pytest's default JUnit family, `xunit2`, has no properties under `<testcase>`
in its schema: parsers that ignore the schema read them, but a strict
validator will refuse them. Use `-o junit_family=xunit1` if yours does.

### Failing the run

`--census-fail-on` takes verdicts separated by commas: `shallow`, `no-assertion`,
`other-checks`, `not-measured`. If a passed test gets one of them, the run
exits with code 1 and says why. A run that already fails keeps its own exit
code.

### JSON

```json
{
  "tool": "pytest-assertion-census",
  "version": "0.2.0",
  "summary": {"passed_tests": 3, "assertions": 6, "counted": 1, "shallow": 0,
              "no_assertion": 1, "other_checks": 1, "not_measured": 0,
              "checks": {"value": 4, "predicate": 0, "non-empty": 0,
                         "existence": 1, "status": 1, "constant": 0,
                         "unparsed": 0}},
  "tests": [
    {"nodeid": "tests/test_orders.py::test_cancel", "outcome": "passed",
     "assertions": 2, "has_assert": true, "measured": true,
     "other_checks": [], "checks": {"value": 1, "status": 1},
     "verdict": "counted"}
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

- **It sorts checks, it doesn't judge them.** A **value** check against the
  wrong expected value still passes as **value**. A test with many value
  assertions can still check the wrong thing.

## How it knows a zero is real

pytest rewrites the `assert` statements of test modules. The plugin reads each
test function's bytecode: a rewritten assert calls pytest's
`_format_explanation` helper, and one rewritten with the hook on also calls
`_check_if_assertion_pass_impl`. An assert without the second, or a plain
unrewritten assert, means the test's passes can't be seen, so the test is
reported as *not measured* instead of *no assertion*.

## License

MIT
