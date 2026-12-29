# Redmine Quick Reference

Task-time summary of `docs/redmine-fields.md` for `redmine-mcp` work. Read the full document
only for the cases listed at the end.

## Boundary

- Only `redmine-mcp` holds `REDMINE_API_KEY`. Never pass credentials as arguments, and never fall
  back to a browser for the corporate Redmine; report the missing server or credential path.
- `corp` is the formal workflow; `sandbox` is development only.

## Fields

- Custom field IDs differ per project: read them with `redmine_get_project_metadata` or
  `redmine_get_issue`, filter by ID, and keep confirmed IDs only in git-ignored
  `local/docs/redmine-fields-<project>.md`.
- Severity uses the built-in `priority_id`: L3 -> 4, L2 -> 5, L1 -> 6. Pass the `severity` label.
- Priority is a separate custom field (119) with its own `custom_priority` input; never resolve
  it through the Severity mapping. Non-blank values fail closed until allowed values are set.
  Preview shows both, e.g. `Severity: L2 (priority_id=5)`, `Priority: blank (custom field 119)`.
- `assigned_to_id` and `fixed_version_id` are manager-only; blocked unless
  `REDMINE_ALLOW_MANAGER_FIELDS=true` on an approved environment.
- Template values with `{{...}}` tokens are rendered only by `qa-integration-agent`; a direct
  `redmine_preview_bug` must pass rendered values or fails with `TEMPLATE_UNRESOLVED`.
- Descriptions and notes follow the template `text_format` (strict Markdown): Textile headings,
  Textile tables, or `#` lists are blocked.

## Writes

- Dedupe before creating: open match -> reuse and comment; closed match -> warning, never reopen.
- Attachments (bug or comment): images 5 x 10 MiB, videos 3 x 20 MiB, text 5 x 1 MiB, at most 10
  files / 64 MiB. Flagged text lines are listed by line and rule, without values; the user decides.
- An existing issue changes only through `redmine_update_subject`, `redmine_update_description`
  (one field per write), or `redmine_close_issue`.
- Close only when the user authorizes it: closed status ID or name (`is_closed: true`) read from
  metadata, current status in `allowed_from` (default Resolved, Released), preview of issue,
  current -> target status and note, then the confirmed digest. Pass user-given
  `fix_version` if required. Never reopen or change other status, assignee, or fixed version.
- Every write: preview, explicit confirmation, unchanged digest, readback, audit ID.

## Read docs/redmine-fields.md When

- Setting up a new tracker or project (Field Discovery Checklist, Required Target Configuration).
- Writing or changing a template (custom field merge, text format, Severity / Priority blocks).
- Release-note format, dedupe metadata storage, or attachment edge cases (`docs/redmine-mcp.md`).
