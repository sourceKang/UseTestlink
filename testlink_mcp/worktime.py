"""Protected write of the key owner's working hours (TestLink Other Tasks).

One call previews, records or corrects one entry. The endpoint can also update a linked Redmine
issue (rm_linked) and record Off for another user (user_id); neither is offered here, and an
entry that is already linked is refused because TestLink would sync Redmine again.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable

from qa_mcp_contracts import CONTRACT_SCHEMA_VERSION, assert_safe_contract, payload_digest, validate_preview_digest
from testlink_agent_core.errors import TestLinkError

from .config import DEFAULT_AUDIT_DIR, write_client
from .site_write import (
    MAIL_EFFECT,
    finished_operation,
    invalid,
    plain_text,
    post_once,
    same_text,
    validate_operation_id,
)
from .work_api import (
    OTHER_TASKS_ENDPOINT_ENV,
    TASK_TYPES,
    Endpoint,
    date_argument,
    get_rows,
    integer_argument,
    open_endpoint,
    row_hours,
)


ACTION = "submit-other-task"
OFF = 2
CASE_TITLE_TYPES = {3, 4}
MAX_DAY_HOURS = 24
MAX_TITLE_LENGTH = 255
_CASE_TITLE_RE = re.compile(r"[A-Za-z0-9_]+-\d+(\s*,\s*[A-Za-z0-9_]+-\d+)*")
IDENTITY_FIELDS = ("task_type", "testplan_id", "title")
SUMMARY_FIELDS = ("id", *IDENTITY_FIELDS, "working_time")
CODE_PREFIX = "OTHER_TASK"


def _title(value: Any, task_type: int) -> str:
    title = plain_text(value, "title")
    if not title or len(title) > MAX_TITLE_LENGTH or "\n" in title:
        raise invalid(f"title must be one line of 1-{MAX_TITLE_LENGTH} characters.")
    if task_type in CASE_TITLE_TYPES and not _CASE_TITLE_RE.fullmatch(title):
        raise invalid(f"For {TASK_TYPES[task_type]}, title must be testcase IDs such as PRJ-123, PRJ-124.")
    return title


def _working_time(value: Any) -> int | float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 < value <= MAX_DAY_HOURS
        or round(value, 2) != value
    ):
        raise invalid("working_time must be hours above 0 and at most 24, with at most two decimals.")
    return int(value) if value == int(value) else value


def _task_type(value: Any) -> int:
    if isinstance(value, bool) or value not in TASK_TYPES:
        raise invalid("task_type must be 1 Task, 2 Off, 3 Auto Scripting or 4 TC create/modify.")
    return int(value)


def _fields(values: dict[str, Any], task_type: int) -> dict[str, Any]:
    """Validate the editable fields that were given."""
    fields: dict[str, Any] = {}
    if values["working_time"] is not None:
        fields["working_time"] = _working_time(values["working_time"])
    if values["title"] is not None:
        if task_type == OFF:
            raise invalid("Off entries take no title; use details.")
        fields["title"] = _title(values["title"], task_type)
    if values["details"] is not None:
        fields["details"] = plain_text(values["details"], "details")
    if values["rm_id"] is not None:
        fields["rm_id"] = integer_argument(values["rm_id"], "rm_id", minimum=1)
    return fields


def _same(field: str, stored: Any, expected: Any) -> bool:
    if field == "working_time":
        try:
            return abs(float(stored) - float(expected)) < 0.005
        except (TypeError, ValueError):
            return False
    return same_text(stored, expected)


def _matches(row: dict[str, Any], expected: dict[str, Any]) -> bool:
    return all(_same(field, row.get(field), value) for field, value in expected.items())


def _exact_plan(client: Any, project: Any, plan: Any) -> dict[str, dict[str, str]]:
    def one(label: str, name: Any, rows: list[dict[str, Any]]) -> dict[str, str]:
        wanted = str(name or "").strip().casefold()
        found = [row for row in rows if wanted and str(row.get("name") or "").strip().casefold() == wanted]
        if len(found) != 1:
            raise invalid(f"Expected exactly one {label} named {name!r}; found {len(found)}.")
        return {"id": str(found[0]["id"]), "name": str(found[0]["name"])}

    project_row = one("project", project, client.get_projects())
    return {"project": project_row, "plan": one("plan", plan, client.get_project_test_plans(project_row["id"]))}


def _new_entry(endpoint: Endpoint, day: str, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    task_type = _task_type(values["task_type"])
    if values["working_time"] is None:
        raise invalid("working_time is required for a new entry.")
    fields = _fields(values, task_type)
    request: dict[str, Any] = {"task_type": task_type, "submit_date": day, **fields}
    if task_type == OFF:
        if values["project"] is not None or values["plan"] is not None:
            raise invalid("Off entries take no project or plan.")
        return {}, request
    if "title" not in fields:
        raise invalid("title is required for this task_type.")
    if not values["project"] or not values["plan"]:
        raise invalid("project and plan are required for this task_type.")
    target = _exact_plan(write_client(endpoint.runtime), values["project"], values["plan"])
    return target, {**request, "testplan_id": int(target["plan"]["id"])}


def _correction(
    endpoint: Endpoint, task_id: int, new_day: str | None, values: dict[str, Any], rows: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Return the stored entry, the plan it moves to (if any) and the request with only the changes."""
    found = [row for row in rows if str(row.get("id")) == str(task_id)]
    if len(found) != 1:
        raise TestLinkError(f"You have no entry {task_id} on that submit_date.", code="TASK_NOT_FOUND")
    current = found[0]
    if str(current.get("rm_linked") or "0") != "0":
        raise TestLinkError(
            "This entry is linked to a Redmine issue and changing it would update that issue; use the TestLink page.",
            code="LINKED_TASK_UNSUPPORTED",
        )
    old_type = int(current.get("task_type") or 0)
    task_type = old_type if values["task_type"] is None else _task_type(values["task_type"])
    if task_type != old_type and OFF in (task_type, old_type):
        # The endpoint does not document what happens to the title and plan, so it cannot be verified.
        raise invalid("An entry cannot be changed to or from Off here; use the TestLink page.")
    fields = _fields(values, task_type)
    if task_type != old_type:
        fields["task_type"] = task_type
        if task_type in CASE_TITLE_TYPES and "title" not in fields:
            _title(current.get("title"), task_type)
    target: dict[str, Any] = {}
    if values["project"] is not None or values["plan"] is not None:
        if task_type == OFF:
            raise invalid("Off entries take no project or plan.")
        if not values["project"] or not values["plan"]:
            raise invalid("Pass project and plan together to change the test plan.")
        target = _exact_plan(write_client(endpoint.runtime), values["project"], values["plan"])
        fields["testplan_id"] = int(target["plan"]["id"])
    if new_day is not None:
        fields["submit_date"] = new_day
    changes = {name: value for name, value in fields.items() if not _same(name, current.get(name), value)}
    if not changes:
        raise invalid("The correction changes nothing.")
    return current, target, {"id": task_id, **changes}


