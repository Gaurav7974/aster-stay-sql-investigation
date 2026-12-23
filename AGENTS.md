# Project rules

The owner is a junior developer who must be able to read, run and explain this code.
If this file conflicts with PEP 8 or existing code, follow this file and tell me.

## Never
- Invent APIs, requirements, data, credentials, test results or claims of verification.
- Hide failures: no bare or swallowed `except`, silent skips, fake success or arbitrary fallbacks.
- Use `assert` outside tests. Raise an appropriate exception.
- Bypass a check: no `# noqa`, `# type: ignore`, disabled rules, excluded files or weakened tests without my approval.
- Change this file or lint, type or test configuration to make a task pass.
- Overwrite my unrelated changes, expose or commit secrets, or run destructive operations without approval.

## How to work
- Read the code before making claims about it, and cite `path:line`.
- Don't guess a function, argument, config key, table or column. Search for it.
- If a library API is uncertain, check the installed version and its source or official docs.
- Mark anything you could not check `UNVERIFIED:` and say why. "I don't know" is acceptable.
- Read what the task needs. For audits and codebase maps, read all source files and list any you skipped.
- Do only what was asked. Fix root causes. No unrelated renaming or reformatting.
- Ask before adding a production dependency, changing a schema, public API, CLI flag or output format, or doing anything irreversible. Otherwise make reasonable reversible assumptions and report them.
- Never mix a refactor and a bug fix in one commit.
- When reviewing, report real defects with location and impact. Leave style to the tools.

## Simple code
- Write the most direct code that meets the requirement.
- Nothing speculative: no unneeded factories, service layers, base classes, wrappers, config switches, retries or compatibility shims.
- Prefer plain functions and the standard library. Use a class only when state, behaviour or a framework needs one.
- One function, one job. Split by responsibility, never just to satisfy a line or complexity limit.
- Use a dataclass or NamedTuple for structured records. No positional access such as `row[9]`.
- Descriptive names, PEP 8 style, readable loops over clever one-liners.
- No mutable global state, mutable defaults, shadowed built-ins, wildcard imports or import-time side effects.
- Delete dead code.
- Give each module a one-line docstring saying what it is for. No other docstrings. Short comments explain why, never what.

## Types and errors
- Annotate new or changed public functions and non-trivial internal ones. Avoid needless `Any`, casts and `**kwargs`.
- Validate untrusted input at boundaries, and all input before a destructive action.
- Treat `None`, zero, false and empty as different when their meanings differ.
- Check invariants with `if` and `raise`. Missing data must fail loudly.
- Catch specific exceptions, only to recover, translate (`raise ... from exc`) or report.
- A broad catch is allowed only at the outermost boundary and must call `logging.exception`.
- Keep `try` blocks narrow. Use context managers and network timeouts.
- Use logging for diagnostics and `print` for CLI results. No sensitive data in logs.

## Security and correctness
- Load secrets through the project's configuration.
- Use parameterized SQL. No `eval`, `exec`, shell interpolation or unsafe deserialization of untrusted input.
- Don't weaken authentication, authorization, transaction boundaries or TLS.
- Use `Decimal` or integer minor units for money, and timezone-aware datetimes where time zones matter.

## Tests
- Use the repository's test framework, or pytest.
- Cover success, boundaries and expected failures. A bug fix needs a test that fails without it.
- Tests check behaviour, are deterministic and never touch live services or real data.
- Mock only external boundaries. No empty or self-fulfilling tests.
- Refactor exception: tests named `test_current_*` may record existing behaviour, bugs included. Change their expected values only in the commit that fixes that bug, and say so.

## Done
Run from the project root, plus any other configured type, integration or build checks:

```sh
ruff check . --ignore-noqa
ruff format --check .
python -m pytest
```

- Check the diff for accidental changes.
- If a check can't run, or fails for older reasons, say exactly that and call the task partially verified.
- Report what changed and why in plain English, the commands run with their results, and open issues or assumptions.
