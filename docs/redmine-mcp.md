# Redmine MCP

`redmine-mcp` is the Redmine/eITS-only adapter used by the multi-agent QA integration architecture. It has no TestLink devKey and does not make TestLink XML-RPC calls.

## Configuration

Required environment values:

```text
REDMINE_MCP_ENV_FILE=<absolute env file path>
REDMINE_ENV=corp|sandbox
REDMINE_URL=<Redmine base URL>
REDMINE_API_KEY=<personal API key>
REDMINE_PROJECT_ID=<default project identifier>
REDMINE_TEMPLATE=<absolute validated project template path>
```

`REDMINE_ENV` is mandatory and fails closed when omitted. During migration, `TESTLINK_AGENT_ENV_FILE` remains a compatibility fallback, but new installations should use a separate `REDMINE_MCP_ENV_FILE` and keep TestLink credentials out of that file.

Do not place `REDMINE_ALLOW_MANAGER_FIELDS=true` in a shared env file. Manager-only fields remain blocked unless the MCP is running on an explicitly approved manager-owned machine.

## Tools

- `redmine_health`
- `redmine_search_issues`
- `redmine_get_issue`
- `redmine_list_projects`
- `redmine_get_project_metadata`
- `redmine_validate_template`
- `redmine_preview_bug`
- `redmine_create_bug`
- `redmine_preview_comment`
- `redmine_add_comment`
- `redmine_update_subject`
- `redmine_update_description`
- `redmine_close_issue`

Bug creation, comments, subject/description edits, and issue closes default to preview. A write call must include `write: true` and the exact `preview_digest` returned for the unchanged planned payload. The server recomputes dedupe state immediately before creation; if another actor created a matching issue after preview, the old digest is rejected and a new preview is required.

### Reading existing issues and resolving projects

`redmine_get_issue` returns full issue content for one `issue_id`: description, status, tracker,
priority, project, author, assignee, category, fixed version, custom fields, and the journal
(comment/change) history with attachments metadata. It never returns watchers, spent/estimated
hours, or any other field beyond this safe projection, and it never writes. Journal details carry
`field_name` for custom-field changes and `old_label`/`new_label` for status changes. Custom field
names are whitespace-trimmed.

To keep the response small, empty values are left out and nothing else: custom fields whose value
is empty (`""`, `[]`, null) are listed only by ID in `empty_custom_field_ids`; a key missing from
the issue, a journal, or a journal detail means null (for example no `field_name` for a field hidden
from the current tracker, no `old_value` for a field that was unset); a journal has `notes` only when
it has text, `private: true` only for private notes, and `details` only when there are changes.
Every journal and attachment is returned; there is no journal limit.

`redmine_list_projects` pages through every project server-side and returns
`id`/`identifier`/`name`/`status`, plus `total_count`, `fetched_count`, and `truncated` (true only
if the 20-page safety cap was reached). An optional `query` narrows the result by name or
identifier substring, so a caller resolves the correct `project_id` instead of guessing a slug.

`redmine_search_issues` returns safe summaries (`id`/`subject`/`status`/`updated_on`/`url`) with
`total_count` and `offset` for paging. Optional filters: `subject_contains`, `custom_field_filters`
(`[{id, value, match: exact|contains}]`, sent as Redmine `cf_<id>`), `author_id`,
`assigned_to_id`, `category_id`, and inclusive `updated_from`/`updated_to`/`closed_from`/`closed_to`
dates (`YYYY-MM-DD`). `include_custom_fields` returns the listed custom field values per issue.
Redmine silently ignores a filter on a custom field that is not filterable or not visible, so every
returned issue is checked against each custom field filter; any mismatch fails the whole call with
`FILTER_NOT_APPLIED` rather than returning unfiltered results. `subject_contains` is sent as the
Redmine short filter `subject=~<keyword>`, which some corporate Redmine instances silently ignore;
every returned subject is therefore checked case-insensitively and any subject without the keyword
also fails the call with `FILTER_NOT_APPLIED`. Narrow with other filters and read subjects instead.
`status_id` is passed to Redmine unchanged: `open` and `closed` follow each status's server-side
`is_closed` flag, not its name. On the corporate Redmine, `Resolved` is not closed, so `open`
returns New and Resolved issues alike; pass a specific status ID to narrow the result.