def _read_day(endpoint: Endpoint, day: str) -> list[dict[str, Any]]:
    rows = get_rows(endpoint, {"start_date": day, "end_date": day}, field="tasks")
    if any(str(row.get("submit_date")) != day for row in rows):
        raise TestLinkError("TestLink returned entries outside the requested date.", code="UNEXPECTED_RESPONSE")
    return rows


def _total(rows: list[dict[str, Any]]) -> float:
    return round(sum(row_hours(row) for row in rows), 2)


def _summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{name: row.get(name) for name in SUMMARY_FIELDS} for row in rows]


def _stored_id(task: Any) -> dict[str, Any] | None:
    # The caller already has the verified content; the audit file keeps the whole entry.
    return {name: task.get(name) for name in ("id", "submit_date")} if isinstance(task, dict) else None


def _readback(
    before: list[dict[str, Any]], after: list[dict[str, Any]], request: dict[str, Any], current: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Return the stored entry when it is exactly what was requested."""
    if current is not None:
        expected = {**current, **request}
        found = [row for row in after if str(row.get("id")) == str(request["id"])]
    else:
        known = {str(row.get("id")) for row in before}
        expected = {**request, "rm_linked": 0}
        found = [row for row in after if str(row.get("id")) not in known]
        # Another entry may be recorded at the same moment, so look for ours among the new ones.
        found = [row for row in found if _matches(row, {k: v for k, v in expected.items() if k != "rm_linked"})]
    expected["rm_linked"] = expected.get("rm_linked") or 0
    found = [{**row, "rm_linked": row.get("rm_linked") or 0} for row in found]
    return found[0] if len(found) == 1 and _matches(found[0], expected) else None


def submit_other_task(
    *,
    operation_id: str,
    environment: str,
    submit_date: str,
    task_id: int | None = None,
    new_submit_date: str | None = None,
    task_type: int | None = None,
    working_time: int | float | None = None,
    project: str | None = None,
    plan: str | None = None,
    title: str | None = None,
    details: str | None = None,
    rm_id: int | None = None,
    write: bool = False,
    preview_digest: str | None = None,
    audit_dir: str = DEFAULT_AUDIT_DIR,
    env_file: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Preview, record or correct one working-hours entry of the key owner."""
    # The server does not enforce the input schema, so only a real boolean true may write.
    write = write is True
    validate_operation_id(operation_id)
    day = date_argument(submit_date, "submit_date").isoformat()
    if task_id is not None:
        integer_argument(task_id, "task_id", minimum=1)
    new_day = None if new_submit_date is None else date_argument(new_submit_date, "new_submit_date").isoformat()
    if new_day is not None and task_id is None:
        raise invalid("new_submit_date only moves an existing entry; pass its task_id.")
    values = {
        "task_type": task_type, "working_time": working_time, "project": project, "plan": plan,
        "title": title, "details": details, "rm_id": rm_id,
    }
    endpoint = open_endpoint(OTHER_TASKS_ENDPOINT_ENV, environment=environment, env_file=env_file, timeout=timeout)
    moved = new_day is not None and new_day != day
    entry_day = new_day if moved else day
    days = f"{day} and {entry_day}" if moved else day
    check = f"Check {days} with testlink_list_other_tasks."
    base = {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "operation_id": operation_id,
        "environment": endpoint.environment,
    }
    if write:
        # Checked first: after a successful write the day has changed, so its plan cannot be rebuilt.
        finished = finished_operation(
            operation_id=operation_id, digest=str(preview_digest or ""), audit_dir=audit_dir,
            action=ACTION, code_prefix=CODE_PREFIX, check=check,
        )
        if finished is not None:
            path, earlier = finished
            return {
                **base,
                "preview_digest": preview_digest,
                "status": "skipped-resume",
                "verification_status": "verified",
                "task": _stored_id(earlier.get("task")),
                "audit_id": path.name,
            }

    before = _read_day(endpoint, day)
    current: dict[str, Any] | None = None
    target: dict[str, Any] = {}
    duplicates: list[dict[str, Any]] = []
    if task_id is None:
        target, request = _new_entry(endpoint, day, values)
    else:
        current, target, request = _correction(endpoint, task_id, new_day, values, before)
    entry_rows = _read_day(endpoint, entry_day) if moved else before
    if current is None or any(name in request for name in ("submit_date", *IDENTITY_FIELDS)):
        entry = {**(current or {}), **request}
        identity = {name: entry[name] for name in IDENTITY_FIELDS if name in entry}
        others = [row for row in entry_rows if current is None or str(row.get("id")) != str(task_id)]
        duplicates = [row for row in others if _matches(row, identity)]
    replaced = row_hours(current) if current else 0
    hours = float(request.get("working_time", replaced))
    totals = {entry_day: {"now": _total(entry_rows)}}
    totals[entry_day]["after"] = round(totals[entry_day]["now"] - (0 if moved else replaced) + hours, 2)
    if moved:
        totals[day] = {"now": _total(before), "after": round(_total(before) - replaced, 2)}
    if totals[entry_day]["after"] > MAX_DAY_HOURS:
        raise invalid(f"{entry_day} would total {totals[entry_day]['after']} hours, more than {MAX_DAY_HOURS}.")

    # Possible duplicates and the corrected entry are part of the digest, so a change to either
    # after the review needs a new preview. Unrelated entries of the same day do not.
    contract_plan = {
        **base,
        "action": ACTION,
        "endpoint": endpoint.url,
        "target": target,
        "request": request,
        "current": current,
        "possible_duplicates": duplicates,
    }
    assert_safe_contract(contract_plan)
    if not write:
        warnings = []
        if duplicates:
            warnings.append(
                f"{len(duplicates)} entry with the same type, plan and title already exists on {entry_day}; "
                + ("this change makes another one." if current else
                   "writing adds another one. To change it, pass its id as task_id.")
            )
        return {
            **base,
            "mode": "preview",
            "preview_digest": payload_digest(contract_plan),
            "planned_write": True,
            "operation": "correct" if current else "create",
            "submit_date": day,
            "task_type_name": TASK_TYPES.get({**(current or {}), **request}.get("task_type")),
            "target": target,
            "request": request,
            # Only what identifies the entry and what changes; the digest covers the whole entry.
            "current": current and {name: current.get(name) for name in dict.fromkeys(("id", "title", *request))},
            "existing_entries_that_day": _summary(before),
            **({"existing_entries_on_new_date": _summary(entry_rows)} if moved else {}),
            "day_total_hours": totals,
            "possible_duplicates": _summary(duplicates),
            "side_effects": [
                "Recorded under the API key owner. The API cannot delete an entry.",
                "Redmine is not updated; rm_id is only a reference link.",
                MAIL_EFFECT,
            ],
            "warnings": warnings,
        }

    validate_preview_digest(contract_plan, str(preview_digest or ""))

    def verify(response: dict[str, Any]) -> dict[str, Any]:
        after = _read_day(endpoint, entry_day)
        left = _read_day(endpoint, day) if moved else []
        task = _readback(before, after, request, current)
        if any(str(row.get("id")) == str(task_id) for row in left):
            task = None
        return {
            "status": "success" if task else "verification_failed",
            "verification_status": "verified" if task else "verification_failed",
            "task": task,
            "readback": after + left,
        }

    outcome, audit_id = post_once(
        endpoint,
        record={**base, "action": ACTION, "preview_digest": preview_digest, "plan": contract_plan},
        request=request,
        audit_dir=audit_dir,
        code_prefix=CODE_PREFIX,
        check=check,
        verify=verify,
    )
    if outcome["task"] is None:
        raise TestLinkError(
            f"TestLink accepted the write but {days} does not show the exact entry; do not resend. {check} "
            f"Audit: {audit_id}",
            code="OTHER_TASK_READBACK_MISMATCH",
        )
    return {
        **base,
        "preview_digest": preview_digest,
        "status": "success",
        "verification_status": "verified",
        "task": _stored_id(outcome["task"]),
        "day_total_hours": {
            name: _total([row for row in outcome["readback"] if row.get("submit_date") == name]) for name in totals
        },
        "audit_id": audit_id,
    }


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {"testlink_submit_other_task": submit_other_task}
