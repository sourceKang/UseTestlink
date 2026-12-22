# TestLink Agent Workflow

## v2 Recommended Flow

The recommended integrated path is `qa-integration-agent` -> ownership-specific MCP servers. The legacy combined upload remains a compatibility path only.

```text
1. Assign stable operation_id and explicit corp|sandbox environment
2. Parse and strictly validate legacy-web-ems-report-v1
3. Resolve exact TestLink project/plan/platform/build
4. Ask redmine-mcp for dedupe-aware bug previews when explicitly enabled
5. Ask testlink-mcp for execution previews
6. Persist the exact plan/review artifact and return a compact aggregate preview plus preview_digest; perform zero writes
7. Review the artifact and wait for explicit confirmation of its unchanged digest
8. Execute by preview_artifact reference; verify the report hash before any external write
9. Write TestLink execution with Redmine traceability
10. If an issue was reused, append Redmine evidence after TestLink succeeds
11. Save service audits and the item-level workflow audit
12. Validate traceability; resume only missing actions after partial failure
```

The platform and build are exact inputs. A missing requested platform is a target validation failure; the coordinator must not replace it with another existing platform without a new user-selected preview.

### Batch Sessions

A preview, execute, or resume batch keeps one stdio child per ownership-specific MCP open
for the whole batch instead of starting one child per testcase. Each testcase still makes its
own `testlink_report_execution` preview/write call with its own child operation id, preview
digest, and TestLink operation audit, and the workflow audit is still persisted after every
item. The TestLink child of a batch authenticates and resolves the exact
project/plan/platform/build once, so child processes and name-resolution calls per batch are
constant instead of growing with the number of testcases. Execute starts a new batch child,
resolves once again, and still rejects any item whose resolved target digest differs from the
reviewed preview. A child that times out (`QA_MCP_TIMEOUT_SECONDS`, applied per call) or exits
is discarded; that item fails with a retryable error and resume handles it.

The execution duration sent to TestLink is the report duration in minutes (`execduration`,
rounded to four decimals as in the legacy upload).

### Audit Locations

All three audit layers of one operation live under one absolute root: the execute call's
`audit_dir`, or, on resume, the directory of the resumed workflow audit file.

```text
<audit_dir>/<operation_id>-qa-workflow-<id>.json   workflow audit (qa-integration-agent)
<audit_dir>/testlink/                              TestLink operation audits
<audit_dir>/redmine/                               Redmine bug/comment operation audits
```

The coordinator resolves the root to an absolute path and creates the directories it needs
before any TestLink or Redmine write. If one cannot be created, execute stops with
`AUDIT_DIR_NOT_WRITABLE` and the resolved absolute path, and nothing is written upstream. Each
child write then receives its directory explicitly as `audit_dir`; preview calls and preview
digests do not include it. MCP children inherit the client's working directory (Claude Desktop
uses `C:\Windows\System32`, which is not writable), so their relative default audit paths are
never used for coordinated writes. Because a resume derives the same root, child idempotency
checks always find earlier child audits. Any audit or preview file that cannot be written fails
the call with the absolute path in the error; the required audit is never skipped.

When a call omits `artifact_dir` or `audit_dir`, the default is an absolute per-user directory,
not a path relative to the working directory: `<data dir>/qa_previews`, `<data dir>/qa_audit`,
and, for direct testlink-mcp / redmine-mcp writes, `<data dir>/testlink_audit` and
`<data dir>/redmine_audit`. `<data dir>` is `TESTLINK_AGENT_DATA_DIR` when set, otherwise
`%LOCALAPPDATA%\testlink-agent` on Windows and `~/.testlink-agent` elsewhere. Resume keeps
using the directory of the given audit file, so audits written under an older default still resume.

Operations executed before this layout wrote child audits relative to the child's working
directory. Their completed items are still skipped from the workflow audit on resume. An item
whose earlier write was interrupted after its child `started` audit (the workflow audit shows it
failed or unfinished, not `success`) cannot be recovered from that old location: before resuming
such an operation, check the case's latest TestLink execution (and the Redmine issue) by hand.
Items whose child audit never existed, such as writes that failed creating it, are safe to resume.

### Multi-Node Report Import

When the same testcases ran on several nodes, pass one report per node to
`qa_preview_report_artifact` as `reports: [{label, path}]` instead of `report`. Exactly one of
`report` or `reports` is required. Labels must be non-empty, unique (case-insensitive), at most
64 printable characters, and each entry must point to a different existing file. Every report
is parsed with the normal report parser; unknown schemas still fail fast. The legacy
compatibility tools keep the single `report` contract.

