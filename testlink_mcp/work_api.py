"""Access to the corporate Other Tasks and Release Note Verify endpoints.

Both are site-specific JSON endpoints under the TestLink web root. Their script names are
configuration (TESTLINK_OTHER_TASKS_ENDPOINT, TESTLINK_RELEASE_NOTE_ENDPOINT) and are not
recorded in this repository. The personal TestLink API key goes in the X-API-Key header, so
requests always use https and never follow redirects. The list tools here only GET; the
protected working-hours write is in worktime.py.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from qa_mcp_contracts import CONTRACT_SCHEMA_VERSION
from testlink_agent_core.errors import TestLinkError

from . import custom_api
from .config import TestLinkRuntime, load_runtime, validate_environment


OTHER_TASKS_ENDPOINT_ENV = "TESTLINK_OTHER_TASKS_ENDPOINT"
RELEASE_NOTE_ENDPOINT_ENV = "TESTLINK_RELEASE_NOTE_ENDPOINT"
_ENDPOINT_NAME_RE = re.compile(r"[A-Za-z0-9_-]+\.php")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

TASK_TYPES = {1: "Task", 2: "Off", 3: "Auto Scripting", 4: "TC create/modify"}
NOTE_TYPES = {"n": "New", "c": "Change", "f": "Fix", "e": "Enhance", "r": "Retest"}
# The endpoint returns at most this many release notes and does not say when it cut the list.
RELEASE_NOTE_SERVER_LIMIT = 500
DEFAULT_RELEASE_NOTE_LIMIT = 50
NOTES_EXCERPT_LIMIT = 200


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would resend the API key header to whatever host it names."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# Internal host: bypass any corporate proxy picked up from the environment.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _configured_endpoint(env_name: str) -> str:
    value = os.environ.get(env_name, "").strip()
    if not value:
        raise TestLinkError(
            f"{env_name} is required for this tool; set it to the script name from the TestLink administrator.",
            code="CONFIG_MISSING",
        )
    if not _ENDPOINT_NAME_RE.fullmatch(value):
        raise TestLinkError(
            f"{env_name} must be a script name such as name.php, without a path or query.",
            code="CONFIG_INVALID",
        )
    return value


def _https_base_url(xmlrpc_url: str) -> str:
    """Return the web root on https, also when TESTLINK_URL still uses http for XML-RPC."""
    parsed = urlsplit(custom_api.web_base_url(xmlrpc_url))
    if parsed.scheme != "https" and parsed.port not in (None, 80):
        raise TestLinkError(
            "This tool sends the API key only over https; TESTLINK_URL uses http on a custom port.",
            code="CONFIG_INVALID",
        )
    netloc = parsed.netloc if parsed.scheme == "https" else parsed.netloc.removesuffix(":80")
    return urlunsplit(("https", netloc, parsed.path, "", ""))


def _error_detail(body: bytes) -> str:
    try:
        payload = json.loads(body)
    except ValueError:
        return ""
    if not isinstance(payload, dict) or payload.get("ok") is not False:
        return ""
    return str(payload.get("error") or "")[:500]


@dataclass(frozen=True)
class Endpoint:
    runtime: TestLinkRuntime
    environment: str
    url: str


def open_endpoint(endpoint_env: str, *, environment: str, env_file: str | None, timeout: int) -> Endpoint:
    runtime = load_runtime(env_file=env_file, timeout=timeout)
    selected = validate_environment(environment, runtime.environment)
    script = _configured_endpoint(endpoint_env)
    return Endpoint(runtime, selected, f"{_https_base_url(runtime.settings.url)}/{script}")


def request_json(endpoint: Endpoint, *, params: dict[str, str] | None = None, body: dict[str, Any] | None = None) -> Any:
    """GET, or POST once when body is given. Nothing is retried: a repeated POST can duplicate a record."""
    settings = endpoint.runtime.settings
    target = f"{endpoint.url}?{urllib.parse.urlencode(params)}" if params else endpoint.url
    headers = {"X-API-Key": settings.devkey, "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = urllib.request.Request(target, data=data, headers=headers)
    try:
        with _opener.open(request, timeout=settings.timeout) as response:
            answer = response.read()
    except urllib.error.HTTPError as exc:
        with exc:
            detail = "redirect refused" if 300 <= exc.code < 400 else _error_detail(exc.read())
        raise TestLinkError(
            f"TestLink answered HTTP {exc.code}" + (f": {detail}" if detail else "."),
            code=f"HTTP_{exc.code}",
            raw={"endpoint_error": bool(detail) and exc.code >= 400},
        ) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise TestLinkError(f"TestLink request failed: {exc}", code="HTTP_ERROR") from exc
    try:
        return json.loads(answer)
    except ValueError as exc:
        raise TestLinkError("TestLink did not return JSON.", code="UNEXPECTED_RESPONSE") from exc


def get_rows(endpoint: Endpoint, params: dict[str, str], *, field: str) -> list[dict[str, Any]]:
    payload = request_json(endpoint, params=params)
    rows = payload.get(field) if isinstance(payload, dict) and payload.get("ok") is True else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise TestLinkError(f"TestLink response has no valid {field!r} list.", code="UNEXPECTED_RESPONSE")
    return rows


def date_argument(value: Any, name: str) -> date:
    text = str(value or "").strip()
    try:
        if _DATE_RE.fullmatch(text):
            return date.fromisoformat(text)
    except ValueError:
        pass
    raise TestLinkError(f"{name} must be a valid YYYY-MM-DD date.", code="INVALID_ARGUMENT")


def integer_argument(value: Any, name: str, *, minimum: int, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or (maximum and value > maximum):
        limit = f" and at most {maximum}" if maximum else ""
        raise TestLinkError(f"{name} must be an integer of at least {minimum}{limit}.", code="INVALID_ARGUMENT")
    return value


def _boolean_argument(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise TestLinkError(f"{name} must be true or false.", code="INVALID_ARGUMENT")
    return value


def row_hours(row: dict[str, Any]) -> float:
    try:
        return float(row.get("working_time") or 0)
    except (TypeError, ValueError) as exc:
        raise TestLinkError("TestLink returned a non-numeric working_time.", code="UNEXPECTED_RESPONSE") from exc


def compact_task(row: dict[str, Any]) -> dict[str, Any]:
    """Drop the owner (always the key owner) and empty fields; the hours always stay."""
    return {
        name: value
        for name, value in row.items()
        if name == "working_time" or (name != "user_id" and value not in (None, "", 0, "0"))
    }


def list_other_tasks(
    *,
    operation_id: str,
    environment: str,
    start_date: str | None = None,
    end_date: str | None = None,
    env_file: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """List the key owner's recorded working hours."""
    params: dict[str, str] = {}
    if (start_date is None) != (end_date is None):
        raise TestLinkError("Pass both start_date and end_date, or neither.", code="INVALID_ARGUMENT")
    if start_date is not None:
        start, end = date_argument(start_date, "start_date"), date_argument(end_date, "end_date")
        if start > end:
            raise TestLinkError("start_date must not be after end_date.", code="INVALID_ARGUMENT")
        params = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    endpoint = open_endpoint(OTHER_TASKS_ENDPOINT_ENV, environment=environment, env_file=env_file, timeout=timeout)
    rows = get_rows(endpoint, params, field="tasks")
    by_date: dict[str, float] = {}
    for row in rows:
        day = str(row.get("submit_date") or "")
        by_date[day] = round(by_date.get(day, 0) + row_hours(row), 2)
    return {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "operation_id": operation_id,
        "environment": endpoint.environment,
        "mode": "read-only",
        "range": params or "last 7 days (TestLink default)",
        "total": len(rows),
        "total_hours": round(sum(by_date.values()), 2),
        "hours_by_date": dict(sorted(by_date.items())),
        "tasks": [{**compact_task(row), "task_type_name": TASK_TYPES.get(row.get("task_type"))} for row in rows],
    }


