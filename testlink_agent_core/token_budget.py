from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from qa_mcp_contracts.instructions import QA_INSTRUCTIONS, REDMINE_INSTRUCTIONS, TESTLINK_INSTRUCTIONS
from qa_integration_agent.tools import tools_for_toolset as qa_tools
from redmine_mcp.api import _safe_issue_detail
from testlink_agent_core.handlers.query import list_test_cases
from redmine_mcp.tools import tools_for_toolset as redmine_tools
from testlink_mcp.tools import tools_for_toolset as testlink_tools


def schema_characters(tools: list[dict[str, Any]]) -> int:
    return len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")))


def estimated_tokens(characters: int) -> int:
    """Return a stable planning estimate; actual tokenizer counts vary by client."""
    return math.ceil(characters / 4)


def _metric(characters: int) -> dict[str, int]:
    return {"characters": characters, "estimated_tokens": estimated_tokens(characters)}


# Instruction text each task skill makes the agent read before it starts: the skill itself plus the
# documents it tells the agent to read first. Full reference documents read only on demand are excluded.
TASK_READS: dict[str, tuple[str, ...]] = {
    "qa_report_import": (".agents/skills/qa-report-import/SKILL.md", "docs/quickref-workflow.md"),
    "testlink_execution": (".agents/skills/testlink-execution/SKILL.md", "docs/quickref-workflow.md"),
    # Linking a bug adds one reference on top of the plain execution read.
    "testlink_link_bug": (
        ".agents/skills/testlink-execution/SKILL.md",
        "docs/quickref-workflow.md",
        ".agents/skills/testlink-execution/references/link-bug.md",
    ),
    "testlink_testcase_maintenance": (
        ".agents/skills/testlink-testcase-maintenance/SKILL.md",
        ".agents/skills/testlink-testcase-maintenance/references/protected-write.md",
    ),
    "redmine_issue": (".agents/skills/redmine-issue/SKILL.md", "docs/quickref-redmine.md"),
}


def _read_chars(root: Path, relative: str) -> int:
    return len((root / relative).read_text(encoding="utf-8"))


class _SampleClient:
    """Offline stand-in that serves synthetic records shaped like real TestLink/Redmine responses."""

    def __init__(self, cases: list[dict[str, Any]]) -> None:
        self.cases = cases

    def get_suite_cases(self, testsuite_id: str, *, deep: bool = True, details: str = "full") -> list[dict[str, Any]]:
        return self.cases

    def issue_url(self, issue_id: str) -> str:
        return f"https://redmine.example.com/issues/{issue_id}"


class _SampleResolver:
    def resolve_project(self, name: str) -> dict[str, Any]:
        return {"id": "1", "name": name, "prefix": "PRJ", "active": "1", "is_public": "1"}


def _sample_suite_cases(count: int) -> list[dict[str, Any]]:
    # Keys match a measured `details=simple` tl.getTestCasesForTestSuite record (2026-12-21).
    return [
        {
            "id": str(900000 + index),
            "parent_id": "933219",
            "node_type_id": "3",
            "node_order": str(index),
            "node_table": "testcases",
            "name": f"[RestApi] Device endpoint check number {index:03d} returns the expected status",
            "external_id": f"PRJ-{7000 + index}",
        }
        for index in range(count)
    ]


