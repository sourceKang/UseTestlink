from __future__ import annotations

import os
from typing import Any

from qa_mcp_contracts.toolsets import resolve_tool_names
from testlink_agent_core.tools import TOOLS as LEGACY_TOOLS


EXCLUDED_LEGACY_TOOLS = {
    "create_build",
    "create_test_case",
    "link_bug",
    "overwrite_result",
    "report_result",
    "report_results_batch",
    "testlink_upload_report",
    "testlink_create_testcase",
    "testlink_update_testcase",
    "update_test_case",
}


def string(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


REPORT_EXECUTION_TOOL: dict[str, Any] = {
    "name": "testlink_report_execution",
    "description": "Preview or append one TestLink execution using a confirmed preview digest.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for audit and resume."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "project": string("Exact name."),
            "plan": string("Exact name."),
            "testcase_external_id": string("External testcase ID."),
            "build": string("Exact name."),
            "build_id": string("Internal build ID."),
            "platform": string("Exact name."),
            "platform_id": string("Internal platform ID."),
            "status": {"type": "string", "enum": ["p", "f", "b"]},
            "notes": {"type": "string"},
            "execution_duration": {"type": "number", "minimum": 0},
            "write": {"type": "boolean", "default": False},
            "preview_digest": string("Digest from the reviewed preview."),
            "audit_dir": string("Writable absolute audit directory."),
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": [
            "operation_id",
            "environment",
            "project",
            "plan",
            "platform",
            "testcase_external_id",
            "status",
            "notes"
        ],
        "allOf": [
            {"anyOf": [{"required": ["build_id"]}, {"required": ["build"]}]},
        ],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
}


def testcase_row_policy_schema() -> list[dict[str, Any]]:
    return [
        {
            "if": {"properties": {"single_step": {"const": False}}, "required": ["single_step"]},
            "then": {
                "properties": {"allow_multi_row": {"const": True}},
                "required": ["allow_multi_row"],
            },
        },
        {
            "if": {"properties": {"allow_multi_row": {"const": True}}, "required": ["allow_multi_row"]},
            "then": {"properties": {"single_step": {"const": False}}, "required": ["single_step"]},
        },
    ]


def protected_write_properties() -> dict[str, Any]:
    return {
        "operation_id": string("Stable ID for audit and resume."),
        "environment": {"type": "string", "enum": ["corp", "sandbox"]},
        "single_step": {
            "type": "boolean",
            "default": True,
            "description": "Collapse all logical steps into one TestLink row.",
        },
        "allow_multi_row": {
            "type": "boolean",
            "default": False,
            "description": "Explicit multi-row authorization; valid only with single_step=false.",
        },
        "write": {"type": "boolean", "default": False},
        "preview_digest": string("Digest from the reviewed preview."),
        "audit_dir": string("Writable absolute audit directory."),
        "env_file": {"type": "string"},
        "timeout": {"type": "integer", "minimum": 1, "default": 60},
    }


CREATE_TESTCASE_TOOL: dict[str, Any] = {
    "name": "testlink_create_testcase",
    "description": "Preview or create one TestLink testcase with protected row policy and readback verification.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            **protected_write_properties(),
            "project": string("Exact name."),
            "suite_name": string("Exact TestLink suite name or path."),
            "suite_id": string("Internal TestLink suite ID."),
            "name": string("Testcase title."),
            "author_login": string("TestLink author login. Defaults to TESTLINK_AUTHOR_LOGIN."),
            "summary": {"type": "string", "default": ""},
            "preconditions": {"type": "string", "default": ""},
            "steps": {"type": "array", "minItems": 1, "items": {"type": "string"}},
            "importance": {"type": "string", "default": "medium"},
            "execution_type": {"type": "string", "default": "manual"},
            "order": {"type": "integer"},
        },
        "required": ["operation_id", "environment", "project", "name", "steps"],
        "allOf": [
            {"anyOf": [{"required": ["suite_name"]}, {"required": ["suite_id"]}]},
            *testcase_row_policy_schema(),
        ],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
}


