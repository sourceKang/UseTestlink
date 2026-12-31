"""Protected submit of one Release Note verify result.

TestLink runs the same code as its web page: it stores an execution, writes the result to the
related testcases, and changes the linked issue. The tool therefore reports success only when the
stored result and the issue status TestLink read back both fit the submitted status.
"""

from __future__ import annotations

from typing import Any, Callable

from qa_mcp_contracts import CONTRACT_SCHEMA_VERSION, assert_safe_contract, payload_digest, validate_preview_digest
from testlink_agent_core.errors import TestLinkError

from .config import DEFAULT_AUDIT_DIR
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
    NOTE_TYPES,
    RELEASE_NOTE_ENDPOINT_ENV,
    RELEASE_NOTE_SERVER_LIMIT,
    get_rows,
    integer_argument,
    open_endpoint,
)


ACTION = "submit-release-note-result"
CODE_PREFIX = "RELEASE_NOTE"
STATUSES = {"p": "Pass", "f": "Fail", "a": "Waived", "x": "Can't be verified"}
ISSUE_EFFECTS = {"p": "closed", "f": "returned", "a": "set to Pending", "x": "closed"}
# Issue status TestLink should read back. The status a Fail returns to is site-specific, so for "f"
# only a status that is clearly not returned is a mismatch.
_EXPECTED_ISSUE_STATUS = {"p": "closed", "x": "closed", "a": "pending"}
_NOT_RETURNED = {"", "closed", "resolved", "released", "pending"}


def _last_result(row: dict[str, Any]) -> dict[str, Any]:
    last = row.get("last_result")
    return last if isinstance(last, dict) else {}


def _find_note(rows: list[dict[str, Any]], release_note_id: int) -> dict[str, Any]:
    found = [row for row in rows if str(row.get("id")) == str(release_note_id)]
    if len(found) == 1:
        return found[0]
    hint = " The list was cut at the server limit; pass build_id." if len(rows) >= RELEASE_NOTE_SERVER_LIMIT else ""
    raise TestLinkError(
        f"Release note {release_note_id} is not assigned to you on an open build.{hint}", code="RELEASE_NOTE_NOT_FOUND"
    )


def _request(note: dict[str, Any], status: Any, execution_duration: Any, notes: Any) -> dict[str, Any]:
    request: dict[str, Any] = {"id": int(note["id"])}
    text = plain_text(notes, "notes") if notes is not None else ""
    if status is None:
        if execution_duration is not None:
            raise invalid("execution_duration is only valid with a status.")
        if not text:
            raise invalid("notes is required when no status is given.")
        return {**request, "notes": text}
    if not isinstance(status, str) or status not in STATUSES:
        raise invalid("status must be one of p, f, a, x.")
    if note.get("note_type") == "r":
        raise invalid("Retest notes take no status; only notes can be updated.")
    if status == "a" and note.get("note_type") != "f":
        raise invalid("Waived (a) is valid only for Fix notes.")
    if execution_duration is None:
        raise invalid("execution_duration (minutes) is required with a status.")
    request.update(status=status, execution_duration=integer_argument(execution_duration, "execution_duration", minimum=1))
    return {**request, "notes": text} if text else request


def _result_stored(before: dict[str, Any], after: dict[str, Any], request: dict[str, Any], response: dict[str, Any]) -> bool:
    old, new = _last_result(before), _last_result(after)
    if str(response.get("release_note_id")) != str(request["id"]):
        return False
    if "notes" in request and not same_text(new.get("notes"), request["notes"]):
        return False
    if "status" not in request:
        # A notes-only update must not produce a verdict that was not there before.
        return str(new.get("status") or "") in {"", str(old.get("status") or "")}
    return (
        new.get("status") == request["status"]
        and str(new.get("execution_duration")) == str(request["execution_duration"])
        and bool(new.get("execution_id"))
        and str(new.get("execution_id")) != str(old.get("execution_id"))
        and str(new.get("execution_id")) == str(response.get("execution_id"))
    )


def _issue_outcome(issue_id: str, status: str | None, issue_status: str) -> str:
    if not issue_id:
        return "no-linked-issue"
    if status is None:
        return "not-changed-by-notes"
    actual = issue_status.strip().casefold()
    if status == "f":
        return "mismatch" if actual in _NOT_RETURNED else "as-expected"
    return "as-expected" if actual == _EXPECTED_ISSUE_STATUS[status] else "mismatch"