Each testcase produces one TestLink execution:

- Every report must contain exactly the same testcases. A testcase missing from any report
  fails the preview with `INVALID_ARGUMENT` naming the report label and the missing IDs; a
  testcase repeated inside one report fails with `DUPLICATE_CASE`.
- Status: any node `Fail`/`Error` -> `f`; otherwise any `Pass` -> `p`; otherwise any `Blocked`
  -> `b`; otherwise every node skipped and `skip_policy` decides (`ignore` -> ignored,
  `blocked` -> `b`). The lead node is the first node in `reports` order with the winning status;
  its raw result becomes the item's `Result`.
- `execution_duration` is the longest node duration, in minutes.
- Notes keep the single-report lines (`Report File` lists every file) and add a `Node Results:`
  block with one line per node:
  `<label>: Result <raw>; duration <text>; target <Node Name> / <Node IP> / <Node Chassis>; firmware <Card FW>; report <file name>`
  (`-` replaces a missing header value; `; firmware ...` is left out when the report lists no card firmware).
- Redmine dedupe, subject, and template tokens (`header.*`, `result.*`) use the lead failing
  node's result and header, so the dedupe key matches importing that node's report alone. The
  issue description adds `Failing Nodes:` and every node line; the retest evidence comment on a
  reused issue adds every node line.

The plan and the persisted artifact use contracts v2 (`schema_version: "2.0"`). They record
each report's label, path, file name, SHA-256, schema, and a header subset (Report generated
on, EMS Version, EMS Target, EMS Platform, Node Name, Node IP, Node Chassis, Card FW, Summary,
Total test time). `input_digest`
is the canonical digest of every `{label, sha256}` in `reports` order. Execute and resume
re-hash every report and refuse any change (`PREVIEW_MISMATCH` / `RESUME_MISMATCH`) before any
external write; the v2 workflow audit binds resume to every report hash as well. A
single-report preview keeps the v1 plan and audit shape.

### Test Environment In Execution Notes

A single-report import adds a `Test Environment:` block to every TestLink execution note, after
`Result:`, so each execution records what it ran on:

```text
Test Environment:
EMS: <EMS Version> / <EMS Target> / <EMS Platform>
Node: <Node Name> / <Node IP> / <Node Chassis>
Card FW: <card> <version>; <card> <version>
```

Each line is left out when its header values are missing, and the whole block when all are.
`Card FW` comes from the RestApi Auto header lines `<CARD>:<version>` (for example
`CARD1:V1.00(ABCD.0)b1`). A multi-node import puts each node's firmware on its `Node Results`
line instead. The notes are part of the TestLink preview digest, so a preview built by an
older version must be rebuilt before it is executed with this version.

### Report Readiness Gate

RestApi Auto reports (`legacy-web-ems-report-v1`) carry readiness lines above `Test Results:`:
`Completeness: Complete|Incomplete (X/Y selected tests have a result[; run interrupted])` or
`not evaluated (...)`, and `Case ID Drift: N (...)` when a service registered a TestLink id its
test did not declare. Every report (each one of `reports`) is checked right after parsing,
before any TestLink or Redmine preview call:

- `Completeness` starting with `Incomplete` or `not evaluated`, or any `Case ID Drift`, refuses
  the preview with `REPORT_NOT_READY`, naming the report label (or file name) and each line.
  Rerun the missing tests, fix the drift, or, only after the user accepts the risk, pass
  `readiness_override_reason`.
- With `readiness_override_reason`, the preview adds a `Readiness override accepted (...)`
  warning, and the plan, public preview, and workflow audit record
  `readiness_override: {reason, issues}`. The field exists only when an override was accepted,
  so other plans keep their shape and digest. Passing a reason when every report is ready is
  `INVALID_ARGUMENT`.
- A legacy report without a `Completeness` line (older RestApi Auto reports and other
  producers) only adds a `<report>: no Completeness header ...` warning. JUnit XML reports are
  not checked.

`testlink_upload_report` (CLI `upload-report`) applies the same rule with
`readiness_override_reason` / `--readiness-override-reason`; its preview lists
`readiness_warnings` and, when accepted, `readiness_override`, which the write audit also records.

## Confirmation Contract