### Content redaction on read

Issue text is authored by people and can contain device or service credentials. Before any read
result leaves the server, every string in `redmine_get_issue` and `redmine_search_issues` output
is masked for: `password=`/`passwd=`/`pwd=`/`secret=`/`token=`/`api_key=` assignments,
`--password`/`--passwd`/`--pass` flags, `sshpass -p`, a `-p` value on a line that also has
`-u`/`--user`/`--username` (so `ssh -p 22` stays readable), URL `user:password@` userinfo, and the
local part of email addresses (`*****@example.com`). Results include `redactions` with
`credentials` and `emails` counts so callers know content was masked. Redmine's own stored text is
never modified; HTML entities such as `&lt;` in descriptions are returned as stored.

### Description and comment format validation

The selected `REDMINE_TEMPLATE` declares a `text_format` contract. Corporate writes require
`validation: strict`. Bug descriptions and evidence comments are checked before preview;
high-confidence Textile syntax in a Markdown profile blocks the write, while code fences,
indented code, and `<pre>` regions are ignored. The MCP reports structured line findings,
binds the contract and findings into `preview_digest`, and never performs silent conversion.

Comments use the same default template resolved from `REDMINE_TEMPLATE`; callers may select
an explicit validated `template_file`, but cannot override the formatter directly.

### Attachments on bugs and comments

`redmine_preview_bug`, `redmine_create_bug`, `redmine_preview_comment`, and
`redmine_add_comment` accept the same optional `attachments` array:

```json
{
  "attachments": [
    {
      "file": "D:\\evidence\\trigger.webm",
      "filename": "trigger.webm",
      "description": "31-second recording of the trigger"
    },
    {"file": "D:\\evidence\\repro.py"}
  ]
}
```

| Kind | Formats | Count | Per file |
|------|---------|-------|----------|
| Image | PNG, JPEG, GIF, WebP, BMP | 5 | 10 MiB |
| Video | WebM, MKV, MP4/M4V, MOV | 3 | 20 MiB |
| Text | `.py`, `.sh`, `.json`, `.jsonl`, `.log`, `.txt`, `.csv`, `.md` | 5 | 1 MiB |

At most 10 files and 64 MiB in total per write. Limits are rejections, never truncation.
The company Redmine `attachment_max_size` is not readable through the REST API, so these
limits are local constants (`redmine_mcp/attachments.py`). If Redmine's own limit is lower,
`/uploads.json` fails with HTTP 422 before the issue or comment is written, and the failure
is audited.

Type detection:

- Images and videos are detected from file content (magic bytes: WebM/Matroska EBML
  header `1A 45 DF A3` with DocType `webm` or `matroska`; MP4/MOV `ftyp` box). The filename
  extension must match the detected type, so a binary cannot be renamed into another kind.
- Any other file is text only if its extension is on the list above. Text must be UTF-8
  (a BOM is allowed) and must not contain NUL bytes.
