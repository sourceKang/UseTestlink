# TestLink MCP v2

`testlink-mcp` v2 is the TestLink-only adapter in the multi-agent QA architecture. It does not expose report-to-Redmine orchestration and does not accept Redmine credentials or Redmine fields.

The legacy `testlink-agent-mcp` entrypoint remains available during migration. The `testlink-mcp` console entrypoint now targets the pure v2 server.

## Configuration

Use a TestLink-only env file:

```text
TESTLINK_MCP_ENV_FILE=<absolute env file path>
TESTLINK_AGENT_PROFILE=corp|sandbox
TESTLINK_URL=<TestLink URL>
TESTLINK_DEVKEY=<personal devKey>
TESTLINK_AUTHOR_LOGIN=<login>
TESTLINK_TESTER_ID=<your numeric TestLink user ID>      # required by testlink_link_bug only
TESTLINK_BUG_LINK_ENDPOINT=<bug-link script name>       # required by testlink_link_bug only
TESTLINK_WEB_BASE_URL=<TestLink web root>              # optional, same host as TESTLINK_URL
TESTLINK_OTHER_TASKS_ENDPOINT=<script name>            # required by the worktime toolset only
TESTLINK_RELEASE_NOTE_ENDPOINT=<script name>           # required by the release-verify toolset only
```

`TESTLINK_AGENT_PROFILE` is mandatory and fails closed when omitted. Do not place Redmine credentials in the TestLink MCP env file.

`TESTLINK_TESTER_ID` is the TestLink user recorded as the tester of executions written by
`testlink_link_bug`. Set it to your own user ID; it has no default, and the tool fails with
`CONFIG_MISSING` (or `CONFIG_INVALID` when it is not numeric) instead of falling back to a
shared account. It is not a tool argument. `TESTLINK_BUG_LINK_ENDPOINT` is the script name
of the corporate bug-link endpoint under the TestLink web root (for example `name.php`, no
path or query); ask the TestLink administrator for it. It also has no default and is part of
the reviewed preview. `TESTLINK_WEB_BASE_URL` is only needed when the
web root cannot be derived from `TESTLINK_URL` (the part before `/lib/api/` or
`/index.php`); it must use http(s) on the same host and port as `TESTLINK_URL`.

## Protected Execution

Use `testlink_resolve_execution_target` when names need validation. It resolves the exact
project, plan, platform, build, and optional testcase in one read-only MCP call. Missing or
non-unique values fail; suggestions are diagnostic only and are never selected automatically.

`testlink_report_execution` requires:

- caller-generated `operation_id`
- explicit `environment`
- exact project, plan, platform, and build/build ID
- external testcase ID
- status and notes

The first call defaults to preview and returns a SHA-256 `preview_digest`. A write call must provide the same digest for the unchanged resolved target and TestLink payload. Target changes between preview and write require a new preview.

Execution writes append records. The protected tool does not expose overwrite or deletion. TestLink notes may contain Coordinator-generated Redmine traceability, but the TestLink MCP never calls Redmine.

TestLink's XML-RPC `reportTCResult` answers with a list of structs (for example
`[{"status": true, "id": 3043053}]`), not a bare mapping. The server reads the execution ID
from that shape, and also inspects the response for a rejection: an error struct (`code`
present or `status: false`) or an unrelated answer such as a platform list, which XML-RPC
returns instead of a result when the platform is missing or ambiguous. Either case raises a
failure instead of recording a successful execution.

Every attempted write creates a redacted `started` audit under `<data dir>/testlink_audit/` by default (`%LOCALAPPDATA%\testlink-agent` or `TESTLINK_AGENT_DATA_DIR`; see `docs/workflow.md` Audit Locations) and updates the same record to success or failure.

## Protected Bug Linking

`testlink_link_bug` (in `execution`, and in `integration` for qa-integration-agent imports that create
Redmine bugs, unless `testlink_bug_link` is false; see `docs/workflow.md`) links Redmine bug IDs to one
testcase through the corporate custom bug-link endpoint, because TestLink's bug links have
no native XML-RPC write. The endpoint's script name is site configuration and is not recorded
in this repository: set `TESTLINK_BUG_LINK_ENDPOINT` (a bare `name.php`) in the TestLink MCP
env file; there is no default. The request is sent directly (no proxy) to the web root derived
from `TESTLINK_URL`.