UPDATE_TESTCASE_TOOL: dict[str, Any] = {
    "name": "testlink_update_testcase",
    "description": "Preview or update one TestLink testcase with protected row policy and readback verification.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            **protected_write_properties(),
            "testcase_external_id": string("External ID, e.g. GW-123."),
            "testcase_id": string("Internal ID."),
            "version": string("Optional testcase version."),
            "name": string("New testcase title."),
            "summary": string("New summary."),
            "preconditions": string("New preconditions."),
            "steps": {"type": "array", "minItems": 1, "items": {"type": "string"}},
            "importance": string("low, medium, high, or numeric TestLink value."),
            "execution_type": string("manual, automated, or numeric TestLink value."),
        },
        "required": ["operation_id", "environment"],
        "allOf": [
            {"anyOf": [{"required": ["testcase_external_id"]}, {"required": ["testcase_id"]}]},
            *testcase_row_policy_schema(),
        ],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
}


RESOLVE_EXECUTION_TARGET_TOOL: dict[str, Any] = {
    "name": "testlink_resolve_execution_target",
    "description": "Resolve one exact project/plan/platform/build/testcase target in a single read-only call.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for this lookup."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "project": string("Exact name."),
            "plan": string("Exact name."),
            "platform": string("Exact name."),
            "build": string("Exact name."),
            "testcase_external_id": string("Optional exact testcase external ID in the selected target."),
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": ["operation_id", "environment", "project", "plan", "platform", "build"],
    },
    "annotations": {"readOnlyHint": True},
}


LINK_BUG_TOOL: dict[str, Any] = {
    "name": "testlink_link_bug",
    "description": (
        "Preview or link Redmine bug IDs to one testcase via the corporate bug-link endpoint. "
        "Always appends an execution; the first link per build adds a Redmine note; links are not "
        "confirmed. Write needs preview_digest."
    ),
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for audit and resume."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "project": string("Exact name."),
            "plan": string("Exact name."),
            "platform": string("Exact name."),
            "build": string("Exact name."),
            "testcase_external_id": string("Plain external ID such as PRJ-1234 (no _N suffix)."),
            "bug_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[1-9][0-9]{0,9}$"},
                "minItems": 1,
                "maxItems": 20,
                "description": "Redmine issue IDs.",
            },
            "status": {
                "type": "string",
                "enum": ["p", "f", "b"],
                "description": "Result written with the link; normally f.",
            },
            "notes": {"type": "string", "description": "Execution notes."},
            "execution_duration": {
                "type": "integer",
                "minimum": 0,
                "default": 5,
                "description": "Minutes; default 5.",
            },
            "write": {"type": "boolean", "default": False},
            "preview_digest": string("Digest from the reviewed preview."),
            "audit_dir": string("Writable absolute audit directory."),
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": [
            "operation_id",
            "environment",
            "project",
            "plan",
            "platform",
            "build",
            "testcase_external_id",
            "bug_ids",
            "status",
        ],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
}


CREATE_BUILD_TOOL: dict[str, Any] = {
    "name": "testlink_create_build",
    "description": (
        "Preview or create one build in an exact project/plan. Refuses an existing name; "
        "write needs preview_digest and is verified by readback."
    ),
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for audit and resume."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "project": string("Exact name."),
            "plan": string("Exact name."),
            "name": string("New build name; no surrounding spaces."),
            "notes": {"type": "string", "description": "Build notes."},
            "release_date": string("YYYY-MM-DD."),
            "active": {"type": "boolean", "default": True},
            "open": {"type": "boolean", "default": True},
            "write": {"type": "boolean", "default": False},
            "preview_digest": string("Digest from the reviewed preview."),
            "audit_dir": string("Writable absolute audit directory."),
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": ["operation_id", "environment", "project", "plan", "name"],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
}


MARK_AUTOMATED_TOOL: dict[str, Any] = {
    "name": "testlink_mark_automated",
    # Kept short on purpose: batch-import loads every schema up front. IDs are bounded
    # server side, and env_file/timeout fall back to the registration's settings.
    "description": "Preview, then set plan-linked testcase versions still Manual to Automated (write needs preview_digest).",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": {"type": "string"},
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "project": string("Exact name."),
            "plan": string("Exact name."),
            "platform": string("Exact name."),
            "testcase_external_ids": {"type": "array", "items": {"type": "string"}},
            "write": {"type": "boolean"},
            "preview_digest": {"type": "string"},
            "audit_dir": {"type": "string"},
        },
        "required": ["operation_id", "environment", "project", "plan", "platform", "testcase_external_ids"],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
}


