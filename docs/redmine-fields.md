# Redmine/eITS Field Policy

This document defines Redmine/eITS field handling for `testlink-agent` and the standalone `redmine-mcp` boundary.

Formal bugs must be created in the corporate Redmine/eITS workflow. A local Redmine, if deployed, is a sandbox only.

## Ownership Boundary

- `redmine-mcp` alone loads `REDMINE_API_KEY` and calls the Redmine REST API.
- `qa-integration-agent` sends validated issue/comment intent and traceability context, never credentials.
- `testlink-mcp` receives only the resulting Redmine ID/URL needed in execution notes.
- Formal work does not fall back to Chrome/browser control when the Redmine MCP is missing; fix or explicitly configure the MCP credential path.
- Metadata discovery and template validation are read-only. Issue, comment, and subject/description-correction writes require a matching preview digest and produce audit JSON.
- `redmine_get_issue` and `redmine_list_projects` are read-only lookups. `redmine_get_issue` returns a safe field projection (description, status, tracker, priority, project, author, assignee, category, fixed version, custom fields, journals, attachment metadata) and always excludes watchers and time-tracking fields; it never writes and is not a substitute for `redmine_search_issues` when only a summary is needed. Both issue read tools mask embedded credentials and email local parts in every returned string (see `docs/redmine-mcp.md`).

## Project-Specific Custom Fields

Custom field IDs differ per corporate project. Read them with `redmine_get_project_metadata`
(or a read-only `redmine_get_issue`) and filter by ID, not by display name. Keep the confirmed
IDs for a project in a local, git-ignored note such as `local/docs/redmine-fields-<project>.md`;
do not commit corporate project identifiers or field IDs to this public repository.

Closing released bugs is normally a manual QA action in the corporate TestLink. Agents may prepare a
read-only list of close candidates; an agent closes an issue only through `redmine_close_issue` after
the user confirmed it (see Closing An Issue), or as the stated effect of a release-note result the user
confirmed in `testlink_submit_release_note_result` (see `docs/testlink-mcp-v2.md`), and never changes any
other status.

## Required Target Configuration

Environment variables:

```text
REDMINE_URL=<corporate Redmine URL or sandbox URL>
REDMINE_API_KEY=<personal Redmine API key>
REDMINE_PROJECT_ID=<corporate project identifier>
REDMINE_TEMPLATE=<local/redmine_templates/*.json>
REDMINE_TRACKER_ID=<tracker id>
REDMINE_PRIORITY_ID=<legacy priority id; prefer template Severity mapping>
REDMINE_ENV=corp|sandbox
REDMINE_MCP_ENV_FILE=<absolute or repository-local env file path>
```

`REDMINE_ENV=corp` means formal company workflow. `REDMINE_ENV=sandbox` means development-only Redmine.

## Manager-Only Fields

These fields are restricted by default:

```text
assigned_to_id
fixed_version_id
```

Additional company-controlled fields should be added to this list when identified.

The only supported override is:

```text
REDMINE_ALLOW_MANAGER_FIELDS=true
```

This switch may only be set on a manager-owned machine or explicitly approved environment. It must not be committed to shared env files.

## Minimum Issue Payload

Created Redmine issues must include:

```text
project_id
subject
description
tracker_id
priority_id
custom_fields, when required by the corporate tracker
```

`category_id` is optional and is not verified after create. The corporate Redmine has been seen
to ignore a `category_id` sent on create (the issue was created with no category); check the
created issue and set the category manually in Redmine if it matters.

## Template Custom Field Merge

Caller `custom_fields` are overlaid on the template `custom_fields` by field ID: a caller
entry replaces the template entry with the same ID, template-only fields are kept, and new IDs
are appended. Duplicate caller IDs fail with `INVALID_ARGUMENT`.

Template values that contain `{{...}}` tokens (for example `{{header.EMS Version}}`,
`{{result.external_id}}`, `{{report_date}}`) are rendered only by the `qa-integration-agent`
Coordinator. A direct `redmine_preview_bug` / `redmine_create_bug` call must pass rendered
values for those IDs in `custom_fields`; otherwise it fails closed with `TEMPLATE_UNRESOLVED`
before dedupe and policy checks, and the error lists each unresolved field name and ID.