Inputs: caller-generated `operation_id`, explicit `environment`, exact project, plan,
platform, and build names, a plain external testcase ID (`PRJ-1234`; a `_<n>` step suffix is
rejected because the endpoint would report only that step), 1-20 numeric Redmine `bug_ids`,
`status` (`p`, `f`, `b`), optional `notes`, and `execution_duration` (minutes, default 5).
The target is resolved with the same exact XML-RPC lookup as
`testlink_resolve_execution_target`; zero or multiple matches fail, and the testcase must be
in the selected plan/platform. No name lookup goes through the custom endpoints.

The first call is a preview and performs no write. It shows the resolved target, the testcase
(`id`, `name`, and `version_id` read from the plan row's `tcase_id`, `tcase_name`, and
`tcversion_id`), bug IDs, the status that will be written, `tester_id` (from
`TESTLINK_TESTER_ID`), notes, `execution_duration_minutes`, endpoint, and `preview_digest`,
plus these side effects:

- Linking always appends one TestLink execution with the given status; there is no
  link-only mode. A status other than `f` adds a preview warning. The execution duration is
  written in minutes and defaults to 5, as in the corporate reference script.
- The first link of a Redmine issue in a build makes TestLink add the Redmine note
  "The bug is still exist on <project> <build>, please double check the issue" to that issue.
  This also happens when the issue is Resolved or Closed, where RD may read it as a failed
  retest. The note does not change the issue's `updated_on`, so anything that detects Redmine
  changes by `updated_on` misses it; read the issue's journals to see it.
- TestLink does not confirm the link. Bug IDs unknown to the plan's issue tracker are skipped
  silently.

The preview also lists `pre_write_checks`. testlink-mcp holds no Redmine credentials, so the
caller reads each bug's status with redmine-mcp `redmine_get_issue` and tells the user when an
issue is Resolved or Closed. A missing testcase id or name adds a warning; verify the testcase
on the TestLink page before writing.

A write needs a boolean `write: true` (any other value stays a preview) and the unchanged
`preview_digest`. It records a redacted `started` audit, calls the endpoint once, requires the
response to echo the request (`issue_id:`), and reads the latest execution back with
`getLastExecutionResult` to compare status and tester. The result and audit are
`status=submitted`, `verification_status=link_unverified`: no known API reads the
links back, so the link must be checked on the TestLink page. A readback that does not
match adds a warning but does not change the outcome.

Resume and failure rules for one `operation_id`:

- Same digest already `submitted`: returns `skipped-resume` without sending again.
- Any `started` or `indeterminate` attempt (no echo, HTTP error, interrupted call):
  every later write fails closed with `LINK_BUG_INDETERMINATE`; check the testcase on the
  TestLink page, then use a new `operation_id` only if the link is missing.
- `submitted` with a different digest: `LINK_BUG_OPERATION_REUSED`; use a new `operation_id`.

This tool never closes Redmine issues or changes their status, assignee, or version.

## Batch Latest Results

`testlink_get_latest_results` is read-only and is in `lookup`, `execution`, and `discovery`. It
resolves the exact project, plan, platform, and build once, then reads the latest execution of
every requested testcase on that build and platform:

- Pass `testcase_external_ids` (up to 1000 plain IDs) or `all_in_plan=true`, not both.
- `status_counts` summarizes the results; `n` means the testcase has no execution on that build.
- With `expected_status` (`p`, `f`, or `b`), `rows` lists only the testcases that differ and
  `rows_omitted` counts the rest, so verifying a 254-case import costs one call and a short answer.
  `all_match_expected` is true only when every testcase matched and none was missing or failed.
- Testcases outside the plan/platform go to `not_in_plan`; a read error for one testcase goes to
  `errors` without failing the others. Each testcase is still one `getLastExecutionResult` call to
  TestLink, so large batches take time but not conversation tokens.