def submit_release_note_result(
    *,
    operation_id: str,
    environment: str,
    release_note_id: int,
    status: str | None = None,
    execution_duration: int | None = None,
    notes: str | None = None,
    build_id: int | None = None,
    write: bool = False,
    preview_digest: str | None = None,
    audit_dir: str = DEFAULT_AUDIT_DIR,
    env_file: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Preview or submit the verify result of one release note assigned to the key owner."""
    # The server does not enforce the input schema, so only a real boolean true may write.
    write = write is True
    validate_operation_id(operation_id)
    integer_argument(release_note_id, "release_note_id", minimum=1)
    params = {} if build_id is None else {"build_id": str(integer_argument(build_id, "build_id", minimum=1))}
    endpoint = open_endpoint(RELEASE_NOTE_ENDPOINT_ENV, environment=environment, env_file=env_file, timeout=timeout)
    base = {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "operation_id": operation_id,
        "environment": endpoint.environment,
    }
    check = (
        f"Check release note {release_note_id} with testlink_list_release_notes and its issue with redmine_get_issue."
    )
    if write:
        # Checked first: a stored result changes the note, so its plan cannot be rebuilt afterwards.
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
                "last_result": earlier.get("last_result"),
                "issue": earlier.get("issue"),
                "audit_id": path.name,
            }

    note = _find_note(get_rows(endpoint, params, field="release_notes"), release_note_id)
    request = _request(note, status, execution_duration, notes)
    issue_id = str(note.get("content_id") or "").strip()
    # The full note, including its latest result, is part of the digest: any change after the
    # review needs a new preview. Details can exceed 30,000 characters, so only their digest is kept.
    current = {key: value for key, value in note.items() if key != "details"}
    contract_plan = {
        **base,
        "action": ACTION,
        "endpoint": endpoint.url,
        "current": current,
        "details_digest": payload_digest(str(note.get("details") or "")),
        "request": request,
    }
    assert_safe_contract(contract_plan)
    if not write:
        warnings: list[str] = []
        previous = _last_result(note).get("status")
        if previous and status:
            warnings.append(
                f"This note already has the result {STATUSES.get(previous, previous)!r}; writing adds another one."
            )
        if status == "x" and issue_id:
            warnings.append("Can't be verified also closes the issue, although nothing was verified.")
        effects = [
            "TestLink adds an execution record under the API key owner, also for notes only; the API cannot delete it.",
            MAIL_EFFECT,
        ]
        if status:
            if note.get("relate_tc"):
                effects.append(f"The result is also written to the related testcases: {note['relate_tc']}.")
            if issue_id:
                effects.append(f"Issue {issue_id} will be {ISSUE_EFFECTS[status]}.")
        if "notes" in request and issue_id:
            effects.append(f"The notes are also written to issue {issue_id}.")
        checks: list[str] = []
        if issue_id:
            checks.append(f"Read issue {issue_id} with redmine_get_issue and show the user its current status.")
            if status:
                checks.append("The issue must already be released; otherwise TestLink refuses the result (HTTP 409).")
        return {
            **base,
            "mode": "preview",
            "preview_digest": payload_digest(contract_plan),
            "planned_write": True,
            "release_note": {
                **current,
                "note_type_name": NOTE_TYPES.get(note.get("note_type")),
                "details_chars": len(str(note.get("details") or "")),
            },
            "request": request,
            "status_name": STATUSES.get(status) if status else "notes only",
            "issue": {"id": issue_id or None, "effect": ISSUE_EFFECTS[status] if status and issue_id else None},
            "side_effects": effects,
            "pre_write_checks": checks,
            "warnings": warnings,
        }

    validate_preview_digest(contract_plan, str(preview_digest or ""))

    def verify(response: dict[str, Any]) -> dict[str, Any]:
        after = _find_note(get_rows(endpoint, params, field="release_notes"), release_note_id)
        issue_status = str(response.get("issue_status") or "")
        stored = _result_stored(note, after, request, response)
        issue = {"id": issue_id or None, "status": issue_status or None,
                 "outcome": _issue_outcome(issue_id, status, issue_status)}
        verified = stored and issue["outcome"] != "mismatch"
        return {
            "status": "success" if verified else "verification_failed",
            "verification_status": "verified" if verified else "verification_failed",
            "result_stored": stored,
            "last_result": after.get("last_result"),
            "issue": issue,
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
    if not outcome["result_stored"]:
        raise TestLinkError(
            "TestLink accepted the write but the release note does not show the exact result; do not resend. "
            f"{check} Audit: {audit_id}",
            code="RELEASE_NOTE_READBACK_MISMATCH",
        )
    if outcome["status"] != "success":
        raise TestLinkError(
            f"The result was stored, but issue {issue_id} should be {ISSUE_EFFECTS[str(status)]} and TestLink reports "
            f"{outcome['issue']['status'] or 'no status'!r}. Do not resend. {check} Audit: {audit_id}",
            code="RELEASE_NOTE_ISSUE_MISMATCH",
        )
    return {
        **base,
        "preview_digest": preview_digest,
        "status": "success",
        "verification_status": "verified",
        "release_note_id": release_note_id,
        "last_result": outcome["last_result"],
        "issue": outcome["issue"],
        "audit_id": audit_id,
    }


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "testlink_submit_release_note_result": submit_release_note_result,
}