## Text Format Contract

Redmine stores raw issue descriptions and journal notes, then renders them with the
server-wide text formatter. The selected local template must record the formatter that
was verified for that Redmine profile:

```json
{
  "text_format": {
    "engine": "markdown",
    "validation": "strict",
    "policy_version": 1
  }
}
```

The contract applies to both issue `description` and comment `notes`. It is template-owned;
callers cannot supply a competing format argument. Corporate previews fail closed when the
contract is absent or not strict. Sandbox previews may continue with a warning when the
contract is absent.

For a Markdown profile, strict validation blocks high-confidence Textile syntax outside
fenced code, indented code, and HTML `<pre>` regions:

```text
h1. through h6. headings
|_. Textile table headers
two or more consecutive # item lines
```

A single `# text` line remains valid Markdown and produces only an ambiguity warning.
The MCP never silently converts Textile to Markdown. Preview returns `text_format` and
structured `format_validation`; both are part of `preview_digest`. A format error sets
`action: blocked` and `planned_write: false`, and the write call repeats validation before
any Redmine mutation.

## Corporate Severity And Priority Contract

The corporate Redmine UI uses two distinct fields that must never share a mapping:

- **Severity** is transported through Redmine's built-in `priority_id`.
- **Priority** is transported through custom field ID `119`.

The verified Severity mapping is:

```text
L3 -> priority_id 4
L2 -> priority_id 5
L1 -> priority_id 6
```

The project template must encode the distinction explicitly:

```json
{
  "severity": {
    "transport_field": "priority_id",
    "default": "L2",
    "values": {"L3": 4, "L2": 5, "L1": 6}
  },
  "priority": {
    "transport_field": "custom_fields",
    "custom_field_id": 119,
    "allowed_values": [],
    "default": null
  }
}
```

Callers should pass a semantic `severity` label. A legacy numeric `priority_id` is accepted
only when it agrees with the configured mapping. The custom Priority field has its own
`custom_priority` input and is never resolved through the Severity mapping. Until
`allowed_values` for field 119 are confirmed, non-blank values fail closed.

Preview must display both semantic and transport values, for example:

```text
Severity: L2 (Redmine priority_id=5)
Priority: blank (custom field ID 119)
```

The preview also returns the exact safe `issue_payload`. Both the semantic field summary
and resolved payload are covered by `preview_digest`; changing either requires a new preview.

After creating an issue, `redmine-mcp` reads it back and verifies `issue.priority.id` and
`custom_fields[id=119]` independently. Some corporate projects do not enable field 119 at all, so
the readback omits it; an absent field counts as a match only when the expected Priority is blank,
and a non-blank expectation or a different value still fails.
A mismatch is a `VERIFICATION_FAILED` partial result:
the created issue identity is retained in audit, and the issue must not be created again.

The issue description must include TestLink evidence:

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

## Attachment Policy

Bug creation and evidence comments may include optional image, video, or text evidence through
`redmine-mcp`. Attachment input is local file intent only; API credentials and Redmine upload
tokens are never MCP arguments. Details and the credential-scan rules are in
`docs/redmine-mcp.md` (Attachments on bugs and comments).

- Preview computes and displays filename, kind, detected MIME type, byte size, SHA-256, and for
  text the content-scan result.
- The exact attachment metadata and content digest are included in `preview_digest`.
- Upload occurs only with `write: true` and the matching digest; for bugs after the final dedupe check.
- Images: PNG, JPEG, GIF, WebP, BMP; at most 5, 10 MiB each (unchanged).
- Videos: WebM, MKV, MP4/M4V, MOV detected from content; at most 3, 20 MiB each; not scanned.
- Text: `.py`, `.sh`, `.json`, `.jsonl`, `.log`, `.txt`, `.csv`, `.md`; UTF-8 without NUL; at most 5,
  1 MiB each; credential-like lines (English or Chinese labels such as `密碼：`/`帳密`, unlabeled JWTs)
  are flagged in the preview by line and rule, without echoing the value, and are not blocked:
  the file is evidence for RD and is uploaded unchanged after confirmation.