LATEST_RESULTS_TOOL: dict[str, Any] = {
    "name": "testlink_get_latest_results",
    "description": (
        "Read the latest execution of many testcases on one exact build/platform in one call. "
        "With expected_status, only rows that differ are listed. Status n = not run."
    ),
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for this lookup."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "project": string("Exact name."),
            "plan": string("Exact name."),
            "platform": string("Exact name."),
            "build": string("Exact name."),
            "testcase_external_ids": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 1000,
            },
            "all_in_plan": {
                "type": "boolean",
                "default": False,
                "description": "Read every testcase in the plan/platform instead of a list.",
            },
            "expected_status": {"type": "string", "enum": ["p", "f", "b"]},
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": ["operation_id", "environment", "project", "plan", "platform", "build"],
    },
    "annotations": {"readOnlyHint": True},
}


LIST_OTHER_TASKS_TOOL: dict[str, Any] = {
    "name": "testlink_list_other_tasks",
    "description": "List your own recorded working hours (Other Tasks), with totals per date. Read-only.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for this lookup."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "start_date": string("YYYY-MM-DD, with end_date; default is the last 7 days."),
            "end_date": string("YYYY-MM-DD, with start_date."),
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": ["operation_id", "environment"],
    },
    "annotations": {"readOnlyHint": True},
}


SUBMIT_OTHER_TASK_TOOL: dict[str, Any] = {
    "name": "testlink_submit_other_task",
    "description": (
        "Preview, then record or correct one of your own working-hours entries (Other Tasks). Entries "
        "cannot be deleted through the API. Never updates Redmine. Write needs preview_digest."
    ),
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for audit and resume."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "submit_date": string("YYYY-MM-DD. For a correction: the entry's current date."),
            "task_id": {"type": "integer", "minimum": 1, "description": "Only to correct an existing entry."},
            "new_submit_date": string("Correction only: move the entry to this date."),
            "task_type": {
                "type": "integer",
                "enum": [1, 2, 3, 4],
                "description": "1 Task, 2 Off, 3 Auto Scripting, 4 TC create/modify. A correction cannot change to or from Off.",
            },
            "working_time": {"type": "number", "exclusiveMinimum": 0, "maximum": 24, "description": "Hours."},
            "project": string("Exact name, with plan. Not for Off."),
            "plan": string("Exact name, with project. Not for Off."),
            "title": string("Not for Off. Types 3 and 4: case IDs such as PRJ-123, PRJ-124."),
            "details": {"type": "string"},
            "rm_id": {"type": "integer", "minimum": 1, "description": "Redmine issue, reference link only."},
            "write": {"type": "boolean", "default": False},
            "preview_digest": string("Digest from the reviewed preview."),
            "audit_dir": string("Writable absolute audit directory."),
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": ["operation_id", "environment", "submit_date"],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
}


LIST_RELEASE_NOTES_TOOL: dict[str, Any] = {
    "name": "testlink_list_release_notes",
    "description": (
        "List release notes assigned to you on open builds, with their latest verify result. Read-only: "
        "it never submits a result or closes an issue."
    ),
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for this lookup."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "build_id": {"type": "integer", "minimum": 1},
            "testplan_id": {"type": "integer", "minimum": 1},
            "release_note_id": {"type": "integer", "minimum": 1},
            "pending_only": {"type": "boolean", "default": False, "description": "Only notes without a result."},
            "include_details": {
                "type": "boolean",
                "default": False,
                "description": "Full details and notes; can be very long, so combine with release_note_id.",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": ["operation_id", "environment"],
    },
    "annotations": {"readOnlyHint": True},
}


SUBMIT_RELEASE_NOTE_RESULT_TOOL: dict[str, Any] = {
    "name": "testlink_submit_release_note_result",
    "description": (
        "Preview, then submit the verify result of one release note assigned to you. This also changes the "
        "linked issue: p and x close it, f returns it, a sets Pending. The user decides the result; write "
        "needs preview_digest."
    ),
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "operation_id": string("Stable ID for audit and resume."),
            "environment": {"type": "string", "enum": ["corp", "sandbox"]},
            "release_note_id": {"type": "integer", "minimum": 1},
            "status": {
                "type": "string",
                "enum": ["p", "f", "a", "x"],
                "description": "p Pass, f Fail, a Waived (Fix notes only), x Can't be verified. Omit to update notes only.",
            },
            "execution_duration": {"type": "integer", "minimum": 1, "description": "Minutes; required with status."},
            "notes": string("Also written to the linked issue. Required without status."),
            "build_id": {"type": "integer", "minimum": 1, "description": "Narrows the lookup."},
            "write": {"type": "boolean", "default": False},
            "preview_digest": string("Digest from the reviewed preview."),
            "audit_dir": string("Writable absolute audit directory."),
            "env_file": {"type": "string"},
            "timeout": {"type": "integer", "minimum": 1, "default": 60},
        },
        "required": ["operation_id", "environment", "release_note_id"],
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False},
}