- `qa_preview_report_artifact` is read-only, persists the exact redacted plan/review under `artifact_dir` (default `<data dir>/qa_previews`; the data dir is `TESTLINK_AGENT_DATA_DIR`, else `%LOCALAPPDATA%\testlink-agent` on Windows or `~/.testlink-agent` elsewhere), and returns its path plus canonical `preview_digest`.
- The conversational response is bounded: aggregate counts, warnings, target, a short testcase sample, artifact path, and digest. Exact per-item payloads stay in the review artifact.
- `qa_execute_preview_artifact` requires `write: true`, the same `operation_id`, the returned `preview_artifact`, and the matching digest. The coordinator loads that plan instead of rebuilding it from repeated arguments.
- Any changed report (any one of `reports`), target, template, custom field, or Redmine opt-in invalidates the digest and requires a new preview.
- `qa_resume_preview_artifact` uses the same preview artifact plus prior audit identity and completed item states; it is not a fresh bulk retry.

## Paginated Preview Review

`qa_read_preview_artifact` reads the digest-bound plan using `operation_id`,
`preview_artifact`, and `preview_digest`. It does not trust the separate stored `review`
copy. Read `items`, `warnings`, and `ignored` sections with `offset` and `limit`
(default 5, maximum 50), following `next_offset` until null. `section_counts` shows
which sections need review. Items contain exact redacted request and preview payloads.
Each page validates the digest again; a changed artifact requires a fresh preview.
Pagination limits rows rather than truncating payloads; use limit 1 for large items.
This local snapshot read does not revalidate remote state or the report file.
Execute retains the existing report-hash, confirmation, dedupe, and audit protections.

## Protected Bug Linking

`testlink_link_bug` links Redmine bug IDs to one TestLink testcase through the corporate
bug-link endpoint (`TESTLINK_BUG_LINK_ENDPOINT`). It is a direct `testlink-mcp` tool, and report
imports use it whenever the preview has `testlink_bug_link` (on by default with bug creation; see below).

```text
1. Resolve the exact project/plan/platform/build and confirm the testcase is in the plan/platform
2. Read each bug's Redmine status with redmine-mcp; flag Resolved/Closed issues to the user
   Preview: target, testcase id/name, bug IDs, status written with the link, tester_id, notes,
   execution duration (minutes), endpoint
3. Review the side effects: one new execution, an automatic Redmine note on the first link per
   build, and no server confirmation of the link
4. After explicit confirmation, write once with the unchanged preview_digest
5. Require the echoed response, read back the latest execution, record submitted/link_unverified
6. Check the link on the TestLink page; never report it as verified
```

An unresolved attempt (`started` or `indeterminate`) blocks every later write of that
`operation_id` with `LINK_BUG_INDETERMINATE`. The tool never closes issues or changes Redmine
status. See `docs/testlink-mcp-v2.md` for the full contract.

### Linking bugs during report import

`qa_preview_report_artifact` accepts `testlink_bug_link` (requires `redmine_create_bugs: true`).
Left unset it follows `redmine_create_bugs`, so an import that creates bugs links them by default;
pass `testlink_bug_link: false` to write failed results through `testlink_report_execution` with
notes only. The flag is part of the plan and its `preview_digest`, the preview shows it at the top
level and as `testlink_mode` per item, and a plan warning lists the side effects. Plans without the
flag (no bug creation, or explicitly false) keep their previous shape and digest.

Through 1.9.7 the flag defaulted to false. Preview artifacts store the plan, so an artifact made
before upgrading executes and resumes unchanged. The legacy `qa_execute_report_import` and
`qa_resume_report_import` rebuild the plan from arguments; for a plan made before upgrading with
bug creation and no flag, pass `testlink_bug_link: false` or they refuse it as a digest mismatch.

During execute, a failed testcase whose Redmine bug was created or reused is written through
`testlink_link_bug` instead of `testlink_report_execution`:

```text
1. Redmine bug created or reused (unchanged)
2. testlink_link_bug preview with bug_ids=[issue id], the same status and final notes
   (including REDMINE-ID), and execution duration rounded to whole minutes
3. The preview's project/plan/platform/build must match the planned TestLink target, else TARGET_CHANGED
4. Write with the link preview's digest; the audit item records testlink_mode=link-bug,
   testlink_link_status=link_unverified, the bug IDs, and the read-back execution id
5. A reused bug still gets its evidence comment
```

