from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from qa_integration_agent.tools import tools_for_toolset as qa_tools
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
    "testlink_testcase_maintenance": (
        ".agents/skills/testlink-testcase-maintenance/SKILL.md",
        ".agents/skills/testlink-testcase-maintenance/references/protected-write.md",
    ),
    "redmine_issue": (".agents/skills/redmine-issue/SKILL.md", "docs/quickref-redmine.md"),
}


def _read_chars(root: Path, relative: str) -> int:
    return len((root / relative).read_text(encoding="utf-8"))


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
        "task_instruction_reads": {
            name: {**_metric(sum(_read_chars(root, path) for path in paths)), "files": list(paths)}
            for name, paths in TASK_READS.items()
        },
        "always_loaded_instructions": {
            "AGENTS.md": _metric(len((root / "AGENTS.md").read_text(encoding="utf-8"))),
            "testlink-agent/SKILL.md": _metric(
                len((root / ".agents/skills/testlink-agent/SKILL.md").read_text(encoding="utf-8"))
            ),
        },
    }
