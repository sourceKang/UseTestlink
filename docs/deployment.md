# GitHub Release Deployment

## Purpose

`D:\UseTestlink` is the development checkout. Codex projects that consume the MCPs
must use a user-level isolated installation downloaded from a reviewed GitHub release
tag. They must not depend on this checkout through `cwd`, editable installation, or
source paths.

Credential files are machine-local configuration. They are never downloaded from
GitHub, committed to the repository, or embedded in a package.

## Release Preparation

1. Update `PACKAGE_VERSION` in `qa_mcp_contracts/release.py`. `pyproject.toml` reads it, and
   every MCP server reports it as its `serverInfo` version and in its startup health line.
2. Synchronize documentation and entrypoint names.
3. Run the complete offline suite:

   ```powershell
   python -m unittest discover -s tests
   ```

4. Build a wheel, install it into a clean temporary virtual environment, and verify it from
   outside the checkout (a check run inside the checkout imports the source, not the wheel):

   ```powershell
   python scripts/verify_release_wheel.py
   ```

5. The script checks that the installed distribution, loaded from the venv, exposes:

   - `testlink-mcp`
   - `redmine-mcp`
   - `qa-integration-agent-mcp`
   - legacy compatibility entrypoints only where documented

   and that every server reports `PACKAGE_VERSION`. It is offline and reads no credential file.
   `tests/test_release_docs.py` fails until the README and this file install the new tag, the
   rollback names an older one, and a `From v<version>,` upgrade note exists.

6. Confirm that `.env`, `local/`, reports, API keys, devKeys, and downloaded exports
   are not staged.
7. Merge the reviewed change, create an annotated version tag, and push the tag.

Do not publish a release tag from an unreviewed or partially merged branch.

## Install A Tagged Release

Install once per Windows user, not once per consuming project:

```powershell
pipx install "git+https://github.com/sourceKang/UseTestlink.git@v1.9.17"
```

If an editable or obsolete installation already exists, replace it explicitly:

```powershell
pipx uninstall testlink-agent
pipx install "git+https://github.com/sourceKang/UseTestlink.git@v1.9.17"
```

Run `pipx ensurepath` once if the pipx binary directory is not already on `PATH`, then
open a new terminal.

The package also ships the agent skills from `.agents/skills` (except repository-only
skills such as `retro`) and the docs they cite. Copy them into the Claude Code skills
directory with:

```powershell
testlink-agent install-skills            # add --dry-run to preview, --target to choose a directory
```

Each skill is written to `~/.claude/skills/<name>/` with a `.testlink-agent-skill` marker,
its `references/`, and the cited docs (plus the docs those cite) under `docs/`;
`docs/<name>.md` references in `SKILL.md` are rewritten to those copies. A same-named directory without the marker is skipped (exit
code 1) unless `--force` is given. Re-run the command after every upgrade.

## Codex Registration

Register only the task-scoped executable in the user-level Codex `config.toml`. Use
`docs/codex-mcp-config.example.toml` for the recommended QA-import default, or
`docs/codex-mcp-config.direct.example.toml` for one direct server. Do not register all
three by default and do not set a repository `cwd`.

Store credentials under a user-controlled location such as:

```text
C:\Users\<username>\.codex\testlink-agent\testlink_mcp.env
C:\Users\<username>\.codex\testlink-agent\redmine_mcp.env
```

The files must not be committed or included in tool arguments. Restart Codex after
changing registration.

## Claude And Diagnostics

See `claude-setup.md` for separate Claude Code/Desktop templates. Both use the same
isolated installation; never point a consuming project at the development checkout.
The `testlink-agent doctor` command (v1.8.0 and later) performs offline checks without
reading credential contents. It does not prove live connectivity or inspect client settings.

## Verify Installation Source And Entrypoints

Confirm all executables resolve outside `D:\UseTestlink`:

```powershell
Get-Command testlink-mcp, redmine-mcp, qa-integration-agent-mcp |
  Select-Object Name, Source
```

Inspect the pipx environment:

```powershell
pipx list
```

The package source must be the GitHub tag, not `file:///D:/UseTestlink`, and must not
be marked editable. Confirm that the installed metadata version matches the tag.

Use only read-only MCP health/about/discovery tools for live smoke checks. Installation
verification never authorizes a TestLink execution or Redmine write.

## Upgrade

Before upgrading to v1.9.3 or later from v1.9.2 or earlier, add
`TESTLINK_BUG_LINK_ENDPOINT=<bug-link script name>` (a bare `name.php`, from your
TestLink administrator) to the TestLink MCP env file. The endpoint name is no longer
built in, so without it `testlink_link_bug` returns `CONFIG_MISSING`; other tools are
unaffected. Do not commit the value.

