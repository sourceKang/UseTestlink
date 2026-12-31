from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from testlink_mcp import api
from testlink_mcp.tools import SUBMIT_OTHER_TASK_TOOL, TOOLSETS, tools_for_toolset


API_KEY = "testlink-secret"
DAY = "2026-01-05"
NEXT_DAY = "2026-01-06"


def row(task_id, **overrides):
    return {
        "id": task_id, "user_id": 9, "task_type": 1, "testplan_id": 200, "submit_date": DAY, "title": "Review plan",
        "working_time": 2, "details": "", "region": "", "rm_id": 0, "rm_linked": 0, **overrides,
    }


class FakeTestLink:
    """In-memory Other Tasks endpoint plus the XML-RPC lookups the tool uses."""

    def __init__(self, rows=()):
        self.rows = [dict(item) for item in rows]
        self.posts = []
        self.error = None
        self.store_on_error = False
        self.answer = {"ok": True}
        self.stored_overrides = {}

    def open(self, request, timeout):
        if request.get_method() == "GET":
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)
            (start,), (end,) = query["start_date"], query["end_date"]
            rows = [item for item in self.rows if start <= item["submit_date"] <= end]
            return io.BytesIO(json.dumps({"ok": True, "tasks": rows}).encode("utf-8"))
        body = json.loads(request.data.decode("utf-8"))
        self.posts.append(body)
        if self.error is None or self.store_on_error:
            self.store(body)
        if self.error is not None:
            raise self.error
        return io.BytesIO(json.dumps(self.answer).encode("utf-8"))

    def store(self, body):
        if "id" in body:
            next(item for item in self.rows if item["id"] == body["id"]).update({**body, **self.stored_overrides})
        else:
            self.rows.append({**row(900 + len(self.rows), title="", testplan_id=0), **body, **self.stored_overrides})

    def get_projects(self):
        return [{"id": "100", "name": "DemoProject"}]

    def get_project_test_plans(self, project_id):
        return [{"id": "200", "name": "Demo Plan"}, {"id": "201", "name": "Other Plan"}]


def http_error(code, message="rejected"):
    body = json.dumps({"ok": False, "error": message}).encode()
    return urllib.error.HTTPError("https://testlink.example.com/x.php", code, "error", {}, io.BytesIO(body))


def gateway_error():
    return urllib.error.HTTPError("https://testlink.example.com/x.php", 502, "error", {}, io.BytesIO(b"<html>Bad Gateway"))


class WorktimeTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.audit_dir = Path(folder.name)

    def call(self, server, **overrides):
        arguments = {
            "operation_id": "hours-1", "environment": "sandbox", "submit_date": DAY, "audit_dir": str(self.audit_dir),
        }
        if "task_id" not in overrides:
            arguments.update(task_type=1, working_time=1.5, project="DemoProject", plan="Demo Plan", title="Write report")
        arguments.update(overrides)
        arguments = {name: value for name, value in arguments.items() if value is not None}
        settings = SimpleNamespace(url="http://testlink.example.com/testlink", devkey=API_KEY, timeout=60)
        environment = {
            "TESTLINK_DEVKEY": API_KEY, "TESTLINK_WEB_BASE_URL": "", "TESTLINK_OTHER_TASKS_ENDPOINT": "tasks.php",
        }
        with (
            patch.dict(os.environ, environment),
            patch("testlink_mcp.work_api.load_runtime",
                  return_value=SimpleNamespace(environment="sandbox", settings=settings)),
            patch("testlink_mcp.work_api._opener", server),
            patch("testlink_mcp.worktime.write_client", return_value=server),
        ):
            result = api.call_tool("testlink_submit_other_task", arguments)
        self.assertNotIn(API_KEY, str(result))
        return result

    def preview(self, server, **overrides):
        result = self.call(server, **overrides)
        self.assertTrue(result["ok"], result)
        return result["result"]

    def write(self, server, digest=None, **overrides):
        digest = digest or self.preview(server, **overrides)["preview_digest"]
        return self.call(server, write=True, preview_digest=digest, **overrides)

    def assert_error(self, result, code):
        self.assertFalse(result["ok"], result)
        self.assertEqual(code, result["error"]["error"]["code"], result)

    def audits(self):
        return [json.loads(path.read_text(encoding="utf-8")) for path in self.audit_dir.glob("*.json")]

    def test_preview_shows_the_day_and_writes_nothing(self) -> None:
        server = FakeTestLink([row(1)])
        outcome = self.preview(server, details="第一章", rm_id=123)
        self.assertEqual("preview", outcome["mode"])
        self.assertEqual("create", outcome["operation"])
        self.assertEqual({DAY: {"now": 2, "after": 3.5}}, outcome["day_total_hours"])
        self.assertEqual(
            [{"id": 1, "task_type": 1, "testplan_id": 200, "title": "Review plan", "working_time": 2}],
            outcome["existing_entries_that_day"],
        )
        self.assertEqual("Demo Plan", outcome["target"]["plan"]["name"])
        self.assertIn("e-mails", " ".join(outcome["side_effects"]))
        self.assertEqual(
            {"task_type": 1, "submit_date": DAY, "working_time": 1.5, "title": "Write report", "details": "第一章",
             "rm_id": 123, "testplan_id": 200},
            outcome["request"],
        )
        self.assertEqual([], server.posts)
        self.assertEqual([], self.audits())

    def test_confirmed_write_is_sent_once_and_read_back(self) -> None:
        server = FakeTestLink([row(1)])
        result = self.write(server, details="Tom &amp; Ann\r\nline 2")
        self.assertTrue(result["ok"], result)
        self.assertEqual("verified", result["result"]["verification_status"])
        self.assertEqual({DAY: 3.5}, result["result"]["day_total_hours"])
        self.assertEqual({"id": 901, "submit_date": DAY}, result["result"]["task"])
        self.assertEqual(1, len(server.posts))
        self.assertFalse({"rm_linked", "user_id", "id"} & set(server.posts[0]))
        audit = self.audits()
        self.assertEqual(["success"], [item["status"] for item in audit])
        self.assertEqual("Write report", audit[0]["task"]["title"])
        self.assertNotIn(API_KEY, str(audit))

    def test_repeating_a_finished_operation_does_not_write_again(self) -> None:
        server = FakeTestLink()
        digest = self.preview(server)["preview_digest"]
        self.assertTrue(self.write(server, digest)["ok"])
        again = self.write(server, digest)
        self.assertEqual("skipped-resume", again["result"]["status"])
        self.assert_error(self.write(server, "0" * 64), "OTHER_TASK_OPERATION_REUSED")
        self.assertEqual(1, len(server.posts))

    def test_only_true_with_the_reviewed_digest_writes(self) -> None:
        server = FakeTestLink()
        digest = self.preview(server)["preview_digest"]
        for overrides in (
            {"preview_digest": None}, {"working_time": 2}, {"title": "Other"}, {"plan": "Other Plan"},
            {"task_type": 2, "project": None, "plan": None, "title": None}, {"operation_id": "hours-2"},
        ):
            with self.subTest(overrides=overrides):
                arguments = {"write": True, "preview_digest": digest, **overrides}
                self.assertFalse(self.call(server, **arguments)["ok"])
        self.assertEqual("preview", self.call(server, write="true", preview_digest=digest)["result"]["mode"])
        self.assertEqual([], server.posts)

    def test_new_duplicate_after_the_preview_needs_another_review(self) -> None:
        server = FakeTestLink()
        digest = self.preview(server)["preview_digest"]
        server.rows.append(row(5))
        unrelated = self.call(server)["result"]
        self.assertEqual(digest, unrelated["preview_digest"])
        server.rows.append(row(6, title="Write report"))
        self.assertFalse(self.write(server, digest)["ok"])
        self.assertEqual([], server.posts)
        reviewed = self.preview(server)
        self.assertEqual([6], [item["id"] for item in reviewed["possible_duplicates"]])
        self.assertEqual(1, len(reviewed["warnings"]))
        self.assertTrue(self.write(server, reviewed["preview_digest"])["ok"])

    def test_ambiguous_failures_block_every_later_write_of_the_operation(self) -> None:
        cases = {
            "HTTP 500": {"error": http_error(500), "store_on_error": True},
            "gateway": {"error": gateway_error()},
            "timeout": {"error": TimeoutError("timed out"), "store_on_error": True},
            "not confirmed": {"answer": {"ok": False}},
        }
        for index, (name, settings) in enumerate(cases.items()):
            with self.subTest(name):
                server = FakeTestLink()
                for key, value in settings.items():
                    setattr(server, key, value)
                operation = {"operation_id": f"ambiguous-{index}"}
                digest = self.preview(server, **operation)["preview_digest"]
                self.assert_error(self.write(server, digest, **operation), "OTHER_TASK_INDETERMINATE")
                server.error, server.answer = None, {"ok": True}
                self.assert_error(self.write(server, digest, **operation), "OTHER_TASK_INDETERMINATE")
                self.assertEqual(1, len(server.posts))

    def test_an_interrupted_write_is_also_blocked(self) -> None:
        server = FakeTestLink()
        server.error = KeyboardInterrupt()
        digest = self.preview(server)["preview_digest"]
        with self.assertRaises(KeyboardInterrupt):
            self.write(server, digest)
        server.error = None
        self.assert_error(self.write(server, digest), "OTHER_TASK_INDETERMINATE")
        self.assertEqual(["started"], [item["status"] for item in self.audits()])

    def test_a_documented_rejection_can_be_retried(self) -> None:
        server = FakeTestLink()
        digest = self.preview(server)["preview_digest"]
        for code in (403, 502):
            server.error = http_error(code, "no right on this plan")
            result = self.write(server, digest)
            self.assert_error(result, f"HTTP_{code}")
            self.assertIn("no right on this plan", result["error"]["error"]["message"])
        server.error = None
        self.assertTrue(self.write(server, digest)["ok"])

    def test_readback_mismatch_is_not_reported_as_success(self) -> None:
        for index, overrides in enumerate(({"working_time": 1}, {"rm_linked": 1}, {"submit_date": "2026-01-06"})):
            with self.subTest(overrides=overrides):
                server = FakeTestLink()
                server.stored_overrides = overrides
                self.assert_error(
                    self.write(server, operation_id=f"mismatch-{index}"), "OTHER_TASK_READBACK_MISMATCH"
                )
        self.assertEqual({"verification_failed"}, {item["status"] for item in self.audits()})

    def test_nothing_is_sent_when_the_audit_cannot_be_written(self) -> None:
        server = FakeTestLink()
        blocker = self.audit_dir / "file"
        blocker.write_text("x", encoding="utf-8")
        self.assertFalse(self.write(server, audit_dir=str(blocker / "audit"))["ok"])
        self.assertEqual([], server.posts)

    def test_correction_sends_only_the_changed_fields(self) -> None:
        server = FakeTestLink([row(7, details="old"), row(8, title="Other", working_time=3)])
        outcome = self.preview(server, task_id=7, working_time=2.5, title="Review plan")
        self.assertEqual("correct", outcome["operation"])
        self.assertEqual({"id": 7, "working_time": 2.5}, outcome["request"])
        self.assertEqual({DAY: {"now": 5, "after": 5.5}}, outcome["day_total_hours"])
        self.assertEqual({"id": 7, "title": "Review plan", "working_time": 2}, outcome["current"])
        result = self.write(server, outcome["preview_digest"], task_id=7, working_time=2.5, title="Review plan")
        self.assertTrue(result["ok"], result)
        self.assertEqual("old", server.rows[0]["details"])
        self.assertEqual([{"id": 7, "working_time": 2.5}], server.posts)

    def test_correction_detects_changes_before_and_after_the_write(self) -> None:
        server = FakeTestLink([row(7)])
        digest = self.preview(server, task_id=7, working_time=3)["preview_digest"]
        server.rows[0]["details"] = "edited on the page"
        self.assertFalse(self.write(server, digest, task_id=7, working_time=3)["ok"])
        self.assertEqual([], server.posts)
        server.stored_overrides = {"details": ""}
        self.assert_error(self.write(server, task_id=7, working_time=3), "OTHER_TASK_READBACK_MISMATCH")

    def test_correction_refuses_linked_missing_and_unsupported_changes(self) -> None:
        server = FakeTestLink([row(7), row(8, rm_linked=1), row(9, task_type=2, testplan_id=0, title="")])
        self.assert_error(self.call(server, task_id=8, working_time=3), "LINKED_TASK_UNSUPPORTED")
        self.assert_error(self.call(server, task_id=99, working_time=3), "TASK_NOT_FOUND")
        for overrides in (
            {"task_type": 3}, {"task_type": 5}, {"task_type": 2}, {"task_type": 1}, {"plan": "Other Plan"},
            {"project": "DemoProject"}, {"project": "DemoProject", "plan": "Missing"},
            {"project": "DemoProject", "plan": "Demo Plan"}, {"new_submit_date": DAY},
            {"new_submit_date": "2026-02-30"}, {}, {"working_time": 2},
        ):
            with self.subTest(overrides=overrides):
                self.assert_error(self.call(server, task_id=7, **overrides), "INVALID_ARGUMENT")
        for overrides in (
            {"title": "Holiday"}, {"project": "DemoProject", "plan": "Demo Plan"},
            {"task_type": 1, "title": "Work", "project": "DemoProject", "plan": "Demo Plan"},
        ):
            with self.subTest(off=overrides):
                self.assert_error(self.call(server, task_id=9, **overrides), "INVALID_ARGUMENT")
        self.assertEqual([], server.posts)

    def test_correction_changes_type_and_plan(self) -> None:
        server = FakeTestLink([row(7), row(8, task_type=3, testplan_id=201, title="PRJ-1")])
        change = {"task_id": 7, "task_type": 3, "title": "PRJ-1", "project": "DemoProject", "plan": "Other Plan"}
        outcome = self.preview(server, **change)
        self.assertEqual({"id": 7, "task_type": 3, "title": "PRJ-1", "testplan_id": 201}, outcome["request"])
        self.assertEqual("Auto Scripting", outcome["task_type_name"])
        self.assertEqual("Other Plan", outcome["target"]["plan"]["name"])
        self.assertEqual({"id": 7, "title": "Review plan", "task_type": 1, "testplan_id": 200}, outcome["current"])
        self.assertEqual([8], [item["id"] for item in outcome["possible_duplicates"]])
        self.assertEqual(1, len(outcome["warnings"]))
        self.assertTrue(self.write(server, outcome["preview_digest"], **change)["ok"])
        # Back to Task needs no new title.
        self.assertTrue(self.write(server, operation_id="hours-2", task_id=8, task_type=1)["ok"])
        self.assertEqual([outcome["request"], {"id": 8, "task_type": 1}], server.posts)

    def test_correction_moves_an_entry_to_another_date(self) -> None:
        server = FakeTestLink([row(7), row(8, working_time=3), row(9, submit_date=NEXT_DAY)])
        change = {"task_id": 7, "new_submit_date": NEXT_DAY, "working_time": 4}
        outcome = self.preview(server, **change)
        self.assertEqual({"id": 7, "submit_date": NEXT_DAY, "working_time": 4}, outcome["request"])
        self.assertEqual({DAY: {"now": 5, "after": 3}, NEXT_DAY: {"now": 2, "after": 6}}, outcome["day_total_hours"])
        self.assertEqual([9], [item["id"] for item in outcome["existing_entries_on_new_date"]])
        self.assertEqual([9], [item["id"] for item in outcome["possible_duplicates"]])
        result = self.write(server, outcome["preview_digest"], **change)
        self.assertTrue(result["ok"], result)
        self.assertEqual({"id": 7, "submit_date": NEXT_DAY}, result["result"]["task"])
        self.assertEqual({DAY: 3, NEXT_DAY: 6}, result["result"]["day_total_hours"])
        self.assertEqual([outcome["request"]], server.posts)
        again = self.write(server, outcome["preview_digest"], **change)
        self.assertEqual("skipped-resume", again["result"]["status"])
        self.assertEqual(1, len(server.posts))

    def test_move_is_refused_or_reported_when_it_does_not_fit(self) -> None:
        full = FakeTestLink([row(7), row(9, submit_date=NEXT_DAY, working_time=23)])
        self.assert_error(self.call(full, task_id=7, new_submit_date=NEXT_DAY), "INVALID_ARGUMENT")
        self.assert_error(self.call(full, new_submit_date=NEXT_DAY), "INVALID_ARGUMENT")
        self.assertEqual([], full.posts)
        ignored = FakeTestLink([row(7)])
        ignored.stored_overrides = {"submit_date": DAY}
        result = self.write(ignored, operation_id="move-1", task_id=7, new_submit_date=NEXT_DAY)
        self.assert_error(result, "OTHER_TASK_READBACK_MISMATCH")
        self.assertIn(f"{DAY} and {NEXT_DAY}", result["error"]["error"]["message"])
        copied = FakeTestLink([row(7)])
        copied.store = lambda body: copied.rows.append({**copied.rows[0], **body})
        self.assert_error(
            self.write(copied, operation_id="move-2", task_id=7, new_submit_date=NEXT_DAY), "OTHER_TASK_READBACK_MISMATCH"
        )

    def test_off_needs_no_plan_and_case_types_need_case_ids(self) -> None:
        server = FakeTestLink()
        off = {"task_type": 2, "project": None, "plan": None, "title": None, "working_time": 8}
        self.assertEqual({"task_type": 2, "submit_date": DAY, "working_time": 8}, self.preview(server, **off)["request"])
        self.assertTrue(self.write(server, **off)["ok"])
        self.assertEqual("PRJ-1, PRJ-2", self.preview(server, task_type=3, title="PRJ-1, PRJ-2")["request"]["title"])

    def test_invalid_input_is_refused(self) -> None:
        server = FakeTestLink([row(1, working_time=20)])
        cases = [
            {"task_type": None}, {"task_type": 5}, {"task_type": True}, {"working_time": None}, {"working_time": 0},
            {"working_time": 24.5}, {"working_time": True}, {"working_time": "2"}, {"working_time": float("nan")},
            {"working_time": 1.234}, {"working_time": 5}, {"title": None}, {"title": " "}, {"title": "x" * 256},
            {"title": "a\nb"}, {"title": "done \U0001F600"}, {"details": "\U0001F600"}, {"rm_id": 0},
            {"project": None}, {"plan": "Missing"}, {"task_type": 3}, {"task_type": 2}, {"submit_date": "2026-02-30"},
            {"operation_id": "a*b"}, {"operation_id": "../x"}, {"task_id": 0},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                self.assert_error(self.call(server, **overrides), "INVALID_ARGUMENT")
        for overrides in ({"rm_linked": 1}, {"user_id": 5}, {"environment": "corp"}):
            with self.subTest(overrides=overrides):
                self.assertFalse(self.call(server, **overrides)["ok"])
        self.assertEqual([], server.posts)

    def test_only_worktime_or_all_exposes_the_tool(self) -> None:
        name = "testlink_submit_other_task"
        self.assertEqual({"worktime", "all"}, {key for key, tools in TOOLSETS.items() if name in tools})
        self.assertIn(name, {tool["name"] for tool in tools_for_toolset("worktime")})
        self.assertFalse(SUBMIT_OTHER_TASK_TOOL["annotations"]["readOnlyHint"])
        self.assertFalse({"rm_linked", "user_id"} & set(SUBMIT_OTHER_TASK_TOOL["inputSchema"]["properties"]))


if __name__ == "__main__":
    unittest.main()