TOOLS = [
    RESOLVE_EXECUTION_TARGET_TOOL,
    LATEST_RESULTS_TOOL,
    REPORT_EXECUTION_TOOL,
    LINK_BUG_TOOL,
    CREATE_BUILD_TOOL,
    CREATE_TESTCASE_TOOL,
    UPDATE_TESTCASE_TOOL,
    MARK_AUTOMATED_TOOL,
    LIST_OTHER_TASKS_TOOL,
    SUBMIT_OTHER_TASK_TOOL,
    LIST_RELEASE_NOTES_TOOL,
    SUBMIT_RELEASE_NOTE_RESULT_TOOL,
    *(tool for tool in LEGACY_TOOLS if tool["name"] not in EXCLUDED_LEGACY_TOOLS),
]


TOOLSET_ENV = "TESTLINK_MCP_TOOLSET"
# An unset toolset must not expose write tools or the legacy delete/create tools that
# "all" carries; write surfaces (execution, maintenance) and "all" are explicit opt-ins.
DEFAULT_TOOLSET = "discovery"
# Site-specific tools that need their own endpoint configuration: only their own toolset (or
# "all") exposes them, so the default discovery surface stays the same without that setup.
OPT_IN_TOOLSETS: dict[str, set[str]] = {
    "worktime": {"testlink_list_other_tasks", "testlink_submit_other_task"},
    "release-verify": {"testlink_list_release_notes", "testlink_submit_release_note_result"},
}
TOOLSETS: dict[str, set[str]] = {
    **OPT_IN_TOOLSETS,
    "integration": {"testlink_report_execution", "testlink_link_bug"},
    "execution": {
        "testlink_resolve_execution_target",
        "testlink_get_latest_results",
        "testlink_report_execution",
        "testlink_link_bug",
        "testlink_create_build",
        "testlink_list_projects",
        "testlink_list_plans",
        "testlink_list_platforms",
        "testlink_list_builds",
        "list_test_cases",
        "get_test_case",
        "get_last_result",
    },
    "maintenance": {
        "testlink_resolve_execution_target",
        "testlink_create_testcase",
        "testlink_update_testcase",
        "testlink_mark_automated",
        "testlink_list_projects",
        "testlink_list_suites",
        "testlink_find_suites",
        "list_test_cases",
        "get_test_case",
    },
    "discovery": {
        tool["name"]
        for tool in TOOLS
        if bool(tool.get("annotations", {}).get("readOnlyHint"))
        and not any(tool["name"] in names for names in OPT_IN_TOOLSETS.values())
    },
    # The read side of "execution" without the legacy duplicates and catalog tools in "discovery".
    "lookup": {
        "testlink_resolve_execution_target",
        "testlink_get_latest_results",
        "testlink_list_projects",
        "testlink_list_plans",
        "testlink_list_platforms",
        "testlink_list_builds",
        "list_test_cases",
        "get_test_case",
        "get_last_result",
    },
    "all": {tool["name"] for tool in TOOLS},
}
# Usage-profile presets shared by name with redmine-mcp; see docs/claude-setup.md.
PRESETS: dict[str, tuple[str, ...]] = {
    "batch-import": ("execution", "maintenance"),
    "manual-qa": ("execution",),
    "bug-tracking": ("lookup",),
}


def tools_for_toolset(toolset: str | None = None) -> list[dict[str, Any]]:
    allowed = resolve_tool_names(
        toolset or os.environ.get(TOOLSET_ENV, DEFAULT_TOOLSET),
        toolsets=TOOLSETS,
        presets=PRESETS,
        env_name=TOOLSET_ENV,
    )
    return [tool for tool in TOOLS if tool["name"] in allowed]