def _result_status(row: dict[str, Any]) -> str:
    last = row.get("last_result")
    return str(last.get("status") or "") if isinstance(last, dict) else ""


def _release_note_row(row: dict[str, Any], *, include_details: bool) -> dict[str, Any]:
    listed = {**row, "note_type_name": NOTE_TYPES.get(row.get("note_type"))}
    if include_details:
        return listed
    # One note's details can exceed 30,000 characters, so lists carry only the length.
    listed["details_chars"] = len(str(listed.pop("details", "") or ""))
    last = row.get("last_result")
    if isinstance(last, dict) and len(str(last.get("notes") or "")) > NOTES_EXCERPT_LIMIT:
        listed["last_result"] = {
            **last,
            "notes": str(last["notes"])[:NOTES_EXCERPT_LIMIT],
            "notes_truncated": True,
        }
    return listed


def list_release_notes(
    *,
    operation_id: str,
    environment: str,
    build_id: int | None = None,
    testplan_id: int | None = None,
    release_note_id: int | None = None,
    pending_only: bool = False,
    include_details: bool = False,
    limit: int = DEFAULT_RELEASE_NOTE_LIMIT,
    offset: int = 0,
    env_file: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """List release notes assigned to the key owner whose build is still open."""
    filters = {
        name: integer_argument(value, name, minimum=1)
        for name, value in (("build_id", build_id), ("testplan_id", testplan_id))
        if value is not None
    }
    if release_note_id is not None:
        integer_argument(release_note_id, "release_note_id", minimum=1)
    _boolean_argument(pending_only, "pending_only")
    _boolean_argument(include_details, "include_details")
    integer_argument(limit, "limit", minimum=1, maximum=RELEASE_NOTE_SERVER_LIMIT)
    integer_argument(offset, "offset", minimum=0)
    endpoint = open_endpoint(RELEASE_NOTE_ENDPOINT_ENV, environment=environment, env_file=env_file, timeout=timeout)
    rows = get_rows(endpoint, {name: str(value) for name, value in filters.items()}, field="release_notes")
    # The endpoint ignores parameters it does not know on GET, so a filter must be proven, not assumed.
    if any(str(row.get(name)) != str(value) for row in rows for name, value in filters.items()):
        raise TestLinkError("TestLink returned release notes outside the requested filter.", code="UNEXPECTED_RESPONSE")
    warnings: list[str] = []
    if len(rows) >= RELEASE_NOTE_SERVER_LIMIT:
        warnings.append(
            f"TestLink returns at most {RELEASE_NOTE_SERVER_LIMIT} release notes, so this list may be incomplete; "
            "narrow it with build_id or testplan_id."
        )
    counts: dict[str, int] = {}
    for row in rows:
        status = _result_status(row) or "pending"
        counts[status] = counts.get(status, 0) + 1
    matched = [
        row
        for row in rows
        if (not pending_only or not _result_status(row))
        and (release_note_id is None or str(row.get("id")) == str(release_note_id))
    ]
    page = matched[offset : offset + limit]
    next_offset = offset + len(page)
    return {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "operation_id": operation_id,
        "environment": endpoint.environment,
        "mode": "read-only",
        "assigned_total": len(rows),
        "status_counts": dict(sorted(counts.items())),
        "matched": len(matched),
        "returned": len(page),
        "next_offset": next_offset if page and next_offset < len(matched) else None,
        "release_notes": [_release_note_row(row, include_details=include_details) for row in page],
        "warnings": warnings,
    }


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "testlink_list_other_tasks": list_other_tasks,
    "testlink_list_release_notes": list_release_notes,
}