The `lookup` toolset is the read side of `execution` (target resolution, project/plan/platform/build
lists, testcase reads, and latest results) without the legacy duplicates and catalog tools that
`discovery` also carries.

## Working Hours and Release Note Lists

These tools use site-specific JSON endpoints under the TestLink web root. Each is exposed only by
its own toolset (or `all`), never by `discovery` or a preset:

| Toolset | Tool | Returns |
|---|---|---|
| `worktime` | `testlink_list_other_tasks` | your recorded working hours, with totals per date |
| `worktime` | `testlink_submit_other_task` | preview, then record or correct one working-hours entry |
| `release-verify` | `testlink_list_release_notes` | release notes assigned to you on open builds, with the latest result |
| `release-verify` | `testlink_submit_release_note_result` | preview, then submit one verify result; **changes the linked issue** |

Set `TESTLINK_OTHER_TASKS_ENDPOINT` or `TESTLINK_RELEASE_NOTE_ENDPOINT` to the script name (a bare
`name.php`) from the TestLink administrator; without it only the tools of that toolset return `CONFIG_MISSING`.
The tools send `TESTLINK_DEVKEY` in a request header, always over https (also when `TESTLINK_URL`
uses http) and never through a redirect. Generating a new API key in TestLink invalidates the
current one for every other tool too.

- `testlink_list_other_tasks`: pass both `start_date` and `end_date`, or neither for the last 7 days.
  `working_time` is in hours. Empty fields (`details`, `region`, `rm_id`, `rm_linked`) are left out.
- `testlink_list_release_notes`: filter with `build_id`, `testplan_id`, `release_note_id`, or
  `pending_only`. `status_counts` covers every assigned note; `matched` and `next_offset` cover the
  filtered list. `execution_duration` is in minutes. Lists give `details_chars` and a 200-character
  notes excerpt; use `include_details=true` with `release_note_id` for the full text. TestLink returns
  at most 500 notes, and a warning says when the list may be cut.

Both writes run the same code as the TestLink web page, so TestLink may also send its usual notification
e-mails; the endpoint does not say to whom. A documented rejection (HTTP 4xx, or a 502 that the endpoint
itself explains in JSON because the issue tracker is unreadable) stored nothing and can be retried with
the same preview. HTTP 500, any other 502, or a timeout may have stored something.

### Recording working hours

`testlink_submit_other_task` handles one entry per call, for the API key owner only:

- New entry: `submit_date`, `task_type`, `working_time` (hours), and, except for Off, `project`, `plan`
  (exact names) and `title`. `task_type` and `submit_date` have no default.
- Correction: `task_id` with the entry's current `submit_date`, plus only what changes: `working_time`,
  `title`, `details`, `rm_id`, `task_type`, the test plan (`project` and `plan` together) or the date
  (`new_submit_date`). Omitted fields keep their value. Types 3 and 4 need testcase IDs as title. Changing
  to or from Off is refused, because the endpoint does not document what happens to the title and plan.
  The API cannot delete an entry.
- The preview shows the request, the entries already recorded that day, the day total before and after,
  and possible duplicates (same type, plan and title). A day above 24 hours is refused. A move shows both
  dates, and is only verified when the entry is on the new date and gone from the old one.
- Write with the same input, `write=true` and the unchanged `preview_digest`, after the user confirmed.
  If the corrected entry or the possible duplicates changed since the preview, preview again.
- The entry is read back; a verified write returns only its id, date and the day totals, and the audit file
  keeps the whole entry. `OTHER_TASK_INDETERMINATE` or `OTHER_TASK_READBACK_MISMATCH` means it may have
  been stored: never resend, check the date with `testlink_list_other_tasks` first. Later writes of that
  `operation_id` stay blocked.
- Redmine is never updated: `rm_id` is a reference link, `rm_linked` and `user_id` are not offered, and an
  entry already linked to a Redmine issue is refused with `LINKED_TASK_UNSUPPORTED`.

### Submitting a release note result

`testlink_submit_release_note_result` handles one release note per call. TestLink stores an execution,
writes the result to the related testcases, and changes the linked Redmine/Jira issue:

