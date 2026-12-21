"""Offline checks of the helpers in scripts/verify_release_wheel.py (the wheel build itself is not run)."""

from __future__ import annotations

import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_release_wheel.py"
spec = importlib.util.spec_from_file_location("verify_release_wheel", SCRIPT)
verify_release_wheel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_release_wheel)


class VerifyReleaseWheelTests(unittest.TestCase):
    def test_startup_failure_line_must_name_server_and_version(self) -> None:
        ok = verify_release_wheel.startup_failure_ok
        self.assertTrue(ok("redmine-mcp", "1.2.3", "redmine-mcp v1.2.3 startup failed: REDMINE_URL is required.\n"))
        self.assertFalse(ok("redmine-mcp", "1.2.3", "redmine-mcp v1.2.2 startup failed: REDMINE_URL is required.\n"))
        self.assertFalse(ok("redmine-mcp", "1.2.3", ""))

    def test_offline_env_drops_credential_and_path_variables(self) -> None:
        env = {
            "TESTLINK_URL": "x",
            "REDMINE_MCP_ENV_FILE": "x",
            "QA_REDMINE_MCP_ENV_FILE": "x",
            "PYTHONPATH": "x",
            "PATH": "keep",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual({"PATH": "keep"}, verify_release_wheel.offline_env())

    def test_every_console_script_is_checked(self) -> None:
        pyproject = (SCRIPT.parent.parent / "pyproject.toml").read_text(encoding="utf-8")
        scripts = pyproject.split("[project.scripts]", 1)[1].split("\n[", 1)[0]
        declared = {line.split("=", 1)[0].strip() for line in scripts.splitlines() if "=" in line}
        self.assertEqual(declared, set(verify_release_wheel.ENTRYPOINTS))


if __name__ == "__main__":
    unittest.main()