- Text files are scanned for credential-like lines, but a hit does **not** block the upload:
  attachments are evidence for RD, who may need the test accounts in a repro script or log to
  reproduce the problem. The file's `content_scan` becomes `flagged` with `finding_count` and up
  to 20 `{line, rule}` findings, and the preview adds a warning naming the file, line numbers and
  rules; the matched value is never returned, logged or audited. The file is uploaded unchanged
  once the user confirms the preview; to keep a value out of Redmine, mask the file and preview
  again. Rules cover
  `key=value`, `key: value`, JSON fields, and headers for password, passphrase, secret,
  API key, devKey, token (including `csrftoken`, `access_token`), session ID, registration
  ID, and private key; `Bearer`/`Basic`/`Digest` credentials; `--password`, `sshpass -p`, and
  `-p` beside a user flag; URL user info; private-key blocks; JWTs without any label
  (`eyJ….eyJ….…`); and the configured `REDMINE_API_KEY`/`TESTLINK_DEVKEY` values.
  Chinese labels (密碼、密码、帳密、帳號密碼、口令、金鑰、密鑰、權杖、令牌) count when followed
  by `：`, `:`, `=`, `為` or `是` and an ASCII value (`密碼：abc123`), and `帳密 admin/abc123`
  counts without a separator; prose such as `密碼：見附件` or `密碼是否正確` does not.
  Placeholders such as `*****`, `<password>`, `$EMS_PASS`, `${X}`, `{token}`,
  `os.environ[...]`, `null`, `N/A`, and empty values are not hits.
  In `.py` files only string literals count for English keys, so `password=args.password` is
  not a hit; Chinese labels count everywhere, including comments.
  The scan only points at likely lines; it is not a guarantee, so still review the attachments.
- Videos and images are not scanned.

Preview performs no upload. It returns each file's `filename`, `description`, `kind`,
detected `content_type`, `size`, `sha256`, and for text a `content_scan` summary; these values
are part of `preview_digest`, so changing a file after preview invalidates the digest.

On a confirmed write, `redmine-mcp` uploads each file to Redmine's `/uploads.json` endpoint
and passes the returned upload references in the same request: `issue.uploads` on creation,
`issue.notes` plus `issue.uploads` on a comment. Upload tokens never appear in MCP results,
errors, or audit JSON. If the bug dedupe check finds an existing open issue, it is reused and
the supplied files are deliberately not uploaded (`not-uploaded-reused` with a warning); add
evidence to that issue with `redmine_add_comment` and `attachments` instead.

### Correcting an issue subject or description

`redmine_update_subject` changes only the `subject` of an existing issue, and
`redmine_update_description` replaces only its `description`. They are the only exceptions to
"create a bug or add an evidence comment"; no other field of an existing issue can be changed
through this server. Both share one code path; the client accepts only `subject` or `description`
and sends exactly one of them per PUT.

- Preview (default): reads the issue and returns `<field>_change` (`from` → `to`; for the
  description also a unified `diff`), `write_fields: ["<field>"]`, and `preview_digest`. The digest
  binds the operation, environment, issue ID, the value read at preview time, and the new value.
  Review the complete new description, not only the diff.
- Subject only: optional `expected_current_subject` fails with `SUBJECT_CHANGED` when the current
  subject differs, in preview and in write.
- Write (`write: true` + `preview_digest`): re-reads the issue first. If the field changed after
  preview, the digest no longer matches and the write fails with `PREVIEW_DIGEST_MISMATCH`; it
  never overwrites someone else's edit. The PUT body is `{"issue": {"subject": ...}}` or
  `{"issue": {"description": ...}}` only.
- After the PUT it reads the issue back: a value mismatch fails with `VERIFICATION_FAILED`
  (with `partial_result`). Descriptions are compared with line endings normalized, because
  Redmine stores CRLF. A difference in project, tracker, status, priority, assignee, fixed
  version, category, or the other text field between the pre-write read and the readback is
  reported in `verification.changed_fields` with a warning.
- New subject: non-blank, at most 255 characters, single line (line breaks and other control
  characters are rejected).
- New description: non-blank, no control characters other than tab and line breaks, and checked
  with the same template text-format validation as bug creation (`template_file` or
  `REDMINE_TEMPLATE`); a failed check previews as `blocked` and its write is `WRITE_BLOCKED`.
- A new value equal to the current one (descriptions ignoring line endings) previews as
  `no-change`; its write is `WRITE_BLOCKED`.
