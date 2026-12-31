from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from qa_integration_agent import server as qa_server
from redmine_mcp import server as redmine_server
from testlink_agent_core.token_budget import build_token_budget_report
from testlink_mcp import server as testlink_server


ROOT = Path(__file__).resolve().parent.parent


class TokenBudgetTests(unittest.TestCase):
    def test_task_profiles_reduce_persistent_tool_schema_by_at_least_70_percent(self) -> None:
        schemas = build_token_budget_report(ROOT)["tool_schemas"]
        for scenario in (
            "qa_report_import",
            "testlink_execution",
            "testlink_testcase_maintenance",
            "redmine_issue",
        ):
            self.assertGreaterEqual(schemas[scenario]["reduction_percent_vs_all"], 70.0, scenario)

    def test_profile_schemas_stay_under_regression_ceilings(self) -> None:
        # Ceilings sit a few percent above the 2026-10-16 measurements; raising one needs a stated reason.
        # 2026-10-28: maintenance and batch-import raised for testlink_mark_automated (about 206 tokens).
        # 2026-11-12: redmine_issue raised for video/text attachments and comment attachments (about 263 tokens).
        # 2026-11-12: redmine_issue raised for redmine_update_subject and redmine_update_description
        # (about 272 + 271 tokens).
        ceilings = {
            "qa_report_import": 1550,
            "testlink_execution": 2650,
            "testlink_testcase_maintenance": 2280,
            "redmine_issue": 3400,
            "redmine_discovery": 1300,
            "preset_batch_import_testlink": 4250,
            "preset_manual_qa_testlink": 2650,
            "preset_bug_tracking_testlink": 1550,
        }
        schemas = build_token_budget_report(ROOT)["tool_schemas"]
        for scenario, ceiling in ceilings.items():
            with self.subTest(scenario=scenario):
                self.assertLessEqual(schemas[scenario]["estimated_tokens"], ceiling)

    def test_lookup_is_the_read_only_side_of_execution(self) -> None:
        from testlink_mcp.tools import TOOLSETS, tools_for_toolset

        self.assertLessEqual(TOOLSETS["lookup"], TOOLSETS["execution"])
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] for tool in tools_for_toolset("lookup")))

    def test_task_instruction_reads_stay_under_ceilings(self) -> None:
        # 2026-12-18: skills read docs/quickref-*.md instead of the full workflow.md / redmine-fields.md
        # (import and execution ~6,550 -> ~1,320 tokens; redmine ~3,630 -> ~1,050).
        # 2026-12-22: bug-link steps moved to references/link-bug.md, so plain execution reads dropped
        # ~1,344 -> ~1,161; import dropped rules already in the quickref (~1,321 -> ~1,274).
        # Ceilings sit a few percent above those measurements; raising one needs a stated reason.
        ceilings = {
            "qa_report_import": 1340,
            "testlink_execution": 1220,
            "testlink_link_bug": 1500,
            "testlink_testcase_maintenance": 400,
            "redmine_issue": 1150,
        }
        reads = build_token_budget_report(ROOT)["task_instruction_reads"]
        self.assertEqual(set(ceilings), set(reads))
        for scenario, ceiling in ceilings.items():
            with self.subTest(scenario=scenario):
                self.assertLessEqual(reads[scenario]["estimated_tokens"], ceiling)

    def test_skills_point_to_quickrefs_and_quickrefs_name_when_to_read_the_full_doc(self) -> None:
        pairs = {
            "qa-report-import": ("docs/quickref-workflow.md", "docs/workflow.md"),
            "testlink-execution": ("docs/quickref-workflow.md", "docs/workflow.md"),
            "redmine-issue": ("docs/quickref-redmine.md", "docs/redmine-fields.md"),
        }
        for skill, (quickref, full_doc) in pairs.items():
            with self.subTest(skill=skill):
                text = (ROOT / ".agents/skills" / skill / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn(quickref, text)
                self.assertIn(f"## Read {full_doc} When", (ROOT / quickref).read_text(encoding="utf-8"))

    def test_read_tool_responses_stay_under_ceilings(self) -> None:
        # 2026-12-21 measured on synthetic records shaped like real responses:
        # list_test_cases 285 cases: ~28,300 tokens in one response (397 chars/case, raw record kept)
        #   -> compact rows, 200 per page: ~6,560 tokens (130 chars/case).
        # redmine_get_issue 49 custom fields (31 empty), 7 journals: ~1,206 -> ~838 tokens (#53).
        samples = build_token_budget_report(ROOT)["response_samples"]
        listing = samples["list_test_cases_first_page"]
        self.assertEqual(200, listing["items"])
        self.assertLessEqual(listing["chars_per_item"], 150)
        self.assertLessEqual(listing["estimated_tokens"], 7000)
        self.assertLessEqual(samples["redmine_get_issue"]["estimated_tokens"], 900)

    def test_server_instructions_stay_short(self) -> None:
        # Loaded in every session that registers the server, so keep each one to a few sentences.
        for server, metric in build_token_budget_report(ROOT)["server_instructions"].items():
            with self.subTest(server=server):
                self.assertLessEqual(metric["estimated_tokens"], 150)

    def test_common_instructions_stay_within_budget(self) -> None:
        instructions = build_token_budget_report(ROOT)["always_loaded_instructions"]
        self.assertLessEqual(instructions["AGENTS.md"]["characters"], 2500)
        self.assertLessEqual(instructions["testlink-agent/SKILL.md"]["characters"], 1800)

    def test_tool_results_are_compact_json(self) -> None:
        payload = {"ok": True, "result": {"title": "測試", "items": [1, 2]}}
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "demo", "arguments": {}}}
        for server in (testlink_server, redmine_server, qa_server):
            with (
                self.subTest(server=server.__name__),
                patch.object(server, "tools_for_toolset", return_value=[{"name": "demo"}]),
                patch.object(server, "call_tool", return_value=payload),
            ):
                text = server.handle_request(call)["result"]["content"][0]["text"]
                self.assertEqual('{"ok":true,"result":{"title":"測試","items":[1,2]}}', text)


if __name__ == "__main__":
    unittest.main()