From v1.9.7, previews and audits written without `artifact_dir` / `audit_dir` go to
`%LOCALAPPDATA%\testlink-agent\` (or `TESTLINK_AGENT_DATA_DIR`) instead of a relative
`local\` that failed under Claude Desktop. Explicit paths and resumes of older audits are
unchanged.

From v1.9.8, report-import execution notes carry a `Test Environment:` block (EMS, node and
card firmware from the report header), and created Redmine bugs are linked to the TestLink
testcase by default. The notes are part of the preview digest, so rebuild any preview made
by v1.9.7 or earlier before executing it.

From v1.9.9, `redmine-mcp` attachments accept videos (WebM/MKV/MP4/MOV) and UTF-8 text files
(`.py`, `.sh`, `.json`, `.jsonl`, `.log`, `.txt`, `.csv`, `.md`) besides images, on bug creation
and on `redmine_add_comment`. Credential-like lines in text files are flagged in the preview,
not blocked. Attachment metadata now includes `kind`, so rebuild any Redmine preview made by
v1.9.8 or earlier. A comment retry after a `failed` attempt first checks the issue journals and
skips the write if Redmine already has the comment.

From v1.9.10, the `issue` and `all` toolsets of `redmine-mcp` add `redmine_update_subject` and
`redmine_update_description`. Each changes only that one field of an existing issue, previews by
default, needs the confirmed `preview_digest`, refuses to overwrite a value changed after preview,
reads the issue back, and keeps the previous text in the audit. The default `discovery` and the
`integration` toolsets do not expose them.

From v1.9.11, `redmine_search_issues` checks every returned subject against `subject_contains`
(case-insensitive) and fails with `FILTER_NOT_APPLIED` when Redmine ignored the filter, instead of
returning unfiltered issues. Bug-create readback accepts a project without custom field 119
(Priority) when the expected Priority was blank, so it no longer reports a false
`VERIFICATION_FAILED`; a non-blank expected Priority must still match.

From v1.9.12, `redmine-mcp` adds `redmine_close_issue` in a new `close` toolset (also in `all`; no
preset includes it, so enable it with for example `REDMINE_MCP_TOOLSET=manual-qa,close`). It closes
one issue only after the user confirmed the preview: `status_id` is an explicit closed status ID or
exact name, and the current status must be in `allowed_from` (default Resolved, Released).
`redmine_get_issue` leaves out empty values: empty custom fields are listed only by ID in
`empty_custom_field_ids`, and a missing key means null; every journal is still returned.
`list_test_cases` now defaults to `details: "simple"`, returns compact rows without the raw
TestLink record, and pages with `limit` (default 200) and `offset`; follow `next_offset` to read a
whole suite. Pass `details: "full"` for the previous raw rows.

From v1.9.13, no tool changes. The installed `testlink-execution` skill forbids any HTTP request
(HEAD included) to the submit endpoints of custom TestLink pages that have no API; run
`testlink-agent install-skills` to get it. Releases are verified with
`scripts/verify_release_wheel.py`.

From v1.9.14, no tool or schema changes. `testlink-mcp`, `redmine-mcp`, and `qa-integration-agent`
return a short `instructions` text from `initialize` that names the skill to load before the first
preview or write; it is guidance only and server checks are unchanged. The installed skills change:
the `redmine-issue` and `testlink-execution` descriptions name every write action, bug linking moved
to `testlink-execution/references/link-bug.md`, and docs cited by other installed docs are now copied
too. Run `testlink-agent install-skills` to get them.

From v1.9.15, `redmine_close_issue` accepts an optional `fix_version`: the value the user confirmed
for the issue's "Fix Version" custom field, sent in the same update as the closed status, for projects
where Redmine refuses to close while that field is blank. The field is found on the issue by exact
name, and the current and new value are part of the preview and its digest. It is not the
manager-only `fixed_version_id`. Without `fix_version` nothing changes. Run
`testlink-agent install-skills` to get the updated `redmine-issue` skill.

From v1.9.16, `testlink-mcp` adds two opt-in toolsets, in no preset and not in `discovery`: `worktime`
(list, record or correct your own working hours) and `release-verify` (list release notes assigned to
you and submit one verify result). To enable them, add `TESTLINK_OTHER_TASKS_ENDPOINT` or
`TESTLINK_RELEASE_NOTE_ENDPOINT` to the TestLink MCP env file (a bare `name.php` from your TestLink
administrator) and append the names, for example `TESTLINK_MCP_TOOLSET=manual-qa,worktime,release-verify`.
They use the existing devKey; do not generate a new one, because that disables the current key for every
tool. A submitted verify result also closes, returns, or sets Pending the linked issue, so review each
preview together with the current issue status. TestLink may send the same notification e-mails as its
web page. The first real release-note result has not been exercised
against a live server: check that entry on the TestLink page. Other toolsets and presets are unchanged.
Run `testlink-agent install-skills` to get the new `testlink-worktime` and `testlink-release-verify`
skills.

From v1.9.17, `testlink_submit_other_task` can also correct the date, type and test plan of an entry, and
the three MCP servers answer with compact JSON (same content, no indentation). Worktime previews and write
results leave out repeated or empty fields; `day_total_hours` is now keyed by date.
The first correction of a date, type or test plan has not been exercised against a live server either.

After a newer reviewed tag is published:

```powershell
pipx install --force "git+https://github.com/sourceKang/UseTestlink.git@v1.9.17"
```

Run `testlink-agent install-skills` to refresh the installed skills. Change any toolset setting
(for example adding `close`) before restarting, then restart Codex and Claude Code, and repeat
source, entrypoint, and read-only smoke verification. A running server keeps the old code and
settings: its process must have started after both the upgrade and the last config change. Avoid
installing directly from a moving `main` branch for formal use because it is not a
reproducible release identity.

## Rollback

Reinstall the previously approved tag:

```powershell
pipx install --force "git+https://github.com/sourceKang/UseTestlink.git@v1.9.16"
```

Restart Codex and verify the installed version. Rollback changes only the local MCP
package. It does not delete or overwrite TestLink executions, Redmine issues, or audit
records.