- Audit actions `update-subject` / `update-description` record the previous and new value and
  their SHA-256, so a wrong edit can be restored by hand from the audit. A retry with the same
  `operation_id` and `preview_digest` whose issue already shows the new value returns
  `skipped-resume` (a `started`/`failed` audit is marked `updated`, `recovered`).

A narrow race remains between the write-time read and the PUT, because the Redmine REST API offers
no conditional update; the readback reports the result. Redmine records each edit in the issue
journal, but an assignee may not notice a changed description: for an issue RD is already working
on, an evidence comment is usually the better choice.

### Closing an issue after human confirmation

`redmine_close_issue` closes one existing issue, and only after a human reviewed the preview and
confirmed it. It is in its own `close` toolset (also in `all`), which no usage preset includes.

- `status_id` is required: a status ID or exact status name (case-insensitive, for example
  `Closed`), resolved through `/issue_statuses.json`. It must be a status whose `is_closed` is
  true; it is never guessed. Status IDs differ per Redmine
  instance; read them from `redmine_get_project_metadata` `statuses`. A status that is not closed
  fails with `STATUS_NOT_CLOSED`, an unknown one with `INVALID_ARGUMENT`; both list the closed
  statuses.
- `notes` (optional) is the closing comment, checked with the template text-format validation.
- `fix_version` (optional string) sets the issue's "Fix Version" custom field in the same update,
  for projects where Redmine refuses to close without it (HTTP 422 "Fix Version cannot be blank").
  - It is the only custom field this tool can write. The ID differs per project, so it is resolved
    from the issue's own custom fields by the exact name `Fix Version`; none fails with
    `FIX_VERSION_FIELD_MISSING`, several with `FIX_VERSION_FIELD_AMBIGUOUS`. The built-in,
    manager-only `fixed_version_id` is a different field and stays blocked.
  - The value must come from the user, never guessed. A blank value is `INVALID_ARGUMENT`; omit the
    input to leave the field alone.
  - A different existing value is replaced, with a warning in the preview; on a multi-value field
    the new value replaces every existing one.
  - If Redmine rejects the value, the write fails with `HTTP_422` and Redmine's own reason. Neither
    status nor Fix Version changes, and no other value is tried.
- Preview (default): returns the issue subject, `status_change` (`from` → `to`), the note,
  `write_fields` (`status_id`, plus `notes` when given), and `preview_digest`. The digest binds the
  issue ID, the status read at preview time, the target status, and the note. With `fix_version` it
  also returns `fix_version_change` (`from` → `to`), lists the field in `write_fields`, and binds
  the field ID, current value, and new value into the digest.
- `allowed_from` (optional list of status IDs or names, default `Resolved`, `Released`; default
  names this Redmine lacks are skipped) lists the statuses the issue may be in now; any other
  open status fails with `STATUS_NOT_ALLOWED`, in preview and again at write time. The resolved
  IDs are part of the digest and appear in the preview and audit. A typical flow is
  New -> Resolved -> Released -> Closed; status IDs differ per Redmine, so read them from metadata.
- Optional `expected_current_status_id` fails with `STATUS_CHANGED` when the status differs.
- Write (`write: true` + `preview_digest`): re-reads the issue; if its status left `allowed_from`
  the write fails with `STATUS_NOT_ALLOWED`, otherwise a status (or, with `fix_version`, a Fix
  Version) that moved after preview fails with `PREVIEW_DIGEST_MISMATCH`. The PUT body is
  `{"issue": {"status_id": <id>, "notes": "..."}}` only, plus
  `"custom_fields": [{"id": <id>, "value": "..."}]` for a confirmed `fix_version`.
- After the PUT it reads the issue back. A status that did not change (for example the Redmine
  workflow does not allow this transition for your role), or a Fix Version that was not stored
  (reported in `verification.fix_version`), fails with `VERIFICATION_FAILED`; a
  difference in other fields is reported in `verification.changed_fields`.
