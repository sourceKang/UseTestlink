"""Shared safety steps for one-shot writes to the site-specific JSON endpoints."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any, Callable

from testlink_agent_core.errors import TestLinkError, normalize_testlink_error

from .audit import find_operation_audits, utc_now_iso, write_operation_audit
from .work_api import Endpoint, request_json


# The endpoints run the same code as the web page, mail included, and do not say who receives it.
MAIL_EFFECT = "TestLink may send the same notification e-mails as its web page."
_OPERATION_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")
# Statuses the endpoints document as rejected before anything is stored. Every other failure of
# the POST (500, a gateway error, a timeout, an unreadable answer) may have stored something.
_NOT_WRITTEN_CODES = {f"HTTP_{code}" for code in (301, 302, 303, 307, 308, 400, 401, 403, 404, 405, 409, 422)}


def _not_written(error: TestLinkError) -> bool:
    # 502 means "issue tracker unreadable, nothing written" only when the endpoint itself says so in
    # its JSON answer; a proxy can also answer 502 after the endpoint stored something.
    from_endpoint = isinstance(error.raw, dict) and error.raw.get("endpoint_error") is True
    return error.code in _NOT_WRITTEN_CODES or (error.code == "HTTP_502" and from_endpoint)


def invalid(message: str) -> TestLinkError:
    return TestLinkError(message, code="INVALID_ARGUMENT")


def validate_operation_id(operation_id: Any) -> None:
    if not _OPERATION_ID_RE.fullmatch(str(operation_id or "")):
        raise invalid("operation_id must be 1-128 letters, digits, dots, dashes or underscores.")


def plain_text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise invalid(f"{name} must be text.")
    text = value.replace("\r\n", "\n").strip()
    if any(ord(char) > 0xFFFF for char in text):
        raise invalid(f"{name} must not contain emoji; TestLink cannot store them.")
    return text


def same_text(stored: Any, expected: Any) -> bool:
    """Compare text that the web page may store HTML-escaped and with its own line endings."""
    return " ".join(html.unescape(str(stored or "")).split()) == " ".join(html.unescape(str(expected or "")).split())


def finished_operation(
    *, operation_id: str, digest: str, audit_dir: str, action: str, code_prefix: str, check: str
) -> tuple[Path, dict[str, Any]] | None:
    """Return the audit of a finished write; fail closed when any earlier outcome is unresolved."""
    finished: tuple[Path, dict[str, Any]] | None = None
    for path, record in find_operation_audits(operation_id, audit_dir, action=action):
        status = record.get("status")
        if status == "success":
            finished = finished or (path, record)
        elif status != "failed":
            raise TestLinkError(
                f"An earlier write of this operation may have been stored. {check} Use a new operation_id only "
                f"after that check shows it is needed. Audit: {path.name}",
                code=f"{code_prefix}_INDETERMINATE",
            )
    if finished and finished[1].get("preview_digest") != digest:
        raise TestLinkError(
            "This operation_id already recorded a different request; use a new operation_id.",
            code=f"{code_prefix}_OPERATION_REUSED",
        )
    return finished


def post_once(
    endpoint: Endpoint,
    *,
    record: dict[str, Any],
    request: dict[str, Any],
    audit_dir: str,
    code_prefix: str,
    check: str,
    verify: Callable[[dict[str, Any]], dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    """Audit, POST exactly once, then store what verify() read back. Nothing is retried.

    verify() receives the endpoint's answer and returns the audit fields of the outcome, including
    "status": "success" only for a fully verified write.
    """
    started = write_operation_audit({**record, "status": "started", "started_at": utc_now_iso()}, audit_dir)
    response: Any = None
    try:
        response = request_json(endpoint, body=request)
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise TestLinkError("TestLink did not confirm the write.", code="UNEXPECTED_RESPONSE")
        outcome = verify(response)
    except Exception as exc:
        error = normalize_testlink_error(exc)
        rejected = response is None and _not_written(error)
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
            f"The write may have been stored; do not resend. {check} Cause: {error.message} Audit: {started.name}",
            code=f"{code_prefix}_INDETERMINATE",
        ) from exc
    completed = write_operation_audit(
        {**record, "response": response, **outcome, "finished_at": utc_now_iso()}, audit_dir, audit_id=started.name
    )
    return outcome, completed.name
