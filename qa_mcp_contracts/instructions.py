"""MCP `instructions` text that each server returns from `initialize`.

A client may show this text to the model at session start. It points to the skill that holds the
workflow and repeats the write rule for sessions without the skill. It is guidance only: preview,
digest and environment checks stay enforced by the servers.
"""

from __future__ import annotations


def skill_instructions(skills: str) -> str:
    return (
        f"Before the first preview or write in a session, load the matching skill if it is available: {skills}. "
        "Skip this when a loaded skill already covers the task. "
        "With or without a skill: preview first, show the user the environment, target and content, "
        "and write only after their explicit confirmation, with the unchanged preview_digest."
    )


TESTLINK_INSTRUCTIONS = skill_instructions(
    "`testlink-execution` (results, builds, bug links), `testlink-testcase-maintenance` (create or update testcases), "
    "`testlink-worktime` (working hours) or `testlink-release-verify` (release note results)"
)
REDMINE_INSTRUCTIONS = skill_instructions("`redmine-issue`")
QA_INSTRUCTIONS = skill_instructions("`qa-report-import`")
