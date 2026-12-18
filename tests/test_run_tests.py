from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from helpers import TempProject, load

rt = load("skills/test-runner/scripts/run_tests.py", "run_tests")


class RunTestsTests(TempProject):
    def run_main(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = rt.main([str(self.root), *args])
        return code, buf.getvalue()

    def test_detect_node_and_skips_placeholder(self):
        self.write("package.json", json.dumps({"scripts": {"test": "echo \"Error: no test specified\" && exit 1"}}))
        self.assertEqual(rt.detect(self.root), [])
        self.write("package.json", json.dumps({"scripts": {"test": "vitest run"}}))
        self.assertEqual(rt.detect(self.root)[0], ("node", ["npm", "test"]))

    def test_detect_deno(self):
        self.write("deno.json", "{}")
        with patch.object(rt, "_has", return_value=True):
            self.assertEqual(rt.detect(self.root), [("deno", ["deno", "test"])])
            self.write("deno.json", '{"tasks":{"test":"deno test --allow-read"}}')
            self.assertEqual(rt.detect(self.root), [("deno", ["deno", "task", "test"])])
        with patch.object(rt, "_has", return_value=False):
            self.assertEqual(rt.detect(self.root), [])

    def test_detect_deno_jsonc_tasks(self):
        self.write("deno.jsonc", '{ // tasks\n"tasks": {"test": "deno test https://example.test/",}, }')
        with patch.object(rt, "_has", return_value=True):
            self.assertEqual(rt.detect(self.root), [("deno", ["deno", "task", "test"])])

    def test_detect_go_cargo_make(self):
        self.write("Makefile", "test:\n\techo hi\n")
        self.assertEqual(rt.detect(self.root)[0][0], "make")

    def test_unittest_pass_and_fail(self):
        self.write("tests/__init__.py", "")
        self.write("tests/test_ok.py", "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(1, 1)\n")
        code, out = self.run_main("--cmd", f"{sys.executable} -m unittest discover -s tests -t .")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", out)
        self.write("tests/test_bad.py", "import unittest\nclass T(unittest.TestCase):\n    def test_b(self):\n        self.assertEqual(1, 2)\n")
        code, out = self.run_main("--cmd", f"{sys.executable} -m unittest discover -s tests -t .")
        self.assertNotEqual(code, 0)
        self.assertIn("FAIL", out)
        self.assertIn("AssertionError", out)
        self.assertTrue((self.root / ".agent/last-test-run.log").exists())

    def test_timeout_and_missing(self):
        code, out = self.run_main("--cmd", f"{sys.executable} -c 'import time; time.sleep(5)'", "--timeout", "1")
        self.assertEqual(code, 124)
        code, out = self.run_main()
        self.assertEqual(code, 127)
        self.assertIn("No test command found", out)


if __name__ == "__main__":
    unittest.main()