def _sample_issue() -> dict[str, Any]:
    # Shape of a measured corporate issue (2026-12-17): 49 custom fields, 31 of them empty, 7 journals.
    custom_fields = [
        {"id": 100 + index, "name": f"Field {index:02d}", "value": "" if index < 27 else ("Value " * 2).strip()}
        for index in range(45)
    ]
    custom_fields += [{"id": 200 + index, "name": f"List {index}", "value": [] if index < 4 else ["Item"]} for index in range(4)]
    journals = [
        {
            "id": 1000 + index,
            "user": {"id": 3, "name": "QA User"},
            "notes": "" if index % 2 else "Retested on the new build; still failing.",
            "private_notes": False,
            "created_on": "2026-10-01T00:00:00Z",
            "details": [{"property": "attr", "name": "status_id", "old_value": "4", "new_value": "3"}],
        }
        for index in range(7)
    ]
    return {
        "id": 88,
        "subject": "[RestApi] Device POST accepts fractional port values",
        "description": "Steps to reproduce and expected result.",
        "status": {"id": 5, "name": "Closed"},
        "tracker": {"id": 1, "name": "Bug"},
        "priority": {"id": 4, "name": "L3"},
        "project": {"id": 42, "name": "Product"},
        "author": {"id": 3, "name": "QA User"},
        "assigned_to": {"id": 9, "name": "RD User"},
        "due_date": None,
        "created_on": "2026-03-31T00:00:00Z",
        "custom_fields": custom_fields,
        "journals": journals,
        "attachments": [{"id": 1, "filename": "bug.png", "filesize": 31254, "content_type": "image/png"}],
    }


def _json_chars(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def response_samples() -> dict[str, dict[str, Any]]:
    """Sizes of representative read-tool responses, built offline from synthetic records."""
    resolver = _SampleResolver()
    suite = _sample_suite_cases(285)
    first_page = list_test_cases(_SampleClient(suite), resolver, project="Product", suite_id="933219")
    status_names = {"3": "Resolved", "4": "Assigned", "5": "Closed"}
    issue = _safe_issue_detail(_sample_issue(), _SampleClient([]), status_names)
    return {
        "list_test_cases_first_page": {
            **_metric(_json_chars(first_page)),
            "items": first_page["case_count"],
            "chars_per_item": _json_chars(first_page["test_cases"]) // max(first_page["case_count"], 1),
        },
        "redmine_get_issue": {**_metric(_json_chars(issue)), "items": 1},
    }


def build_token_budget_report(repository_root: str | Path) -> dict[str, Any]:
    root = Path(repository_root)
    all_schema_chars = sum(
        (
            schema_characters(testlink_tools("all")),
            schema_characters(redmine_tools("all")),
            schema_characters(qa_tools("all")),
        )
    )
    scenarios = {
        "legacy_all_servers": all_schema_chars,
        "qa_report_import": schema_characters(qa_tools("import")),
        "testlink_execution": schema_characters(testlink_tools("execution")),
        "testlink_testcase_maintenance": schema_characters(testlink_tools("maintenance")),
        "redmine_issue": schema_characters(redmine_tools("issue")),
        "redmine_discovery": schema_characters(redmine_tools("discovery")),
        # Usage-profile presets: what one registration of each server loads per session.
        "preset_batch_import_testlink": schema_characters(testlink_tools("batch-import")),
        "preset_manual_qa_testlink": schema_characters(testlink_tools("manual-qa")),
        "preset_bug_tracking_testlink": schema_characters(testlink_tools("bug-tracking")),
    }
    return {
        "estimation": "UTF-8 text characters divided by four; use for regression comparison only.",
        "tool_schemas": {
            name: {
                **_metric(characters),
                "reduction_percent_vs_all": round((1 - characters / all_schema_chars) * 100, 1),
            }
            for name, characters in scenarios.items()
        },
        "server_instructions": {
            "testlink-mcp": _metric(len(TESTLINK_INSTRUCTIONS)),
            "redmine-mcp": _metric(len(REDMINE_INSTRUCTIONS)),
            "qa-integration-agent": _metric(len(QA_INSTRUCTIONS)),
        },
        "task_instruction_reads": {
            name: {**_metric(sum(_read_chars(root, path) for path in paths)), "files": list(paths)}
            for name, paths in TASK_READS.items()
        },
        "response_samples": response_samples(),
        "always_loaded_instructions": {
            "AGENTS.md": _metric(len((root / "AGENTS.md").read_text(encoding="utf-8"))),
            "testlink-agent/SKILL.md": _metric(
                len((root / ".agents/skills/testlink-agent/SKILL.md").read_text(encoding="utf-8"))
            ),
        },
    }