| `status` | Meaning | Linked issue |
|---|---|---|
| `p` | Pass | closed |
| `f` | Fail | returned |
| `a` | Waived, Fix notes only | Pending |
| `x` | Can't be verified | closed, although nothing was verified |

- `execution_duration` (minutes) is required with a status. Without a status only `notes` is updated;
  Retest notes accept nothing else.
- The user decides the result. Before asking for confirmation, read the issue with `redmine_get_issue`
  (see `pre_write_checks`) and show its current status with the preview: note, issue, effect, related
  testcases, notes, and duration.
- The linked issue must already be released; otherwise TestLink refuses a status with HTTP 409. Every
  write, notes only included, adds an execution record.
- Write with the same input, `write=true` and the unchanged `preview_digest`. Any change to the note, such
  as a result submitted on the web page, needs a new preview.
- Success needs both the stored result, read back, and the issue status reported by TestLink.
  `RELEASE_NOTE_ISSUE_MISMATCH` means the result was stored but the issue does not have the expected status.
  The status a Fail returns to differs per site, so it is reported and only refused when it is empty or
  still Closed, Resolved, Released or Pending.
- After `RELEASE_NOTE_INDETERMINATE` or any mismatch never resend: check the note and the issue first.
- Writing the first related testcase's steps and assigning notes to others are not supported.

## Listing Suite Testcases

`list_test_cases` returns one page of a suite's testcases: `limit` (default 200, max 1000) and
`offset` (default 0), with `total_count` and `next_offset` (null on the last page). The default
`details: "simple"` returns compact rows (`external_id`, `testcase_id`, `name`, and `version` when
TestLink sends one); read a testcase's content with `get_test_case`. `details: "full"` keeps each
raw TestLink record with its content; it is far larger, and TestLink has answered it with HTTP 500
on a suite of a few hundred testcases. Through 1.9.11 the default was `full` with the raw record on
every row and no paging.

## Protected Build Creation

`testlink_create_build` creates one build in an exact project and plan. It is in the
`execution` toolset (and therefore in `manual-qa` and `batch-import`).

- Preview is the default. It resolves the exact project and plan, compares the name with the
  plan's existing builds (ignoring case and repeated spaces), and reports `duplicate_found`
  with the matching builds; a duplicate makes `planned_write=false`.
- The name must not start or end with spaces; `release_date` must be `YYYY-MM-DD`; `active`
  and `open` are booleans (default true).
- A write needs the unchanged `preview_digest`. It re-checks for a duplicate (`BUILD_EXISTS`),
  writes a `started` audit, calls `tl.createBuild`, and reads the plan's builds back. Only
  exactly one matching build (with the returned id, when TestLink returns one) is `verified`.
- An explicit TestLink error struct is recorded as `failed` (`BUILD_REJECTED`). A transport
  error after the call is `indeterminate`; a missing readback is `verification_failed`
  (`BUILD_READBACK_MISMATCH`). A retry with the same operation and digest reads the builds first:
  it records success when exactly one matching build exists, and otherwise refuses with
  `BUILD_WRITE_INDETERMINATE` instead of creating a possible duplicate.

## Marking Testcases Automated

A result uploaded through the XML-RPC API is always stored as an automated execution
(`reportTCResult` inserts `TESTCASE_EXECUTION_TYPE_AUTO`), but the testcase version keeps the
execution type it was created with, usually Manual. The testcase page shows that attribute, so
testcases fed by automation can still read Manual. `testlink_mark_automated` is the separate,
confirmed step that sets it. It is in the `maintenance` toolset (and therefore in `batch-import`).

- Preview is the default. It resolves the exact project, plan, and platform, reads the plan's
  testcases once, and lists in `to_mark` each requested testcase whose plan-linked version is not
  Automated (`already_automated` counts the rest). A testcase outside the plan/platform fails the
  call with `NOT_IN_PLAN`; up to 1000 plain IDs are accepted.
- The digest covers the target and each testcase's id and plan-linked version, not the current
  types, so a retry after a partial write keeps the same digest. A changed linked version needs a
  new preview.
