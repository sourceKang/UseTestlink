"""Protected write of the key owner's working hours (TestLink Other Tasks).

One call previews, records or corrects one entry. The endpoint can also update a linked Redmine
issue (rm_linked) and record Off for another user (user_id); neither is offered here, and an
entry that is already linked is refused because TestLink would sync Redmine again.
"""

from __future__ import annotations

import html
import math
import re
from pathlib import Path
from typing import Any, Callable

from qa_mcp_contracts import CONTRACT_SCHEMA_VERSION, assert_safe_contract, payload_digest, validate_preview_digest
from testlink_agent_core.errors import TestLinkError, normalize_testlink_error

from .audit import find_operation_audits, utc_now_iso, write_operation_audit
from .config import DEFAULT_AUDIT_DIR, write_client
from .work_api import (
    OTHER_TASKS_ENDPOINT_ENV,
    TASK_TYPES,
    Endpoint,
    date_argument,
    get_rows,
    integer_argument,
    open_endpoint,
    request_json,
    row_hours,
)


ACTION = "submit-other-task"
OFF = 2
CASE_TITLE_TYPES = {3, 4}
MAX_DAY_HOURS = 24
MAX_TITLE_LENGTH = 255
_CASE_TITLE_RE = re.compile(r"[A-Za-z0-9_]+-\d+(\s*,\s*[A-Za-z0-9_]+-\d+)*")
_OPERATION_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")
EDITABLE_FIELDS = ("working_time", "title", "details", "rm_id")
# Statuses the endpoint documents as rejected before anything is stored. Every other failure of
# the POST (500, a gateway error, a timeout, an unreadable answer) may have stored the entry.
_NOT_WRITTEN_CODES = {f"HTTP_{code}" for code in (301, 302, 303, 307, 308, 400, 401, 403, 404, 405, 409, 422)}


def _invalid(message: str) -> TestLinkError:
    return TestLinkError(message, code="INVALID_ARGUMENT")


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{name} must be text.")
    text = value.replace("\r\n", "\n").strip()
    if any(ord(char) > 0xFFFF for char in text):
        raise _invalid(f"{name} must not contain emoji; TestLink cannot store them.")
    return text


def _title(value: Any, task_type: int) -> str:
    title = _text(value, "title")
    if not title or len(title) > MAX_TITLE_LENGTH or "\n" in title:
        raise _invalid(f"title must be one line of 1-{MAX_TITLE_LENGTH} characters.")
    if task_type in CASE_TITLE_TYPES and not _CASE_TITLE_RE.fullmatch(title):
        raise _invalid(f"For {TASK_TYPES[task_type]}, title must be testcase IDs such as PRJ-123, PRJ-124.")
    return title


def _working_time(value: Any) -> int | float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 < value <= MAX_DAY_HOURS
        or round(value, 2) != value
    ):
        raise _invalid("working_time must be hours above 0 and at most 24, with at most two decimals.")
    return int(value) if value == int(value) else value


def _fields(values: dict[str, Any], task_type: int) -> dict[str, Any]:
    """Validate the editable fields that were given."""
    fields: dict[str, Any] = {}
    if values["working_time"] is not None:
        fields["working_time"] = _working_time(values["working_time"])
    if values["title"] is not None:
        if task_type == OFF:
            raise _invalid("Off entries take no title; use details.")
        fields["title"] = _title(values["title"], task_type)
    if values["details"] is not None:
        fields["details"] = _text(values["details"], "details")
    if values["rm_id"] is not None:
        fields["rm_id"] = integer_argument(values["rm_id"], "rm_id", minimum=1)
    return fields


def _same(field: str, stored: Any, expected: Any) -> bool:
    if field == "working_time":
        try:
            return abs(float(stored) - float(expected)) < 0.005
        except (TypeError, ValueError):
            return False
    # The web page may store text HTML-escaped and with its own line endings.
    return " ".join(html.unescape(str(stored or "")).split()) == " ".join(html.unescape(str(expected or "")).split())


def _matches(row: dict[str, Any], expected: dict[str, Any]) -> bool:
    return all(_same(field, row.get(field), value) for field, value in expected.items())


