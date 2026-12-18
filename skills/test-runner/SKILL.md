---
name: test-runner
description: >-
  Find and run a project's tests with one command and get a short summary
  (pass/fail, counts, the failing lines) instead of thousands of log lines. Use
  after any code change, before committing, when the user says "run the tests" or
  "does it still work", and inside code reviews. Detects npm/pnpm/yarn/bun, Deno,
  pytest/unittest, go test, cargo test, Gradle, Maven, dotnet test, RSpec,
  PHPUnit, swift test, Flutter/Dart and make test.
---

# Test Runner

`$SKILLS` = the folder these skills are installed in.

## 1. Run

```bash
python3 $SKILLS/test-runner/scripts/run_tests.py .              # detect and run
python3 $SKILLS/test-runner/scripts/run_tests.py . --detect     # only show the command
python3 $SKILLS/test-runner/scripts/run_tests.py . -- -k login  # extra args for the runner
python3 $SKILLS/test-runner/scripts/run_tests.py . --all        # every stack in a monorepo
python3 $SKILLS/test-runner/scripts/run_tests.py . --cmd "npm run test:unit"
```

Output: `PASS`/`FAIL`, exit code, duration, the runner's summary lines, and on failure
the matching error lines (with log line numbers) plus the last 40 lines.

Deno projects use `deno task test` when a test task is configured, or
`deno test` otherwise.

## 2. Dig into a failure cheaply

The full log is in `.agent/last-test-run.log`. Don't rerun the whole suite to read it:
grep it (`grep -n "FAIL\|Error" .agent/last-test-run.log`) or read around a reported
`L<n>` line. Rerun only the failing test once you have a fix.

## 3. Rules

- Exit code is the test command's own (`124` = timeout, `127` = no tests found).
- If nothing is detected, ask for or find the right command, run it with `--cmd`, and log it
  as a project lesson with `self-improve` so the next agent knows.
- Never mark work done while tests fail. A flaky test still needs a note in the summary.