This writes one execution carrying both the result and the link, so the bug appears in the
testcase's TestLink bug list and in release-note checks. Testcases without a Redmine bug (for
example Pass) are written with `testlink_report_execution` as before. Each link uses its own child
operation (`<operation>-…-testlink-link`); resume retries a failed link with the same operation,
and `testlink_link_bug` refuses it with `LINK_BUG_INDETERMINATE` if the earlier attempt may have
reached TestLink. The coordinator child's `integration` toolset therefore includes
`testlink_link_bug`, and the TestLink MCP env file needs `TESTLINK_TESTER_ID` and
`TESTLINK_BUG_LINK_ENDPOINT`.

## Protected Testcase Maintenance

Use `testlink_create_testcase` and `testlink_update_testcase` for formal MCP testcase
maintenance. Do not call the legacy `create_test_case` or `update_test_case` names through
the pure server.

```text
1. Discover the exact project, suite, testcase, and version
2. Read the current testcase before an update
3. Supply logical action/expected pairs
4. Preview with single_step=true (default)
5. Review the one-row payload, target, row counts, and preview_digest
6. After explicit confirmation, write with unchanged inputs and digest
7. Read the testcase back from TestLink
8. Compare normalized row count and every written field
9. Return success only when readback matches; otherwise record verification_failed
```

Multi-row output is exceptional and requires both `single_step=false` and
`allow_multi_row=true`. Either value alone is rejected. The authorization is part of the
preview digest and cannot be reused after steps, target, environment, or row policy change.

For a default single-row write, Actions and Expected must contain the same non-empty,
contiguous logical step numbers. A successful XML-RPC response without matching readback is
an indeterminate/partial operation, not a success. Resume must inspect the prior audit and
readback before any retry so testcase creation is not duplicated.

This document defines the expected workflow for importing automation results into TestLink and linking Fail/Error results to corporate Redmine/eITS.

## Normal Upload Flow

```text
1. Load environment profile
2. Parse automation report
3. Validate report schema
4. Resolve TestLink project, plan, platform, and build
5. Map report entries to TestLink test cases
6. Compute Redmine dedupe keys for Fail/Error entries
7. Query Redmine for existing open issues
8. Produce preview
9. Wait for explicit user confirmation
10. Create or reuse explicitly enabled Redmine issues for Fail/Error
11. Write TestLink execution results with traceability
12. Write bidirectional traceability
13. Save local audit log
```

## Preview Requirements

Preview output must show:

- Target profile: `corp` or `sandbox`
- Report schema version
- TestLink project, plan, platform, build
- Number of parsed results
- Missing TestLink test cases
- Planned TestLink result writes
- For each Fail/Error result, whether Redmine will create or reuse an issue
- Dedupe key or a stable short digest of it
- Whether manager-only Redmine fields are blocked or enabled
- Resolved Severity label and built-in `priority_id`
- The distinct custom Priority field ID/value, including an explicit blank value
- The review artifact path containing each exact safe Redmine issue payload covered by the preview digest

Preview output must not contain API keys, devKeys, tokens, or passwords.

After a new Redmine issue is created, the service must read back and independently compare
the built-in Severity transport (`issue.priority.id`) and configured custom Priority field.
Verification failure is a partial operation and must retain the created issue identity in
audit so retry/recovery cannot create a duplicate.

## Report Schema Validation

The currently supported automation report schemas are:

```text
legacy-web-ems-report-v1
junit-xml-v1
```

The parser must fail fast when:

- The report is not valid UTF-8.
- The report does not contain `Test Results:` (legacy) or a `<testsuite>`/`<testsuites>` element (JUnit XML).
- The report does not contain at least one recognized TestLink result row (legacy) or one JUnit `<testcase>` carrying a recoverable TestLink external ID (JUnit XML).

Recognized legacy result rows use:

```text
[<External ID>][<Automation Test Function>] Result <Pass|Fail|Blocked|Skip|Skipped|Error> (<duration>)
```

`junit-xml-v1` accepts standard pytest JUnit XML. JUnit has no dedicated field for the
TestLink external ID, so it is recovered from the `<testcase>` `name` (checked before
`classname`), matching either the written-out form (`EMS1-3581`) or the pytest function
form (`test_ems1_3581_all_port_info`). A `<testcase>` without a recoverable ID is counted
under `Unmapped Tests` in the header and excluded from the parsed results instead of
failing the whole report; the report itself only fails when no `<testcase>` in it carries
a recoverable ID. `<failure>`/`<error>` map to `Fail`/`Error`, `<skipped>` maps to `Skipped`
(not uploaded by default, same as legacy `Skip`), and a `<testcase>` with none of those
child elements is `Pass`.

