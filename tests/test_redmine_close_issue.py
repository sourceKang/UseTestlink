from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from redmine_mcp import api, tools
from redmine_mcp.client import RedmineClient
from redmine_mcp.config import RedmineSettings
from redmine_mcp.errors import RedmineMcpError


STATUSES = [
    {"id": 1, "name": "New", "is_closed": False},
    {"id": 3, "name": "Resolved", "is_closed": False},
    {"id": 5, "name": "Closed", "is_closed": True},
    {"id": 6, "name": "Rejected", "is_closed": True},
    {"id": 7, "name": "Released", "is_closed": False},
]


class FakeCloseClient:
    def __init__(self) -> None:
        self.issue = {
            "id": 88,
            "subject": "[RestApi] sshPort accepts fractional values",
            "description": "Steps...",
            "status": {"id": 7, "name": "Released"},
            "tracker": {"id": 1, "name": "Bug"},
            "priority": {"id": 4, "name": "L2"},
            "project": {"id": 738, "name": "EMS"},
            "assigned_to": {"id": 37, "name": "QA"},
            "fixed_version": None,
            "category": None,
        }
        self.closes: list[tuple[str, int, str | None]] = []
        self.reads = 0
        self.fail_close = False
        self.ignore_close = False

    def issue_url(self, issue_id):
        return f"https://redmine.example.com/issues/{issue_id}"

    def get_issue_statuses(self):
        return json.loads(json.dumps(STATUSES))

    def get_issue(self, issue_id, *, include=None):
        self.reads += 1
        return json.loads(json.dumps(self.issue))

    def close_issue(self, issue_id, status_id, notes=None):
        self.closes.append((str(issue_id), status_id, notes))
        if self.fail_close:
            raise RedmineMcpError("Redmine HTTP 422: invalid", code="HTTP_422")
        if not self.ignore_close:
            name = next(item["name"] for item in STATUSES if item["id"] == status_id)
            self.issue["status"] = {"id": status_id, "name": name}
        return {}


def settings() -> RedmineSettings:
    return RedmineSettings(
        url="https://redmine.example.com",
        api_key="redmine-secret",
        environment="sandbox",
        project_id="ems",
        template_file="",
    )


def args(**overrides):
    values = {
        "operation_id": "operation-close-1",
        "environment": "sandbox",
        "issue_id": "88",
        "status_id": "5",
        "notes": "Verified on b21, closing.",
    }
    values.update(overrides)
    return values


class RedmineCloseIssueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = FakeCloseClient()
        self.tmpdir = TemporaryDirectory()
        self.patcher = patch("redmine_mcp.api._runtime", return_value=(settings(), self.client))
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmpdir.cleanup()

    def audits(self) -> list[dict]:
        return [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(Path(self.tmpdir.name).glob("*.json"))
        ]

    def preview(self, **overrides) -> dict:
        result = api.redmine_close_issue(**args(**overrides))
        self.assertTrue(result["ok"], result)
        return result["result"]

    def write(self, digest: str, **overrides) -> dict:
        return api.redmine_close_issue(
            **args(**overrides), write=True, preview_digest=digest, audit_dir=self.tmpdir.name
        )

    def test_preview_shows_status_change_and_never_writes(self) -> None:
        preview = self.preview()

        self.assertEqual("preview", preview["mode"])
        self.assertEqual("close-issue", preview["action"])
        self.assertTrue(preview["planned_write"])
        self.assertEqual("Released", preview["status_change"]["from"]["name"])
        self.assertEqual({"id": 5, "name": "Closed", "is_closed": True}, preview["status_change"]["to"])
        self.assertEqual(["status_id", "notes"], preview["write_fields"])
        self.assertEqual([], self.client.closes)
        self.assertEqual([], self.audits())

    def test_preview_is_the_default_of_the_tool_call(self) -> None:
        result = api.call_tool("redmine_close_issue", args())

        self.assertEqual("preview", result["result"]["mode"])
        self.assertEqual([], self.client.closes)

    def test_digest_binds_issue_status_target_and_notes(self) -> None:
        base = self.preview()["preview_digest"]
        other_target = self.preview(status_id="6")["preview_digest"]
        other_notes = self.preview(notes="Different note")["preview_digest"]
        other_issue = self.preview(issue_id="89")["preview_digest"]
        self.client.issue["status"] = {"id": 3, "name": "Resolved"}
        other_current = self.preview()["preview_digest"]

        self.assertEqual(5, len({base, other_target, other_notes, other_issue, other_current}))

    def test_confirmed_write_sends_status_and_note_reads_back_and_audits(self) -> None:
        digest = self.preview()["preview_digest"]
        result = self.write(digest)

        self.assertTrue(result["ok"], result)
        body = result["result"]
        self.assertEqual("closed", body["status"])
        self.assertEqual([("88", 5, "Verified on b21, closing.")], self.client.closes)
        self.assertTrue(body["verification"]["verified"])
        self.assertTrue(body["verification"]["other_fields_unchanged"])
        audit = self.audits()[0]
        self.assertEqual("closed", audit["status"])
        self.assertEqual("close-issue", audit["action"])
        self.assertEqual(7, audit["previous_status"]["id"])
        self.assertEqual(5, audit["target_status"]["id"])
        self.assertEqual(digest, audit["preview_digest"])
        self.assertNotIn("redmine-secret", json.dumps(self.audits()))

    def test_close_without_note_sends_status_only(self) -> None:
        preview = self.preview(notes=None)
        self.assertEqual(["status_id"], preview["write_fields"])

        result = self.write(preview["preview_digest"], notes=None)

        self.assertTrue(result["ok"], result)
        self.assertEqual([("88", 5, None)], self.client.closes)

    def test_wrong_or_missing_digest_is_rejected_without_write(self) -> None:
        self.preview()
        for digest in ("", "0" * 64):
            with self.subTest(digest=digest):
                result = self.write(digest)
                self.assertFalse(result["ok"])
                self.assertEqual("PREVIEW_DIGEST_MISMATCH", result["error"]["error"]["code"])
        self.assertEqual([], self.client.closes)

    def test_status_changed_after_preview_is_not_closed(self) -> None:
        digest = self.preview()["preview_digest"]
        # Still in allowed_from, but not the status the user reviewed.
        self.client.issue["status"] = {"id": 3, "name": "Resolved"}

        result = self.write(digest)

        self.assertFalse(result["ok"])
        self.assertEqual("PREVIEW_DIGEST_MISMATCH", result["error"]["error"]["code"])
        self.assertEqual([], self.client.closes)
        self.assertEqual("failed", self.audits()[0]["status"])

    def test_status_moved_out_of_allowed_from_after_preview_is_rejected(self) -> None:
        digest = self.preview()["preview_digest"]
        self.client.issue["status"] = {"id": 1, "name": "New"}

        result = self.write(digest)

        self.assertFalse(result["ok"])
        self.assertEqual("STATUS_NOT_ALLOWED", result["error"]["error"]["code"])
        self.assertEqual([], self.client.closes)
        self.assertEqual("failed", self.audits()[0]["status"])

    def test_current_status_outside_default_allowed_from_is_rejected(self) -> None:
        self.client.issue["status"] = {"id": 1, "name": "New"}

        result = api.redmine_close_issue(**args())

        self.assertFalse(result["ok"])
        error = result["error"]["error"]
        self.assertEqual("STATUS_NOT_ALLOWED", error["code"])
        self.assertIn("Resolved (3), Released (7)", error["message"])
        self.assertEqual([], self.client.closes)

    def test_explicit_allowed_from_widens_or_narrows_by_id_or_name(self) -> None:
        self.client.issue["status"] = {"id": 1, "name": "New"}
        widened = self.preview(allowed_from=["new", "3"])
        self.assertTrue(widened["planned_write"])
        self.assertEqual([1, 3], [item["id"] for item in widened["allowed_from"]])

        self.client.issue["status"] = {"id": 7, "name": "Released"}
        narrowed = api.redmine_close_issue(**args(allowed_from=["Resolved"]))
        self.assertEqual("STATUS_NOT_ALLOWED", narrowed["error"]["error"]["code"])

        unknown = api.redmine_close_issue(**args(allowed_from=["Verified"]))
        self.assertEqual("INVALID_ARGUMENT", unknown["error"]["error"]["code"])
        self.assertEqual([], self.client.closes)

    def test_default_allowed_from_and_digest_binding(self) -> None:
        preview = self.preview()
        self.assertEqual(
            [{"id": 3, "name": "Resolved", "is_closed": False}, {"id": 7, "name": "Released", "is_closed": False}],
            preview["allowed_from"],
        )
        widened = self.preview(allowed_from=["Resolved", "Released", "New"])
        self.assertNotEqual(preview["preview_digest"], widened["preview_digest"])

    def test_target_status_accepts_name(self) -> None:
        by_name = self.preview(status_id="closed")
        self.assertEqual(5, by_name["status_change"]["to"]["id"])
        self.assertEqual(self.preview()["preview_digest"], by_name["preview_digest"])

        result = self.write(by_name["preview_digest"], status_id="Closed")

        self.assertTrue(result["ok"], result)
        self.assertEqual([("88", 5, "Verified on b21, closing.")], self.client.closes)
        self.assertEqual([3, 7], self.audits()[0]["allowed_from"])

    def test_unknown_status_name_is_rejected_without_reading_issue(self) -> None:
        result = api.redmine_close_issue(**args(status_id="Verified"))

        self.assertFalse(result["ok"])
        self.assertEqual("INVALID_ARGUMENT", result["error"]["error"]["code"])
        self.assertIn("Closed (5)", result["error"]["error"]["message"])
        self.assertEqual(0, self.client.reads)

    def test_expected_current_status_mismatch_fails(self) -> None:
        result = api.redmine_close_issue(**args(expected_current_status_id="3"))

        self.assertFalse(result["ok"])
        self.assertEqual("STATUS_CHANGED", result["error"]["error"]["code"])
        self.assertTrue(self.preview(expected_current_status_id="7")["planned_write"])

    def test_non_closed_or_unknown_target_status_is_rejected(self) -> None:
        for status_id, code in (("3", "STATUS_NOT_CLOSED"), ("99", "INVALID_ARGUMENT")):
            with self.subTest(status_id=status_id):
                result = api.redmine_close_issue(**args(status_id=status_id))
                self.assertFalse(result["ok"])
                self.assertEqual(code, result["error"]["error"]["code"])
                self.assertIn("Closed (5)", result["error"]["error"]["message"])
        self.assertEqual(0, self.client.reads)

    def test_invalid_status_id_is_rejected_before_any_redmine_call(self) -> None:
        for status_id in ("", "abc", "0", "-5", None):  # "abc" is an unknown name
            with self.subTest(status_id=status_id):
                result = api.redmine_close_issue(**args(status_id=status_id))
                self.assertFalse(result["ok"])
                self.assertEqual("INVALID_ARGUMENT", result["error"]["error"]["code"])
        self.assertEqual(0, self.client.reads)

    def test_already_closed_issue_is_no_change_or_blocked(self) -> None:
        self.client.issue["status"] = {"id": 5, "name": "Closed"}
        same = self.preview()
        self.assertEqual("no-change", same["action"])
        self.assertFalse(same["planned_write"])

        other = self.preview(status_id="6")
        self.assertEqual("blocked", other["action"])
        result = self.write(other["preview_digest"], status_id="6")
        self.assertEqual("WRITE_BLOCKED", result["error"]["error"]["code"])
        self.assertEqual([], self.client.closes)

    def test_readback_mismatch_reports_workflow_and_audits(self) -> None:
        digest = self.preview()["preview_digest"]
        self.client.ignore_close = True

        result = self.write(digest)

        self.assertFalse(result["ok"])
        error = result["error"]
        self.assertEqual("VERIFICATION_FAILED", error["error"]["code"])
        self.assertIn("workflow", error["error"]["message"])
        self.assertEqual(7, error["partial_result"]["verification"]["actual_status"]["id"])
        audit = self.audits()[0]
        self.assertEqual("verification-failed", audit["status"])
        self.assertTrue(audit["status_written"])

    def test_put_failure_is_audited_as_failed(self) -> None:
        digest = self.preview()["preview_digest"]
        self.client.fail_close = True

        result = self.write(digest)

        self.assertFalse(result["ok"])
        self.assertEqual("HTTP_422", result["error"]["error"]["code"])
        audit = self.audits()[0]
        self.assertEqual("failed", audit["status"])
        self.assertFalse(audit["status_written"])

    def test_retry_after_success_is_skipped_without_second_put(self) -> None:
        digest = self.preview()["preview_digest"]
        first = self.write(digest)
        second = self.write(digest)

        self.assertTrue(first["ok"])
        self.assertEqual("skipped-resume", second["result"]["status"])
        self.assertEqual(1, len(self.client.closes))

    def test_retry_after_timeout_that_reached_redmine_recovers(self) -> None:
        digest = self.preview()["preview_digest"]

        def applied_then_timeout(issue_id, status_id, notes=None):
            self.client.closes.append((str(issue_id), status_id, notes))
            self.client.issue["status"] = {"id": status_id, "name": "Closed"}
            raise RedmineMcpError("Redmine connection failed: timed out", code="CONNECTION_FAILED")

        with patch.object(self.client, "close_issue", side_effect=applied_then_timeout):
            first = self.write(digest)
        second = self.write(digest)

        self.assertFalse(first["ok"])
        self.assertEqual("skipped-resume", second["result"]["status"])
        self.assertEqual(1, len(self.client.closes))
        audit = self.audits()[0]
        self.assertEqual("closed", audit["status"])
        self.assertTrue(audit["recovered"])

    def test_environment_mismatch_fails_before_reading_issue(self) -> None:
        result = api.redmine_close_issue(**args(environment="corp"))

        self.assertFalse(result["ok"])
        self.assertEqual(0, self.client.reads)


