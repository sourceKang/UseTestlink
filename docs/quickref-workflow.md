# Workflow Quick Reference

Task-time summary of `docs/workflow.md` for report imports and TestLink execution writes. Read
the full document only for the cases listed at the end.

## Targets And Confirmation

- `operation_id` is stable; environment is explicit `corp` or `sandbox`.
- Project, plan, platform, build, and testcase are exact. Zero or several matches stop; a missing
  platform is never replaced by another one.
- `qa_preview_report_artifact` writes nothing. It stores the redacted plan in an artifact and
  returns a bounded summary plus `preview_digest`. Do not paste per-item payloads into chat.
- Review items with `qa_read_preview_artifact` (`items` / `warnings` / `ignored`, `offset` +
  `limit` default 5, max 50, follow `next_offset` until null; `limit: 1` for large items).
- Execute with `qa_execute_preview_artifact`: same `operation_id`, `preview_artifact`, unchanged
  digest, `write: true`. A changed report, target, template, custom field, or Redmine opt-in
  needs a new preview.

## Report Rules

- Readiness: `Completeness` Incomplete / not evaluated or any `Case ID Drift` -> `REPORT_NOT_READY`.
  Only a user-accepted reason may go in `readiness_override_reason`. A missing Completeness line is
  a warning only.
- Multi-node `reports`: every report has the same testcases. Status: any Fail/Error -> `f`, else
  any Pass -> `p`, else any Blocked -> `b`, else `skip_policy`. Duration is the longest node, in
  minutes. Redmine dedupe uses the lead failing node.
- Unknown report schemas fail fast; never guess a format.

## Redmine During Import

- Bugs are created only with `redmine_create_bugs: true`. Open dedupe match -> reuse and add an
  evidence comment after the TestLink write; closed match -> warning, never reopen.
- `testlink_bug_link` follows bug creation by default: a failed testcase with a bug is written by
  `testlink_link_bug` (one execution with result + link). Report "submitted", never "linked":
  the server does not confirm the link, and the first link per build adds a Redmine note.
- Execution notes carry `REDMINE-ID`, `REDMINE-URL`, `REDMINE-REUSED`.
- The import never closes issues or changes status, assignee, or fixed version.

## Partial Failure And Resume

- Resume with `qa_resume_preview_artifact` and the same artifact and audit; never start a fresh
  bulk write. Completed TestLink writes are skipped; a created Redmine issue is reused.
- Audits: `<audit_dir>/<operation_id>-qa-workflow-*.json`, plus `testlink/` and `redmine/`
  beneath it. Default root `<data dir>/qa_audit` (`TESTLINK_AGENT_DATA_DIR` or
  `%LOCALAPPDATA%\testlink-agent`). An unwritable audit directory stops before any write.
- An unclear readback is not a success; do not write again before checking.

## Read docs/workflow.md When

- Adding or changing a report schema, or a JUnit ID-mapping question (Report Schema Validation).
- Resuming an operation made before the current audit layout (Audit Locations).
- Executing a preview artifact built by an older version (Test Environment, bug-link default).
- Dedupe key composition, release-note format, or secret-redaction surfaces.