- An issue already in the target status previews as `no-change`; an issue already closed in another
  closed status previews as `blocked`. Both writes are `WRITE_BLOCKED`.
- Audit action `close-issue` records the previous and target status (and Fix Version), so a wrong close can be
  reopened by hand. A retry with the same `operation_id` and `preview_digest` whose issue is already
  in the target status returns `skipped-resume`.

## Write Policy

- Open dedupe match: reuse the issue; never create a duplicate.
- Attachments are uploaded only after digest confirmation: on bug creation only for a newly created issue, on comments together with the notes.
- A changed file, filename, description, size, or detected MIME type invalidates the preview digest.
- Disabling dedupe is not supported by `redmine-mcp`.
- Closed dedupe match: block and require a human decision; never reopen automatically.
- No match: preview issue creation.
- Comments use an `issue.notes` payload, plus `issue.uploads` only when attachments were confirmed.
- Status, assignee, and fixed version are not modified automatically. An issue is closed only through `redmine_close_issue`, after the user confirmed the issue, the closed status, the note, and any Fix Version in the preview; never on the agent's own judgment.
- An existing issue's subject or description changes only through `redmine_update_subject` / `redmine_update_description`, which send that one field alone.
- Every attempted write first creates a redacted `started` audit and updates the same record with success or failure under `<data dir>/redmine_audit/` by default (`%LOCALAPPDATA%\testlink-agent` or `TESTLINK_AGENT_DATA_DIR`; see `docs/workflow.md` Audit Locations).
- Comment retry with the same `operation_id` and `preview_digest`: an `added` audit is skipped; a `started` or `failed` audit is first checked against the issue journals by notes digest. A matching journal marks the audit `added` (`recovered`) and skips the write, so a timeout after Redmine applied the comment does not post it twice. With no match, `started` fails closed (`INDETERMINATE_OPERATION`) and `failed` retries the write.

## Local Registration

Direct Redmine registration is intended only for an explicit Redmine-only task profile;
the normal integrated profile registers `qa-integration-agent` alone.

```toml
[mcp_servers.redmine-mcp]
command = "redmine-mcp"

[mcp_servers.redmine-mcp.env]
REDMINE_MCP_TOOLSET = "issue" # discovery, issue, close, metadata, integration, all, or a preset
REDMINE_MCP_ENV_FILE = "C:\\Users\\<username>\\.codex\\testlink-agent\\redmine_mcp.env"
```

Restart the Codex task after changing MCP registration so the `tools/list` snapshot is refreshed.

## Toolsets

`REDMINE_MCP_TOOLSET` takes one name or a comma-separated list; the server exposes the union and
fails closed on unknown or empty names.

- `discovery`: read-only — `redmine_search_issues`, `redmine_get_issue`, `redmine_list_projects`,
  `redmine_health`, `redmine_get_project_metadata`, `redmine_validate_template`.
- `issue`: lookups plus bug/comment preview and write, `redmine_update_subject`, and
  `redmine_update_description`.
- `close`: `redmine_close_issue` with `redmine_get_issue` and `redmine_get_project_metadata`; a
  separate opt-in, for example `REDMINE_MCP_TOOLSET=manual-qa,close`.
- `metadata`: project metadata and template validation.
- `integration`: reserved for the qa-integration-agent child process.
- `all`: every tool.

Presets shared with testlink-mcp: `batch-import` → `discovery` (bugs are filed through
qa-integration-agent), `manual-qa` → `issue`, `bug-tracking` → `discovery`.

When the variable is unset the server exposes only `discovery`. Releases up to v1.9.0 defaulted
to `all`, so a registration without the variable could create bugs and comments.

## Validation

All automated tests must use fake clients or local mock HTTP endpoints. CI must never call the corporate Redmine/eITS service.
