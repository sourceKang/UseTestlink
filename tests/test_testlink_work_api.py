from __future__ import annotations

import io
import json
import os
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

from testlink_mcp import api, work_api
from testlink_mcp.server import handle_request
from testlink_mcp.tools import PRESETS, TOOLSETS, tools_for_toolset


API_KEY = "testlink-secret"
NEW_TOOLS = {"testlink_list_other_tasks", "testlink_list_release_notes"}


def note(note_id, *, build_id=7, status=None, details="", notes=""):
    last = None if status is None else {"execution_id": 1, "status": status, "notes": notes}
    return {
        "id": note_id, "testplan_id": 5, "build_id": build_id, "note_type": "f",
        "title": f"Note {note_id}", "details": details, "last_result": last,
    }


class FakeOpener:
    def __init__(self, payload=None, *, error=None):
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.error = error
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        if self.error:
            raise self.error
        return io.BytesIO(self.body)


def http_error(code, body=b"", headers=None):
    return urllib.error.HTTPError("https://testlink.example.com/x.php", code, "error", headers or {}, io.BytesIO(body))


class WorkApiTests(unittest.TestCase):
    def call(self, name, opener, *, url="https://testlink.example.com/testlink", env=None, **arguments):
        settings = SimpleNamespace(url=url, devkey=API_KEY, timeout=60)
        environment = {
            "TESTLINK_DEVKEY": API_KEY,
            "TESTLINK_WEB_BASE_URL": "",
            "TESTLINK_OTHER_TASKS_ENDPOINT": "tasks.php",
            "TESTLINK_RELEASE_NOTE_ENDPOINT": "notes.php",
            **(env or {}),
        }
        with (
            patch.dict(os.environ, environment),
            patch("testlink_mcp.work_api.load_runtime",
                  return_value=SimpleNamespace(environment="sandbox", settings=settings)),
            patch("testlink_mcp.work_api._opener", opener),
        ):
            return api.call_tool(name, {"operation_id": "op-1", "environment": "sandbox", **arguments})

    def tasks(self, opener, **kwargs):
        return self.call("testlink_list_other_tasks", opener, **kwargs)

    def notes(self, opener, **kwargs):
        return self.call("testlink_list_release_notes", opener, **kwargs)

    def assert_error(self, result, code):
        self.assertFalse(result["ok"], result)
        self.assertEqual(code, result["error"]["error"]["code"])
        self.assertNotIn(API_KEY, str(result))

    def test_tasks_are_read_with_get_and_summed_per_date(self) -> None:
        opener = FakeOpener({"ok": True, "tasks": [
            {"id": 1, "task_type": 1, "submit_date": "2026-01-06", "working_time": 1.2},
            {"id": 2, "task_type": 3, "submit_date": "2026-01-05", "working_time": 3},
            {"id": 3, "task_type": 9, "submit_date": "2026-01-06", "working_time": 3.3},
        ]})
        result = self.tasks(opener, start_date="2026-01-05", end_date="2026-01-06")

        self.assertTrue(result["ok"], result)
        outcome = result["result"]
        self.assertEqual({"2026-01-05": 3.0, "2026-01-06": 4.5}, outcome["hours_by_date"])
        self.assertEqual(7.5, outcome["total_hours"])
        self.assertEqual(["Task", "Auto Scripting", None], [row["task_type_name"] for row in outcome["tasks"]])
        request = opener.requests[0]
        self.assertEqual("GET", request.get_method())
        self.assertEqual(
            "https://testlink.example.com/testlink/tasks.php?start_date=2026-01-05&end_date=2026-01-06",
            request.full_url,
        )
        self.assertEqual(API_KEY, request.get_header("X-api-key"))
        self.assertNotIn(API_KEY, str(result))

    def test_http_testlink_url_is_upgraded_to_https(self) -> None:
        for url in ("http://testlink.example.com/testlink", "http://testlink.example.com:80/testlink"):
            opener = FakeOpener({"ok": True, "tasks": []})
            self.assertTrue(self.tasks(opener, url=url)["ok"])
            self.assertEqual("https://testlink.example.com/testlink/tasks.php", opener.requests[0].full_url)

        opener = FakeOpener({"ok": True, "tasks": []})
        self.assert_error(self.tasks(opener, url="http://testlink.example.com:8080/testlink"), "CONFIG_INVALID")
        self.assertEqual([], opener.requests)

    def test_redirects_are_never_followed(self) -> None:
        handlers = [type(handler) for handler in work_api._opener.handlers]
        self.assertIn(work_api._NoRedirect, handlers)
        self.assertNotIn(work_api.urllib.request.HTTPRedirectHandler, handlers)
        self.assertIsNone(work_api._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.example"))
        self.assert_error(self.tasks(FakeOpener(error=http_error(302))), "HTTP_302")

    def test_missing_or_invalid_configuration_sends_nothing(self) -> None:
        for value, code in (("", "CONFIG_MISSING"), ("../x.php", "CONFIG_INVALID"), ("x.php?a=1", "CONFIG_INVALID")):
            with self.subTest(value=value):
                opener = FakeOpener({"ok": True, "tasks": []})
                self.assert_error(self.tasks(opener, env={"TESTLINK_OTHER_TASKS_ENDPOINT": value}), code)
                self.assertEqual([], opener.requests)

    def test_invalid_arguments_and_environment_send_nothing(self) -> None:
        cases = [
            ("testlink_list_other_tasks", {"start_date": "2026-01-01"}),
            ("testlink_list_other_tasks", {"start_date": "2026-02-30", "end_date": "2026-03-01"}),
            ("testlink_list_other_tasks", {"start_date": "20260101", "end_date": "2026-03-01"}),
            ("testlink_list_other_tasks", {"start_date": "2026-03-02", "end_date": "2026-03-01"}),
            ("testlink_list_release_notes", {"build_id": 0}),
            ("testlink_list_release_notes", {"build_id": "7"}),
            ("testlink_list_release_notes", {"testplan_id": True}),
            ("testlink_list_release_notes", {"pending_only": "yes"}),
            ("testlink_list_release_notes", {"limit": 501}),
            ("testlink_list_release_notes", {"offset": -1}),
        ]
        for name, arguments in cases:
            with self.subTest(arguments=arguments):
                opener = FakeOpener({"ok": True})
                self.assert_error(self.call(name, opener, **arguments), "INVALID_ARGUMENT")
                self.assertEqual([], opener.requests)
        for arguments in ({"environment": "corp"}, {"unknown": 1}):
            opener = FakeOpener({"ok": True})
            self.assertFalse(self.tasks(opener, **arguments)["ok"])
            self.assertEqual([], opener.requests)

    def test_server_errors_are_reported_without_the_key(self) -> None:
        body = json.dumps({"ok": False, "error": f"bad key {API_KEY}"}).encode()
        result = self.tasks(FakeOpener(error=http_error(401, body)))
        self.assert_error(result, "HTTP_401")
        self.assertIn("bad key", result["error"]["error"]["message"])
        self.assert_error(self.tasks(FakeOpener(error=urllib.error.URLError("timed out"))), "HTTP_ERROR")
        for payload in (b"<html>", {"ok": False, "tasks": []}, {"ok": True}, {"ok": True, "tasks": [1]}, []):
            with self.subTest(payload=payload):
                self.assert_error(self.tasks(FakeOpener(payload)), "UNEXPECTED_RESPONSE")

    def test_release_notes_are_compact_by_default(self) -> None:
        opener = FakeOpener({"ok": True, "release_notes": [
            note(1, details="d" * 9000, status="p", notes="n" * 500), note(2), note(3, status=""), note(4, status="f"),
        ]})
        outcome = self.notes(opener)["result"]
        self.assertEqual({"f": 1, "p": 1, "pending": 2}, outcome["status_counts"])
        first = outcome["release_notes"][0]
        self.assertNotIn("details", first)
        self.assertEqual(9000, first["details_chars"])
        self.assertEqual(200, len(first["last_result"]["notes"]))
        self.assertTrue(first["last_result"]["notes_truncated"])
        self.assertEqual("Fix", first["note_type_name"])

        full = self.notes(opener, release_note_id=1, include_details=True)["result"]
        self.assertEqual(1, full["matched"])
        self.assertEqual(9000, len(full["release_notes"][0]["details"]))
        self.assertEqual(500, len(full["release_notes"][0]["last_result"]["notes"]))

    def test_pending_filter_and_paging(self) -> None:
        opener = FakeOpener({"ok": True, "release_notes": [note(1, status="p"), note(2), note(3, status=""), note(4)]})
        first = self.notes(opener, pending_only=True, limit=2)["result"]
        self.assertEqual([2, 3], [row["id"] for row in first["release_notes"]])
        self.assertEqual((4, 3, 2), (first["assigned_total"], first["matched"], first["next_offset"]))
        last = self.notes(opener, pending_only=True, limit=2, offset=2)["result"]
        self.assertEqual([4], [row["id"] for row in last["release_notes"]])
        self.assertIsNone(last["next_offset"])

    def test_filter_is_sent_and_a_response_outside_it_is_rejected(self) -> None:
        opener = FakeOpener({"ok": True, "release_notes": [note(1, build_id=7)]})
        self.assertTrue(self.notes(opener, build_id=7, testplan_id=5)["ok"])
        self.assertTrue(opener.requests[0].full_url.endswith("/notes.php?build_id=7&testplan_id=5"))
        self.assert_error(self.notes(opener, build_id=8), "UNEXPECTED_RESPONSE")

    def test_a_full_server_page_warns_that_it_may_be_cut(self) -> None:
        for count, warnings in ((499, 0), (500, 1)):
            opener = FakeOpener({"ok": True, "release_notes": [note(index) for index in range(1, count + 1)]})
            self.assertEqual(warnings, len(self.notes(opener)["result"]["warnings"]))


class WorkToolsetTests(unittest.TestCase):
    def test_only_their_own_toolset_or_all_exposes_the_new_tools(self) -> None:
        exposing = {name for name, tools in TOOLSETS.items() if tools & NEW_TOOLS}
        self.assertEqual({"worktime", "release-verify", "all"}, exposing)
        for preset in PRESETS:
            self.assertFalse({tool["name"] for tool in tools_for_toolset(preset)} & NEW_TOOLS, preset)

    def test_default_server_rejects_them_and_opt_in_lists_them(self) -> None:
        with patch.dict(os.environ):
            os.environ.pop("TESTLINK_MCP_TOOLSET", None)
            for name in NEW_TOOLS:
                response = handle_request(
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {}}}
                )
                self.assertEqual(-32602, response["error"]["code"])
        tools = tools_for_toolset("manual-qa,worktime,release-verify")
        self.assertLessEqual(NEW_TOOLS, {tool["name"] for tool in tools})
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] for tool in tools if tool["name"] in NEW_TOOLS))


if __name__ == "__main__":
    unittest.main()