- A write needs the unchanged `preview_digest`. It writes a `started` audit, calls
  `tl.setTestCaseExecutionType` (execution type 2) only for testcases that are not yet Automated,
  and reads the plan's testcases back. Only all testcases Automated is `verified`; otherwise the
  call fails with `MARK_AUTOMATED_INCOMPLETE` and lists them, and the same operation and digest
  can be retried. A retry after success returns `skipped-resume` without calls. TestLink echoes the
  request (devKey included) in its answer, so the response is never stored.
- The change updates the testcase version itself: TestLink records the uploader as its last
  modifier. Executions already recorded are not touched.

## Protected Testcase Maintenance

The pure server exposes `testlink_create_testcase` and `testlink_update_testcase`. Both
require a caller-generated `operation_id`, explicit `corp|sandbox` environment, preview
first behavior, and a matching `preview_digest` for write.

Logical steps default to one TestLink row:

```text
single_step=true,  allow_multi_row=false -> one row
single_step=false, allow_multi_row=false -> reject
single_step=false, allow_multi_row=true  -> explicitly authorized multiple rows
single_step=true,  allow_multi_row=true  -> reject inconsistent policy
```

Before write, the server validates the final payload row count and matching non-empty
Action/Expected numbering. After create/update, it resolves the testcase identity, calls
`getTestCase`, normalizes TestLink rich-text line breaks, and compares every written field.
Only an exact normalized match returns `verification_status=verified`.

If TestLink accepted the XML-RPC write but readback differs, the tool returns an error and
records `verification_failed` with redacted expected/readback digests and mismatch fields.
It does not overwrite or delete content. A retry with the same operation identity reads the
audited testcase first and refuses a possible duplicate write when the outcome cannot be
proven.

## Tool Boundary

Set `TESTLINK_MCP_TOOLSET` to one name or a comma-separated list. Each name is a toolset
(`discovery`, `lookup`, `execution`, `maintenance`, `integration`, `worktime`, `release-verify`, `all`) or a usage-profile preset, and
the server exposes the union. Unknown or empty names fail closed. Codex and Claude should enable
only the task-specific surface; `integration` is reserved for the coordinator child process.

| Preset | testlink-mcp toolsets | For |
|---|---|---|
| `batch-import` | `execution`, `maintenance` | automation result import, build creation, testcase upkeep |
| `manual-qa` | `execution` | per-testcase results and Redmine bug links |
| `bug-tracking` | `lookup` | read-only lookups |

The same preset names select the matching redmine-mcp surface (see `docs/redmine-mcp.md`), so a
project can set one profile name on every server it registers.

When `TESTLINK_MCP_TOOLSET` is unset, the server exposes only the read-only `discovery`
toolset. Write tools (`execution`, `maintenance`, `worktime`) and `all` — which also carries legacy tools
such as `delete_execution` and `add_case_to_plan` — must be selected explicitly. Releases up to
v1.9.0 defaulted to `all`, so a registration without the variable exposed those tools.

`TESTLINK_MCP_BATCH_SESSION=1` is also reserved for that child: qa-integration-agent sets it
only on the child it keeps open for one preview/execute batch, so the child authenticates and
resolves the exact target once for that batch. Do not set it on a long-running server; without
it every call resolves the target again.

The v2 server excludes:

- `testlink_upload_report`
- legacy `report_result`
- legacy `report_results_batch`
- legacy `link_bug` (replaced by the protected `testlink_link_bug`)
- legacy `create_build` (replaced by the protected `testlink_create_build`)
- `overwrite_result`
- legacy `create_test_case`
- legacy `update_test_case`

The compatibility server continues to expose the old tools until the Coordinator migration and shadow validation are complete.

## Local Registration

```toml
[mcp_servers.testlink-mcp]
command = "python"
args = ["-m", "testlink_mcp.server"]
cwd = "D:\\UseTestlink"

[mcp_servers.testlink-mcp.env]
TESTLINK_MCP_TOOLSET = "execution" # discovery, execution, maintenance, integration, all, or a preset
TESTLINK_MCP_ENV_FILE = "D:\\UseTestlink\\local\\testlink_mcp.env"
```

Restart the Codex task after changing MCP registration so its tool snapshot is refreshed.