class RedmineCloseToolsetTests(unittest.TestCase):
    def names(self, toolset: str) -> set[str]:
        return {tool["name"] for tool in tools.tools_for_toolset(toolset)}

    def test_close_is_a_separate_opt_in(self) -> None:
        for toolset in ("discovery", "issue", "integration", "metadata", "manual-qa", "batch-import", "bug-tracking"):
            with self.subTest(toolset=toolset):
                self.assertNotIn("redmine_close_issue", self.names(toolset))
        self.assertIn("redmine_close_issue", self.names("close"))
        self.assertIn("redmine_close_issue", self.names("manual-qa,close"))
        self.assertIn("redmine_close_issue", self.names("all"))

    def test_schema_defaults_to_preview(self) -> None:
        tool = next(tool for tool in tools.TOOLS if tool["name"] == "redmine_close_issue")
        self.assertFalse(tool["inputSchema"]["properties"]["write"]["default"])
        self.assertTrue(tool["annotations"]["destructiveHint"])


class RedmineClientCloseTests(unittest.TestCase):
    def test_close_issue_puts_status_and_optional_note_only(self) -> None:
        class RecordingClient(RedmineClient):
            def __init__(self):
                super().__init__("https://redmine.example.com", "redmine-secret")
                self.calls = []

            def request_json(self, method, path, payload=None, query=None):
                self.calls.append((method, path, payload, query))
                return {}

        client = RecordingClient()
        client.close_issue("123", 5, "done")
        client.close_issue("123", 5)

        self.assertEqual(
            [
                ("PUT", "/issues/123.json", {"issue": {"status_id": 5, "notes": "done"}}, None),
                ("PUT", "/issues/123.json", {"issue": {"status_id": 5}}, None),
            ],
            client.calls,
        )
        for status_id in (0, -1, "5", True):
            with self.subTest(status_id=status_id), self.assertRaises(RedmineMcpError):
                client.close_issue("123", status_id)
        self.assertEqual(2, len(client.calls))


if __name__ == "__main__":
    unittest.main()
