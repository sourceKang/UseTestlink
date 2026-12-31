"""`initialize` points agents at the workflow skill and repeats the write rule."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from qa_integration_agent.server import handle_request as qa_handle_request
from redmine_mcp.server import handle_request as redmine_handle_request
from testlink_agent_core.skills_install import available_skills
from testlink_mcp.server import handle_request as testlink_handle_request

SKILLS = Path(__file__).resolve().parents[1] / ".agents" / "skills"
SERVERS = {
    "testlink-mcp": (
        testlink_handle_request,
        {
            "testlink-execution",
            "testlink-testcase-maintenance",
            "testlink-worktime",
            "testlink-release-verify",
        },
    ),
    "redmine-mcp": (redmine_handle_request, {"redmine-issue"}),
    "qa-integration-agent": (qa_handle_request, {"qa-report-import"}),
}


class ServerInstructionsTests(unittest.TestCase):
    def test_initialize_names_installable_skills_and_the_write_rule(self) -> None:
        for name, (handler, skills) in SERVERS.items():
            with self.subTest(server=name):
                result = handler({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]
                text = result.get("instructions", "")
                self.assertEqual(skills, set(re.findall(r"`([^`]+)`", text)))
                self.assertLessEqual(skills, set(available_skills(SKILLS)))
                for rule in ("With or without a skill: preview first", "explicit confirmation", "unchanged preview_digest"):
                    self.assertIn(rule, text)


if __name__ == "__main__":
    unittest.main()
