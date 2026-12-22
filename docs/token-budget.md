# Agent Token Budget

`scripts/token_budget_report.py` provides a deterministic regression estimate. It serializes
the advertised MCP tool schemas compactly and divides text characters by four. This is not
a tokenizer bill; it is a stable comparison metric for this repository.

Run:

```powershell
python scripts/token_budget_report.py
```

## 1.6.0 Baseline And Result

| Surface | Before | After | Reduction |
|---|---:|---:|---:|
| Persistent MCP schema for integrated report work | ~9,921 tokens (all three servers) | ~1,116 tokens (`qa-integration-agent`, `import`) | 88.8% |
| `AGENTS.md` | ~1,207 tokens | ~336 tokens | 72.2% |
| Router `testlink-agent/SKILL.md` | ~1,371 tokens | ~166 tokens | 87.9% |

Direct task profiles were below 2,200 estimated schema tokens at 1.6.0: TestLink execution ~1,739,
testcase maintenance ~2,174, and Redmine issue work ~2,128. Measured 2026-10-16 after shortening
repeated parameter descriptions (no parameter or validation changes) and adding
`testlink_get_latest_results`, and again on 2026-12-22 (current):

| Profile | Before | 2026-10-16 | 2026-12-22 |
|---|---:|---:|---:|
| QA `import` | ~1,116 | — | ~1,541 |
| TestLink `execution` / `manual-qa` | ~2,623 | ~2,555 | ~2,615 |
| TestLink `batch-import` | ~4,091 | ~3,937 | ~4,203 |
| TestLink `bug-tracking` (now `lookup`) | ~2,809 | ~1,459 | ~1,516 |
| TestLink `maintenance` | ~2,174 | ~2,008 | ~2,271 |
| Redmine `issue` / `manual-qa` | ~2,950 | ~2,477 | ~3,305 |
| Redmine `discovery` | — | ~1,217 | ~1,217 |

Adding `testlink_mark_automated` on 2026-10-28 raised TestLink `maintenance` to ~2,214 and
`batch-import` to ~4,146 tokens (its schema has a one-line description and omits `env_file`,
`timeout` and list bounds, which the server enforces); their ceilings moved to 2,280 and 4,250.

`tests/test_token_budget.py` keeps a regression ceiling a few percent above each value. The budget
test requires the four task profiles (QA import, TestLink execution, TestLink maintenance, Redmine
issue) to stay at least 70% smaller than the all-server surface.

## Task Instruction Reads

Besides tool schemas, each task skill makes the agent read instruction text before it starts: the
skill plus the documents it names first. The report lists this as `task_instruction_reads`
(`TASK_READS` in `testlink_agent_core/token_budget.py`). On 2026-12-18 the skills switched from the
full `docs/workflow.md` / `docs/redmine-fields.md` to `docs/quickref-workflow.md` /
`docs/quickref-redmine.md`; each quickref ends with the cases that still need the full document.

On 2026-12-22 the bug-link steps moved to `testlink-execution/references/link-bug.md`, read only
before calling `testlink_link_bug`; the rules that must never be missed stay in the main skill.
Longer `redmine-issue` and `testlink-execution` descriptions, naming every write action, are included.

| Task | Before | 2026-12-18 | 2026-12-22 |
|---|---:|---:|---:|
| `qa-report-import` | ~6,567 | ~1,321 | ~1,274 |
| `testlink-execution` | ~6,544 | ~1,308 | ~1,195 |
| `testlink-execution` with bug linking | ~6,544 | ~1,308 | ~1,449 |
| `redmine-issue` | ~3,632 | ~1,052 | ~1,124 |

`tests/test_token_budget.py` keeps ceilings for these as well. A safety rule added to a full
document that applies to every task must also go into its quickref.

## Read-Tool Response Samples

`response_samples` in the report sizes representative read responses offline, from synthetic
records shaped like measured TestLink and Redmine responses (no network access):

| Response | Before | After |
|---|---:|---:|
| `list_test_cases`, 285-case suite | ~28,300 (one response, 397 chars/case) | ~6,560 per 200-case page (130 chars/case) |
| `redmine_get_issue`, 49 custom fields, 7 journals | ~1,206 | ~838 |

`tests/test_token_budget.py` keeps ceilings for both, so a change that grows a read response fails
the budget test.

## Runtime Controls

- Default Codex registration exposes only QA import tools.
- Direct work enables one of `TESTLINK_MCP_TOOLSET`, `REDMINE_MCP_TOOLSET`, or
  `QA_INTEGRATION_TOOLSET`; disabled tools are absent from `tools/list` and rejected if called.
- `testlink_resolve_execution_target` resolves the exact execution target in one MCP call.
- `qa_preview_report_artifact` persists the complete redacted plan/review artifact and returns a bounded
  summary. `qa_execute_preview_artifact` / `qa_resume_preview_artifact` send artifact
  reference plus digest instead of the full plan; v1 preview/execute/resume tools remain in `legacy`/`all` only.
- Each formal server returns a short `instructions` text from `initialize` (about 85 to 110 tokens each; ceiling 150)
  that names the skill to load before the first preview or write. It is guidance only; the server
  still enforces preview, digest, and environment checks.
- Operation lookup is compact by default; full audit details require explicit opt-in.

## Safety Budget

Token reduction must not remove preview-first behavior, exact target validation, digest
binding, Redmine dedupe/reuse, report hash validation, write confirmation, audit/resume,
readback verification, secret redaction, or offline tests. These are correctness contracts,
not optional prompt text.

## Preview Reader

The digest-verified `qa_read_preview_artifact` tool adds paginated access to exact
plan items, warnings, and ignored entries. The QA import surface (2026-12-22) is about
1,541 estimated tokens (6,162 characters), 88.9% below the all-server surface. Pagination
limits row counts, not individual payload length; callers can use limit 1 for large entries. No payload is silently truncated.
