from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from testlink_mcp import api
from testlink_mcp.tools import SUBMIT_RELEASE_NOTE_RESULT_TOOL, TOOLSETS, tools_for_toolset


API_KEY = "testlink-secret"
ISSUE_STATUS = {"p": "Closed", "x": "Closed", "a": "Pending", "f": "Assigned"}


def note(note_id=1, *, last=None, **overrides):
    return {
        "id": note_id, "testplan_id": 5, "build_id": 7, "build_name": "b1", "platform_id": 3, "note_type": "f",
        "title": "Fix a crash", "details": "d" * 5000, "content_type": "r", "content_id": "123",
        "relate_tc": "PRJ-1,PRJ-2", "last_result": last, **overrides,
    }


def result(status="f", execution_id=50, notes="old"):
    return {"execution_id": execution_id, "status": status, "execution_duration": 5, "notes": notes}


class FakeTestLink:
    def __init__(self, *notes):
        self.notes = [dict(item) for item in notes] or [note()]
        self.posts = []
        self.error = None
        self.answer = {}
        self.stored = {}

    def open(self, request, timeout):
        if request.get_method() == "GET":
            return io.BytesIO(json.dumps({"ok": True, "release_notes": self.notes}).encode("utf-8"))
        body = json.loads(request.data.decode("utf-8"))
        self.posts.append(body)
        if self.error is not None:
            raise self.error
        row = next(item for item in self.notes if item["id"] == body["id"])
        old = row["last_result"] or {}
        row["last_result"] = {
            "execution_id": 99, "status": body.get("status", old.get("status", "")),
            "execution_duration": body.get("execution_duration", old.get("execution_duration", 0)),
            "notes": body.get("notes", ""), **self.stored,
        }
        answer = {
            "ok": True, "execution_id": 99, "release_note_id": body["id"], "last_result": row["last_result"],
            "issue_status": ISSUE_STATUS.get(body.get("status"), "Released"), **self.answer,
        }
        return io.BytesIO(json.dumps(answer).encode("utf-8"))


def http_error(code):
    body = json.dumps({"ok": False, "error": "issue is not released"}).encode()
    return urllib.error.HTTPError("https://testlink.example.com/x.php", code, "error", {}, io.BytesIO(body))


def gateway_error():
    return urllib.error.HTTPError("https://testlink.example.com/x.php", 502, "error", {}, io.BytesIO(b"<html>Bad Gateway"))


class ReleaseVerifyTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.audit_dir = Path(folder.name)

    def call(self, server, **overrides):
        arguments = {
            "operation_id": "verify-1", "environment": "sandbox", "release_note_id": 1, "status": "p",
            "execution_duration": 30, "notes": "驗證通過", "audit_dir": str(self.audit_dir), **overrides,
        }
        arguments = {name: value for name, value in arguments.items() if value is not None}
        settings = SimpleNamespace(url="https://testlink.example.com/testlink", devkey=API_KEY, timeout=60)
        environment = {
            "TESTLINK_DEVKEY": API_KEY, "TESTLINK_WEB_BASE_URL": "", "TESTLINK_RELEASE_NOTE_ENDPOINT": "notes.php",
        }
        with (
            patch.dict(os.environ, environment),
            patch("testlink_mcp.work_api.load_runtime",
                  return_value=SimpleNamespace(environment="sandbox", settings=settings)),
            patch("testlink_mcp.work_api._opener", server),
        ):
            outcome = api.call_tool("testlink_submit_release_note_result", arguments)
        self.assertNotIn(API_KEY, str(outcome))
        return outcome

    def preview(self, server, **overrides):
        outcome = self.call(server, **overrides)
        self.assertTrue(outcome["ok"], outcome)
        return outcome["result"]

    def write(self, server, digest=None, **overrides):
        digest = digest or self.preview(server, **overrides)["preview_digest"]
        return self.call(server, write=True, preview_digest=digest, **overrides)

    def assert_error(self, outcome, code):
        self.assertFalse(outcome["ok"], outcome)
        self.assertEqual(code, outcome["error"]["error"]["code"], outcome)

    def audits(self):
        return [json.loads(path.read_text(encoding="utf-8")) for path in self.audit_dir.glob("*.json")]

    def test_preview_states_every_effect_and_writes_nothing(self) -> None:
        server = FakeTestLink()
        for status, effect in (("p", "closed"), ("f", "returned"), ("a", "set to Pending"), ("x", "closed")):
            with self.subTest(status=status):
                outcome = self.preview(server, status=status)
                self.assertEqual("preview", outcome["mode"])
                self.assertEqual({"id": "123", "effect": effect}, outcome["issue"])
                effects = " ".join(outcome["side_effects"])
                self.assertIn(f"Issue 123 will be {effect}.", effects)
                self.assertIn("PRJ-1,PRJ-2", effects)
                self.assertIn("e-mails", effects)
                self.assertIn("redmine_get_issue", outcome["pre_write_checks"][0])
                self.assertIn("409", outcome["pre_write_checks"][1])
                self.assertEqual(1 if status == "x" else 0, len(outcome["warnings"]))
        self.assertNotIn("details", outcome["release_note"])
        self.assertEqual(5000, outcome["release_note"]["details_chars"])
        self.assertEqual([], server.posts)
        self.assertEqual([], self.audits())

    def test_existing_result_is_pointed_out(self) -> None:
        warnings = self.preview(FakeTestLink(note(last=result("f"))))["warnings"]
        self.assertEqual(1, len(warnings))
        self.assertIn("Fail", warnings[0])

    def test_each_confirmed_status_is_sent_once_and_verified(self) -> None:
        for status in "pfax":
            with self.subTest(status=status):
                server = FakeTestLink(note(last=result("f")), note(2))
                outcome = self.write(server, status=status, operation_id=f"verify-{status}")
                self.assertTrue(outcome["ok"], outcome)
                self.assertEqual("verified", outcome["result"]["verification_status"])
                self.assertEqual(
                    {"id": "123", "status": ISSUE_STATUS[status], "outcome": "as-expected"}, outcome["result"]["issue"]
                )
                self.assertEqual(
                    [{"id": 1, "status": status, "execution_duration": 30, "notes": "驗證通過"}], server.posts
                )
                self.assertIsNone(server.notes[1]["last_result"])
        self.assertEqual({"success"}, {item["status"] for item in self.audits()})
        self.assertNotIn(API_KEY, str(self.audits()))
        self.assertNotIn("d" * 100, str(self.audits()))

    def test_unexpected_issue_status_is_never_success(self) -> None:
        cases = [("p", "Released"), ("p", ""), ("p", None), ("x", "Assigned"), ("a", "Closed"), ("f", "Closed"),
                 ("f", "Released"), ("f", "")]
        for index, (status, issue_status) in enumerate(cases):
            with self.subTest(status=status, issue_status=issue_status):
                server = FakeTestLink()
                server.answer = {"issue_status": issue_status}
                operation = {"operation_id": f"issue-{index}", "status": status}
                digest = self.preview(server, **operation)["preview_digest"]
                self.assert_error(self.write(server, digest, **operation), "RELEASE_NOTE_ISSUE_MISMATCH")
                self.assert_error(self.write(server, digest, **operation), "RELEASE_NOTE_INDETERMINATE")
                self.assertEqual(1, len(server.posts))

    def test_result_that_does_not_read_back_is_never_success(self) -> None:
        cases = [{"stored": {"status": "f"}}, {"stored": {"execution_duration": 3}}, {"stored": {"notes": "other"}},
                 {"stored": {"execution_id": 98}}, {"answer": {"release_note_id": 2}}]
        for index, settings in enumerate(cases):
            with self.subTest(settings=settings):
                server = FakeTestLink()
                for key, value in settings.items():
                    setattr(server, key, value)
                self.assert_error(self.write(server, operation_id=f"stored-{index}"), "RELEASE_NOTE_READBACK_MISMATCH")
        stale = FakeTestLink(note(last=result("p", execution_id=99)))
        self.assert_error(self.write(stale, operation_id="stale"), "RELEASE_NOTE_READBACK_MISMATCH")

    def test_repeating_a_finished_operation_does_not_write_again(self) -> None:
        server = FakeTestLink()
        digest = self.preview(server)["preview_digest"]
        self.assertTrue(self.write(server, digest)["ok"])
        self.assertEqual("skipped-resume", self.write(server, digest)["result"]["status"])
        self.assert_error(self.write(server, "0" * 64), "RELEASE_NOTE_OPERATION_REUSED")
        self.assertEqual(1, len(server.posts))

    def test_only_true_with_the_reviewed_digest_writes(self) -> None:
        server = FakeTestLink(note(), note(2))
        digest = self.preview(server)["preview_digest"]
        for overrides in (
            {"preview_digest": None}, {"status": "x"}, {"notes": "other"}, {"execution_duration": 31},
            {"release_note_id": 2}, {"operation_id": "verify-2"},
        ):
            with self.subTest(overrides=overrides):
                self.assertFalse(self.call(server, **{"write": True, "preview_digest": digest, **overrides})["ok"])
        self.assertEqual("preview", self.call(server, write="true", preview_digest=digest)["result"]["mode"])
        for change in ({"last_result": result("p")}, {"details": "changed"}, {"content_id": "124"}):
            with self.subTest(change=change):
                server.notes[0] = {**note(), **change}
                self.assertFalse(self.write(server, digest)["ok"])
        self.assertEqual([], server.posts)

    def test_ambiguous_failure_blocks_and_documented_rejection_can_be_retried(self) -> None:
        for index, error in enumerate((http_error(500), gateway_error(), TimeoutError("timed out"))):
            server = FakeTestLink()
            server.error = error
            operation = {"operation_id": f"ambiguous-{index}"}
            digest = self.preview(server, **operation)["preview_digest"]
            self.assert_error(self.write(server, digest, **operation), "RELEASE_NOTE_INDETERMINATE")
            server.error = None
            self.assert_error(self.write(server, digest, **operation), "RELEASE_NOTE_INDETERMINATE")
            self.assertEqual(1, len(server.posts))
        server = FakeTestLink()
        digest = self.preview(server)["preview_digest"]
        for code in (409, 502):
            server.error = http_error(code)
            rejected = self.write(server, digest)
            self.assert_error(rejected, f"HTTP_{code}")
            self.assertIn("not released", rejected["error"]["error"]["message"])
        server.error = None
        self.assertTrue(self.write(server, digest)["ok"])

    def test_notes_only_update_keeps_the_verdict_and_the_issue(self) -> None:
        only_notes = {"status": None, "execution_duration": None}
        for index, item in enumerate((note(note_type="r"), note(last=result("p")))):
            server = FakeTestLink(item)
            outcome = self.preview(server, operation_id=f"notes-{index}", **only_notes)
            self.assertEqual("notes only", outcome["status_name"])
            self.assertIsNone(outcome["issue"]["effect"])
            self.assertNotIn("will be", " ".join(outcome["side_effects"]))
            self.assertIn("also for notes only", " ".join(outcome["side_effects"]))
            self.assertEqual(1, len(outcome["pre_write_checks"]))
            done = self.write(server, operation_id=f"notes-{index}", **only_notes)
            self.assertTrue(done["ok"], done)
            self.assertEqual("not-changed-by-notes", done["result"]["issue"]["outcome"])
            self.assertEqual([{"id": 1, "notes": "驗證通過"}], server.posts)
        server = FakeTestLink()
        server.stored = {"status": "p"}
        self.assert_error(self.write(server, operation_id="verdict", **only_notes), "RELEASE_NOTE_READBACK_MISMATCH")

    def test_note_without_an_issue_is_verified_by_its_result_only(self) -> None:
        server = FakeTestLink(note(content_type="n", content_id="", relate_tc=""))
        server.answer = {"issue_status": None}
        outcome = self.preview(server)
        self.assertEqual({"id": None, "effect": None}, outcome["issue"])
        self.assertEqual([], outcome["pre_write_checks"])
        self.assertEqual("no-linked-issue", self.write(server)["result"]["issue"]["outcome"])

    def test_invalid_input_is_refused(self) -> None:
        cases = [
            {"status": "b"}, {"status": "P"}, {"status": ["p"]}, {"execution_duration": None}, {"execution_duration": 0},
            {"execution_duration": 1.5}, {"execution_duration": True}, {"notes": "\U0001F600"}, {"notes": 1},
            {"status": None}, {"status": None, "execution_duration": None, "notes": " "}, {"release_note_id": 0},
            {"release_note_id": [1, 2]}, {"build_id": 0}, {"operation_id": "a*b"},
        ]
        server = FakeTestLink()
        for overrides in cases:
            with self.subTest(overrides=overrides):
                self.assert_error(self.call(server, **overrides), "INVALID_ARGUMENT")
        self.assert_error(self.call(FakeTestLink(note(note_type="r"))), "INVALID_ARGUMENT")
        self.assert_error(self.call(FakeTestLink(note(note_type="n")), status="a"), "INVALID_ARGUMENT")
        self.assert_error(self.call(server, release_note_id=404), "RELEASE_NOTE_NOT_FOUND")
        for overrides in ({"step": "x"}, {"environment": "corp"}):
            self.assertFalse(self.call(server, **overrides)["ok"])
        self.assertEqual([], server.posts)

    def test_only_release_verify_or_all_exposes_the_tool(self) -> None:
        name = "testlink_submit_release_note_result"
        self.assertEqual({"release-verify", "all"}, {key for key, tools in TOOLSETS.items() if name in tools})
        self.assertNotIn(name, {tool["name"] for tool in tools_for_toolset("worktime")})
        self.assertFalse(SUBMIT_RELEASE_NOTE_RESULT_TOOL["annotations"]["readOnlyHint"])
        self.assertTrue(SUBMIT_RELEASE_NOTE_RESULT_TOOL["annotations"]["destructiveHint"])


if __name__ == "__main__":
    unittest.main()