- At most 10 files and 64 MiB per write. Company Redmine's own `attachment_max_size` is unknown and
  may be lower; an oversized upload fails before the issue or comment is written.
- Upload tokens are internal ephemeral values and must not be written to responses, errors, or audit JSON.
- When an open dedupe match is reused, create-bug does not upload the supplied files and reports a
  warning; attach the evidence with a comment instead.
- Comment attachments are sent as `issue.notes` plus `issue.uploads`; no other issue field changes.
- A failed upload is audited and the issue create or comment call is not made; retry requires the
  unchanged confirmed input.

## Custom Field Template

Template files live under:

```text
local/redmine_templates/
```

Example:

```text
local/redmine_templates/corp-redmine.json
local/redmine_templates/sandbox-redmine.json
```

Shared examples live in:

```text
docs/redmine-template.example.json
```

Custom fields must use Redmine field IDs, not only display names. Display names are useful for review, but IDs are required for API writes.

## Release Note Format

Formal release note entries use:

```text
[Bug #<Redmine ID>] <Ticket Subject>
```

If an item also has eITS#, the RM# must appear before eITS#:

```text
[Bug #12345] <Ticket Subject> eITS#67890
```

This ordering is required so PQA import can automatically map the RM# back to TestLink.

## Dedupe Metadata

The agent must compute a dedupe key for Fail/Error results before creating an issue.

The dedupe key must be stored or rendered in a way that supports later lookup. Initial implementation may place it in the Redmine description/comment as:

```text
Dedupe Key: <value or digest>
```

If the corporate Redmine tracker has a dedicated custom field for automation dedupe, prefer that field once the ID is confirmed.

## Reuse And Comment Rules

When an existing open issue matches the dedupe key:

- Do not create a new issue.
- Reuse the issue.
- Add build/report/TestLink evidence as a comment when supported.
- Record `REDMINE-REUSED: yes` in TestLink execution notes.

When no matching issue exists:

- Create a new issue only if Redmine creation was explicitly requested.
- Record `REDMINE-REUSED: no` in TestLink execution notes.

When a closed issue matches:

- Do not reopen it automatically.
- Produce a preview warning.
- Let the user decide whether to link existing issue, create a new issue, or ask the owner to reopen.

## Subject And Description Corrections

An agent may otherwise only create an issue (with its description) or add an evidence comment.
The only exceptions are correcting an existing issue's subject with `redmine_update_subject` or
replacing its description with `redmine_update_description`, after the user reviewed the preview
(`from` → `to`, plus the full new description and its diff) and confirmed it. Each write sends
only that one field; status, assignee, fixed version, custom fields, and every other field stay
unchanged. If the field changed after the preview, the write is rejected instead of overwriting
it. Prefer an evidence comment over a description rewrite on an issue RD is already handling.

## Closing An Issue

An agent never decides on its own to close an issue. A human may authorize it to close one with
`redmine_close_issue` after reviewing the preview: the issue, its current status, the explicit
closed status (`is_closed: true`, ID read from project metadata, never guessed), and the closing
note. The write sends only `status_id` and the note, plus the "Fix Version" custom field when the user
confirmed a `fix_version` (some projects require it to close). That field is resolved by exact name
from the issue and is not the manager-only `fixed_version_id`; no other custom field can be written
this way. Reopening, moving between closed statuses,
and any other status change remain out of scope.

## Field Discovery Checklist

Before using a new corporate tracker, confirm:

- Redmine project identifier
- Tracker ID
- Priority ID mapping
- Required custom field IDs
- Field allowed values
- Which fields are manager-only
- Whether a dedupe custom field exists
- Whether comments can be added through API
- The server-wide Redmine text formatter and strict validation policy
- Whether issue search can filter by custom field or must search open issues by text

Document the confirmed values in a local template file under `local/redmine_templates/`; do not commit company secrets or personal API keys.
