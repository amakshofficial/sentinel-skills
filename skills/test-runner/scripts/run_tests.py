#!/usr/bin/env python3
"""
Detect and run a project's tests, then print a short, token-cheap summary.

Finds the right command for Node (npm/pnpm/yarn/bun), Python (pytest or
unittest), Go, Rust, Java/Kotlin (Gradle/Maven), .NET, Ruby, PHP, Swift,
Dart/Flutter and Makefiles. The full log goes to .agent/last-test-run.log so
an agent can grep it instead of reading thousands of lines.

Usage:
  run_tests.py [project] [--detect] [--cmd "..."] [--timeout 900] [--tail 40]
  run_tests.py --only python            # pick one stack in a monorepo
  run_tests.py -- -k test_login         # extra args go to the test command
Exit code: the test command's exit code (124 on timeout, 127 if none found).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

FAIL_RE = re.compile(
    r"(?i)(?:\bFAIL(?:ED|URE|ING)?\b|\bERROR\b|✗|✕|×|AssertionError|Traceback \(most recent call last\)|"
    r"panic:|--- FAIL|\bexpected\b.*\b(?:received|got|but was)\b|Error:|Exception\b|^\s*E\s{2,}|"
    r"error\[E\d+\]|BUILD FAILED|Tests? failed|npm ERR!)"
)
SUMMARY_RE = re.compile(
    r"(?i)(?:\b\d+\s+(?:passed|failed|passing|failing|skipped|errors?|tests?)\b|^(?:OK|FAILED)\b|"
    r"Tests?:\s+\d+|test result:|^ok\s+\S+|Ran \d+ tests?|BUILD SUCCESSFUL|Tests run:)"
)


def _has(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _deno_has_test_task(config: Path) -> bool:
    try:
        source = config.read_text(encoding="utf-8")
        if config.suffix == ".jsonc":
            # Match strings first so URLs and comment-like text in tasks survive.
            strings = r'"(?:\\.|[^"\\])*"'
            source = re.sub(strings + r"|//[^\r\n]*|/\*[\s\S]*?\*/",
                            lambda match: match[0] if match[0].startswith('"') else " ", source)
            source = re.sub(strings + r"|,(?=\s*[}\]])",
                            lambda match: match[0] if match[0].startswith('"') else "", source)
        data = json.loads(source)
    except (OSError, ValueError):
        return False
    tasks = data.get("tasks") if isinstance(data, dict) else None
    return isinstance(tasks, dict) and "test" in tasks


def detect(root: Path) -> list[tuple[str, list[str]]]:
    """Return [(stack, command)] in priority order."""
    found: list[tuple[str, list[str]]] = []

    pj = root / "package.json"
    if pj.exists():
        try:
            scripts = json.loads(pj.read_text(encoding="utf-8")).get("scripts", {}) or {}
        except (json.JSONDecodeError, AttributeError):
            scripts = {}
        test = scripts.get("test", "")
        if test and "no test specified" not in test:
            if (root / "pnpm-lock.yaml").exists() and _has("pnpm"):
                runner = ["pnpm"]
            elif (root / "yarn.lock").exists() and _has("yarn"):
                runner = ["yarn"]
            elif ((root / "bun.lockb").exists() or (root / "bun.lock").exists()) and _has("bun"):
                runner = ["bun", "run"]
            else:
                runner = ["npm"]
            found.append(("node", runner + ["test"]))  # CI=1 below stops jest/vitest watch mode

    deno_config = next((root / name for name in ("deno.json", "deno.jsonc")
                        if (root / name).is_file()), None)
    if deno_config is not None and _has("deno"):
        command = ["deno", "task", "test"] if _deno_has_test_task(deno_config) else ["deno", "test"]
        found.append(("deno", command))

    py_markers = ["pytest.ini", "conftest.py", "tox.ini", "setup.cfg", "pyproject.toml", "setup.py"]
    has_py_tests = any((root / d).is_dir() for d in ("tests", "test")) or list(root.glob("test_*.py")) or list(root.glob("*_test.py"))
    if has_py_tests or any((root / m).exists() for m in py_markers[:2]):
        pyproject = (root / "pyproject.toml").read_text(encoding="utf-8", errors="ignore") if (root / "pyproject.toml").exists() else ""
        wants_pytest = (root / "pytest.ini").exists() or (root / "conftest.py").exists() or "[tool.pytest" in pyproject \
            or any(p.name == "conftest.py" for p in root.glob("test*/conftest.py"))
        py = sys.executable or "python3"
        if wants_pytest or _module_available(py, "pytest"):
            found.append(("python", [py, "-m", "pytest", "-q"]))
        elif has_py_tests:
            start = "tests" if (root / "tests").is_dir() else ("test" if (root / "test").is_dir() else ".")
            found.append(("python", [py, "-m", "unittest", "discover", "-s", start, "-v"]))

    if (root / "go.mod").exists() and _has("go"):
        found.append(("go", ["go", "test", "./..."]))
    if (root / "Cargo.toml").exists() and _has("cargo"):
        found.append(("rust", ["cargo", "test", "--quiet"]))
    if (root / "gradlew").exists():
        found.append(("gradle", ["./gradlew", "test", "--console=plain", "-q"]))
    elif list(root.glob("build.gradle*")) and _has("gradle"):
        found.append(("gradle", ["gradle", "test", "--console=plain", "-q"]))
    if (root / "pom.xml").exists():
        found.append(("maven", ["./mvnw" if (root / "mvnw").exists() else "mvn", "-q", "test"]))
    if (list(root.glob("*.sln")) or list(root.glob("*.csproj")) or list(root.glob("*/*.csproj"))) and _has("dotnet"):
        found.append(("dotnet", ["dotnet", "test", "--nologo", "-v", "q"]))
    if (root / "Gemfile").exists() and (root / "spec").is_dir():
        found.append(("ruby", ["bundle", "exec", "rspec"]))
    elif (root / "Rakefile").exists() and (root / "test").is_dir() and _has("rake"):
        found.append(("ruby", ["rake", "test"]))
    if (root / "phpunit.xml").exists() or (root / "phpunit.xml.dist").exists():
        found.append(("php", ["vendor/bin/phpunit"] if (root / "vendor/bin/phpunit").exists() else ["phpunit"]))
    if (root / "Package.swift").exists() and _has("swift"):
        found.append(("swift", ["swift", "test"]))
    if (root / "pubspec.yaml").exists():
        found.append(("dart", ["flutter", "test"] if _has("flutter") else ["dart", "test"]))
    mk = root / "Makefile"
    if not found and mk.exists() and re.search(r"(?m)^test\s*:", mk.read_text(encoding="utf-8", errors="ignore")):
        found.append(("make", ["make", "test"]))
    return found


def _module_available(py: str, mod: str) -> bool:
    try:
        return subprocess.run([py, "-c", f"import {mod}"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def summarize(output: str, tail: int, max_fail_lines: int = 30) -> tuple[list[str], list[str], list[str]]:
    lines = output.splitlines()
    fails, seen = [], set()
    for i, line in enumerate(lines):
        if FAIL_RE.search(line):
            snippet = line.rstrip()[:220]
            if snippet and snippet not in seen:
                seen.add(snippet)
                fails.append(f"L{i + 1}: {snippet}")
        if len(fails) >= max_fail_lines:
            break
    summary = [l.strip()[:200] for l in lines if SUMMARY_RE.search(l)][-6:]
    return fails, summary, [l[:220] for l in lines[-tail:]]


def run(root: Path, stack: str, cmd: list[str], timeout: int, tail: int, log_dir: Path) -> int:
    print(f"$ {' '.join(shlex.quote(c) for c in cmd)}    [{stack}]")
    start = time.time()
    env = {**os.environ, "CI": os.environ.get("CI", "1"), "FORCE_COLOR": "0", "NO_COLOR": "1"}
    try:
        res = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout, env=env)
        code, out = res.returncode, (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
    except subprocess.TimeoutExpired as e:
        code = 124
        out = (e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")) + f"\n[timed out after {timeout}s]"
    except OSError as e:
        code, out = 127, f"[could not start: {e}]"
    took = time.time() - start
    out = re.sub(r"\x1b\[[0-9;]*m", "", out)

    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / "last-test-run.log"
    with log.open("a", encoding="utf-8") as fh:
        fh.write(f"===== {stack}: {' '.join(cmd)} (exit {code}, {took:.1f}s)\n{out}\n")

    fails, summary, last = summarize(out, tail)
    status = "PASS" if code == 0 else ("TIMEOUT" if code == 124 else "FAIL")
    print(f"{status} [{stack}] exit {code} in {took:.1f}s · {len(out.splitlines())} log lines")
    for s in summary:
        print(f"  summary: {s}")
    if code != 0:
        if fails:
            print("  failure lines:")
            for f in fails:
                print(f"    {f}")
        print(f"  last {len(last)} lines:")
        for l in last:
            print(f"    {l}")
    return code


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    extra: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description="Detect and run project tests with a compact summary.")
    ap.add_argument("project", nargs="?", default=".")
    ap.add_argument("--detect", action="store_true", help="Only print the detected command(s)")
    ap.add_argument("--cmd", help="Run this command instead of auto-detecting")
    ap.add_argument("--only", help="Run only this stack (node, python, go, rust, gradle, maven, dotnet, ruby, php, swift, dart, make)")
    ap.add_argument("--all", action="store_true", help="Run every detected stack (default: the first one)")
    ap.add_argument("--timeout", type=int, default=900, help="Seconds per command (default 900)")
    ap.add_argument("--tail", type=int, default=40, help="Log lines to show on failure (default 40)")
    args = ap.parse_args(argv)

    root = Path(args.project).resolve()
    if not root.is_dir():
        ap.error(f"{root} is not a directory")

    if args.cmd:
        plan = [("custom", shlex.split(args.cmd))]
    else:
        plan = detect(root)
        if args.only:
            plan = [p for p in plan if p[0] == args.only]
        elif not args.all:
            plan = plan[:1]
    if extra:
        plan = [(s, c + extra) for s, c in plan]

    if not plan:
        print("No test command found. Pass --cmd \"<your test command>\" (and log it as a project lesson).")
        return 127
    if args.detect:
        for s, c in plan:
            print(f"{s}: {' '.join(shlex.quote(x) for x in c)}")
        return 0

    log_dir = root / ".agent"
    if (log_dir / "last-test-run.log").exists():
        (log_dir / "last-test-run.log").unlink()
    worst = 0
    for stack, cmd in plan:
        code = run(root, stack, cmd, args.timeout, args.tail, log_dir)
        worst = worst or code
    print(f"Full log: {log_dir / 'last-test-run.log'}")
    return worst


if __name__ == "__main__":
    sys.exit(main())