Unknown or changed report formats must be rejected instead of guessed. Add a new schema version and tests before accepting a new format.

## Redmine Dedupe Flow

Fail/Error results must be deduplicated before creating issues.

```text
dedupe_key =
  redmine_project_id
  testlink_project
  testlink_plan
  platform
  testcase_external_id
  failure_signature
```

Initial `failure_signature`:

```text
test_name + raw_status + normalized failure summary
```

If no detailed failure summary exists, use the normalized test function and raw result. When report schema adds error messages or stack traces, include a normalized excerpt or hash in the signature.

Decision rules:

```text
existing open issue found -> reuse and append evidence
no matching open issue    -> create new issue
closed issue found        -> do not silently reopen; create preview warning
```

## Bidirectional Traceability

TestLink execution notes must include:

```text
REDMINE-ID: #<issue id>
REDMINE-URL: <issue url>
REDMINE-REUSED: yes/no
```

Redmine issue description or comment must include:

```text
TestLink Project:
Test Plan:
Platform:
Build:
Test Case:
Test Case Name:
Automation Test Function:
Result:
Report File:
Execution URL:
Dedupe Key:
```

If a TestLink execution URL is not available through XML-RPC, record the TestLink project/plan/platform/build/testcase values and leave `Execution URL:` blank or mark it unavailable.

## Retest Flow

When an issue already exists:

```text
retest fail  -> after TestLink write succeeds, add Redmine comment with new build/result/TestLink evidence
retest pass  -> after TestLink write succeeds, add Redmine comment with pass evidence
```

The agent must not automatically:

- Close the issue
- Change issue status
- Change assignee
- Change fixed version
- Change target release

Those state transitions remain human workflow decisions in corporate Redmine/eITS.

If the TestLink write succeeds but the Redmine evidence comment fails, the operation is a partial failure. The audit log must keep the TestLink success and the Redmine comment error so retry can add the missing evidence without losing the execution record.

## Partial Failure Recovery

Every write operation must produce an audit log. Partial failure handling:

| Situation | Required behavior |
|---|---|
| TestLink write succeeds, Redmine write fails | Record TestLink success and Redmine error; retry must not duplicate TestLink work. |
| Redmine issue is created, TestLink write fails | Record Redmine issue ID; retry must reuse existing Redmine issue. |
| Both fail | Record input hash, target profile, and errors. |
| Process is interrupted | Audit log must preserve completed item-level actions when possible. |

Retries must use dedupe and audit evidence. Do not rely on human memory to prevent duplicate issues.

## Resume Flow

`upload-report` supports explicit resume with:

```text
--resume-audit <audit.json>
```

Resume is accepted only when the previous audit matches the current run:

- Operation
- Report SHA-256
- Report schema
- TestLink/Redmine profile
- TestLink target

When a previous audit item has `testlink_write: success`, the retry skips the TestLink write for that testcase. If that same item has `redmine_comment: failed`, the retry attempts only the missing Redmine evidence comment after reconstructing the linked issue from the audit record.

When a previous audit item has a Redmine issue but `testlink_write: failed`, the retry reuses the recorded Redmine issue instead of creating another one, then attempts the TestLink write again.

## Release Note Flow

Corporate release note entries must preserve the Redmine format:

```text
[Bug #<Redmine ID>] <Ticket Subject>
```

When both RM# and eITS# are present, RM#ID must appear before eITS#ID so PQA import can map the item back into TestLink.

## Test Requirements

Tests must run offline. Unit tests must mock:

- TestLink XML-RPC calls
- Redmine REST calls
- Audit log filesystem writes when practical

No test should call the corporate TestLink or corporate Redmine/eITS system.

## Secret Redaction

The agent must redact secrets before data leaves the process or is written to audit files.

Required redaction surfaces:

- MCP `tools/call` content
- JSON-RPC error responses
- CLI/API structured results
- Local audit JSON files
- Normalized exception payloads

Secret keys include:

```text
devKey
api_key
password
token
secret
TESTLINK_DEVKEY
REDMINE_API_KEY
```

Known secret values from `TESTLINK_DEVKEY` and `REDMINE_API_KEY` must also be masked when they appear inside free-form strings such as exception messages, notes, raw responses, or audit payloads.