def _exact_plan(client: Any, project: Any, plan: Any) -> dict[str, dict[str, str]]:
    def one(label: str, name: Any, rows: list[dict[str, Any]]) -> dict[str, str]:
        wanted = str(name or "").strip().casefold()
        found = [row for row in rows if wanted and str(row.get("name") or "").strip().casefold() == wanted]
        if len(found) != 1:
            raise _invalid(f"Expected exactly one {label} named {name!r}; found {len(found)}.")
        return {"id": str(found[0]["id"]), "name": str(found[0]["name"])}

    project_row = one("project", project, client.get_projects())
    return {"project": project_row, "plan": one("plan", plan, client.get_project_test_plans(project_row["id"]))}


def _new_entry(endpoint: Endpoint, day: str, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    task_type = values["task_type"]
    if isinstance(task_type, bool) or task_type not in TASK_TYPES:
        raise _invalid("task_type is required for a new entry: 1 Task, 2 Off, 3 Auto Scripting, 4 TC create/modify.")
    if values["working_time"] is None:
        raise _invalid("working_time is required for a new entry.")
    fields = _fields(values, task_type)
    request: dict[str, Any] = {"task_type": task_type, "submit_date": day, **fields}
    if task_type == OFF:
        if values["project"] is not None or values["plan"] is not None:
            raise _invalid("Off entries take no project or plan.")
        return {}, request
    if "title" not in fields:
        raise _invalid("title is required for this task_type.")
    if not values["project"] or not values["plan"]:
        raise _invalid("project and plan are required for this task_type.")
    target = _exact_plan(write_client(endpoint.runtime), values["project"], values["plan"])
    return target, {**request, "testplan_id": int(target["plan"]["id"])}


def _correction(task_id: int, values: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    if any(values[name] is not None for name in ("task_type", "project", "plan")):
        raise _invalid("A correction can change only " + ", ".join(EDITABLE_FIELDS) + "; use the TestLink page for the rest.")
    found = [row for row in rows if str(row.get("id")) == str(task_id)]
    if len(found) != 1:
        raise TestLinkError(f"You have no entry {task_id} on that submit_date.", code="TASK_NOT_FOUND")
    current = found[0]
    if str(current.get("rm_linked") or "0") != "0":
        raise TestLinkError(
            "This entry is linked to a Redmine issue and changing it would update that issue; use the TestLink page.",
            code="LINKED_TASK_UNSUPPORTED",
        )
    fields = _fields(values, int(current.get("task_type") or 0))
    changes = {name: value for name, value in fields.items() if not _same(name, current.get(name), value)}
    if not changes:
        raise _invalid("The correction changes nothing.")
    return current, {"id": task_id, **changes}


def _previous_operation(operation_id: str, digest: str, audit_dir: str) -> dict[str, Any] | None:
    """Return the finished result of this operation; fail closed when its outcome is unknown."""
    finished: tuple[Path, dict[str, Any]] | None = None
    for path, record in find_operation_audits(operation_id, audit_dir, action=ACTION):
        status = record.get("status")
        if status in {"started", "indeterminate", "verification_failed"}:
            raise TestLinkError(
                "An earlier write of this operation may have been stored. Check the date with "
                "testlink_list_other_tasks, and use a new operation_id only if the entry is missing or wrong. "
                f"Audit: {path.name}",
                code="OTHER_TASK_INDETERMINATE",
            )
        if status == "success":
            finished = finished or (path, record)
    if finished is None:
        return None
    path, record = finished
    if record.get("preview_digest") != digest:
        raise TestLinkError(
            "This operation_id already recorded a different entry; use a new operation_id.",
            code="OTHER_TASK_OPERATION_REUSED",
        )
    return {
        "status": "skipped-resume",
        "verification_status": "verified",
        "task": record.get("task"),
        "audit_id": path.name,
    }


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
    if not _OPERATION_ID_RE.fullmatch(str(operation_id or "")):
        raise _invalid("operation_id must be 1-128 letters, digits, dots, dashes or underscores.")
    day = date_argument(submit_date, "submit_date").isoformat()
    if task_id is not None:
        integer_argument(task_id, "task_id", minimum=1)
    values = {
        "task_type": task_type, "working_time": working_time, "project": project, "plan": plan,
        "title": title, "details": details, "rm_id": rm_id,
    }
    endpoint = open_endpoint(OTHER_TASKS_ENDPOINT_ENV, environment=environment, env_file=env_file, timeout=timeout)
    day_range = {"start_date": day, "end_date": day}
    base = {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "operation_id": operation_id,
        "environment": endpoint.environment,
    }
    if write:
        # Checked first: after a successful write the day has changed, so its plan cannot be rebuilt.
        previous = _previous_operation(operation_id, str(preview_digest or ""), audit_dir)
        if previous is not None:
            return {**base, "preview_digest": preview_digest, **previous}

    before = get_rows(endpoint, day_range, field="tasks")
    if any(str(row.get("submit_date")) != day for row in before):
        raise TestLinkError("TestLink returned entries outside the requested date.", code="UNEXPECTED_RESPONSE")
    current: dict[str, Any] | None = None
    target: dict[str, Any] = {}
    duplicates: list[dict[str, Any]] = []
    if task_id is None:
        target, request = _new_entry(endpoint, day, values)
        identity = {name: request[name] for name in ("task_type", "testplan_id", "title") if name in request}
        duplicates = [row for row in before if _matches(row, identity)]
    else:
        current, request = _correction(task_id, values, before)
    day_total = round(sum(row_hours(row) for row in before), 2)
    replaced = row_hours(current) if current else 0
    new_total = round(day_total - replaced + float(request.get("working_time", replaced)), 2)
    if new_total > MAX_DAY_HOURS:
        raise _invalid(f"{day} would total {new_total} hours, more than {MAX_DAY_HOURS}.")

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
                f"{len(duplicates)} entry with the same type, plan and title already exists on {day}; "
                "writing adds another one. To change it, pass its id as task_id."
            )
        return {
            **base,
            "mode": "preview",
            "preview_digest": payload_digest(contract_plan),
            "planned_write": True,
            "operation": "correct" if current else "create",
            "submit_date": day,
            "task_type_name": TASK_TYPES.get((current or request).get("task_type")),
            "target": target,
            "request": request,
            "current": current,
            "existing_entries_that_day": before,
            "day_total_hours": {"now": day_total, "after": new_total},
            "possible_duplicates": duplicates,
            "side_effects": [
                "Recorded under the API key owner. The API cannot delete an entry.",
                "Redmine is not updated; rm_id is only a reference link.",
            ],
            "warnings": warnings,
        }

    validate_preview_digest(contract_plan, str(preview_digest or ""))
    record = {**base, "action": ACTION, "preview_digest": preview_digest, "plan": contract_plan}
    started = write_operation_audit({**record, "status": "started", "started_at": utc_now_iso()}, audit_dir)
    response: Any = None
    try:
        response = request_json(endpoint, body=request)
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise TestLinkError("TestLink did not confirm the write.", code="UNEXPECTED_RESPONSE")
        after = get_rows(endpoint, day_range, field="tasks")
        task = _readback(before, after, request, current)
    except Exception as exc:
        error = normalize_testlink_error(exc)
        rejected = response is None and error.code in _NOT_WRITTEN_CODES
        write_operation_audit(
            {
                **record,
                "status": "failed" if rejected else "indeterminate",
                "response": response,
                "error": error.to_dict(),
                "finished_at": utc_now_iso(),
            },
            audit_dir,
            audit_id=started.name,
        )
        if rejected:
            raise TestLinkError(f"Nothing was recorded. {error.message}", code=error.code) from exc
        raise TestLinkError(
            f"The entry may have been recorded; do not resend. Check {day} with testlink_list_other_tasks. "
            f"Cause: {error.message} Audit: {started.name}",
            code="OTHER_TASK_INDETERMINATE",
        ) from exc
    completed = write_operation_audit(
        {
            **record,
            "status": "success" if task else "verification_failed",
            "verification_status": "verified" if task else "verification_failed",
            "response": response,
            "task": task,
            "readback": after,
            "finished_at": utc_now_iso(),
        },
        audit_dir,
        audit_id=started.name,
    )
    if task is None:
        raise TestLinkError(
            f"TestLink accepted the write but {day} does not show the exact entry; do not resend. Check it with "
            f"testlink_list_other_tasks. Audit: {completed.name}",
            code="OTHER_TASK_READBACK_MISMATCH",
        )
    return {
        **base,
        "preview_digest": preview_digest,
        "status": "success",
        "verification_status": "verified",
        "task": task,
        "day_total_hours": round(sum(row_hours(row) for row in after), 2),
        "audit_id": completed.name,
    }


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {"testlink_submit_other_task": submit_other_task}
