from __future__ import annotations

import json
import os
import unittest
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from redmine_mcp import api, attachments
from redmine_mcp.audit import write_operation_audit
from redmine_mcp.client import RedmineClient
from redmine_mcp.config import RedmineSettings, load_redmine_settings
from redmine_mcp.errors import RedmineMcpError
from redmine_mcp.models import RedmineIssue
from redmine_mcp.secret_scan import scan_text


class FakeRedmineClient:
    def __init__(self) -> None:
        self.open_issue: RedmineIssue | None = None
        self.closed_issue: RedmineIssue | None = None
        self.created_payloads: list[dict] = []
        self.comments: list[tuple[str, str]] = []
        self.uploaded_files: list[tuple[str, bytes]] = []
        self.comment_uploads: list[list[dict]] = []
        self.journals: list[dict] = []
        self.fail_create = False
        self.fail_comment = False
        self.timeout_after_comment = False
        self.fail_upload = False
        self.last_issue_payload: dict | None = None
        self.issue_readback_override: dict | None = None
        self.issue_detail_override: dict | None = None
        self.projects: list[dict] = []
        self.project_total = 0
        self.search_results: list[dict] | None = None
        self.search_queries: list[dict] = []

    def health(self):
        return {"user": {"id": 7, "login": "qa-user"}}

    def find_issue_by_marker(self, *, project_id, marker, status_id, tracker_id=None):
        if status_id == "open":
            return self.open_issue
        if status_id == "closed":
            return self.closed_issue
        return None

    def find_issues(self, *, project_id, status_id="open", tracker_id=None, limit=100):
        issue = self.open_issue if status_id == "open" else self.closed_issue
        if issue is None:
            return []
        return [{"id": issue.id, "subject": issue.subject, "status": {"name": issue.state}}]

    def get_project_metadata(self, project_id):
        return {
            "project": {"id": 1, "identifier": project_id, "name": "EMS"},
            "trackers": [{"id": 1, "name": "Bug"}],
            "priorities": [{"id": 5, "name": "L2"}],
            "custom_fields": [
                {"id": 119, "name": "Priority", "field_format": "list", "is_required": False}
            ],
            "statuses": [{"id": 1, "name": "New", "is_closed": False}],
        }

    def issue_url(self, issue_id):
        return f"https://redmine.example.com/issues/{issue_id}"

    def create_issue(self, payload):
        self.created_payloads.append(payload)
        self.last_issue_payload = dict(payload)
        if self.fail_create:
            raise RedmineMcpError("create failed with REDMINE_API_KEY=redmine-secret")
        issue = RedmineIssue(
            id="12345",
            url="https://redmine.example.com/issues/12345",
            subject=payload["subject"],
            reused=False,
        )
        self.open_issue = issue
        return issue

    def get_issue(self, issue_id, *, include=None):
        if include and self.issue_detail_override is not None:
            return self.issue_detail_override
        if self.issue_readback_override is not None:
            return self.issue_readback_override
        payload = self.last_issue_payload or {}
        return {
            "id": str(issue_id),
            "priority": {"id": payload.get("priority_id")},
            "custom_fields": payload.get("custom_fields") or [],
        }

    def list_projects(self):
        return {"projects": list(self.projects), "total_count": self.project_total or len(self.projects)}

    def get_issue_statuses(self):
        return [{"id": 1, "name": "New"}, {"id": 3, "name": "Resolved"}]

    def search_issues(self, query):
        self.search_queries.append(dict(query))
        if self.search_results is not None:
            return {"issues": list(self.search_results), "total_count": len(self.search_results)}
        issues = self.find_issues(project_id=query["project_id"], status_id=query["status_id"])
        return {"issues": issues, "total_count": len(issues)}

    def upload_attachment(self, *, filename, content):
        self.uploaded_files.append((filename, content))
        if self.fail_upload:
            raise RedmineMcpError("upload failed with token=7167.upload-secret")
        return f"7167.upload-secret-{len(self.uploaded_files)}"

    def add_comment(self, issue_id, notes, *, uploads=None):
        self.comments.append((str(issue_id), notes))
        if uploads is not None:
            self.comment_uploads.append(list(uploads))
        if self.fail_comment:
            raise RedmineMcpError("comment failed")
        self.journals.append({"id": str(len(self.journals) + 1), "notes": notes})
        if self.timeout_after_comment:
            raise RedmineMcpError("Redmine connection failed: timed out", code="CONNECTION_FAILED", retryable=True)
        return {}

    def get_issue_journals(self, issue_id):
        return list(self.journals)


def settings(environment: str = "sandbox", *, template_file: str = "") -> RedmineSettings:
    return RedmineSettings(
        url="https://redmine.example.com",
        api_key="redmine-secret",
        environment=environment,
        project_id="ems",
        template_file=template_file,
    )


def bug_args(**overrides):
    values = {
        "operation_id": "operation-12345",
        "environment": "sandbox",
        "subject": "[EMS-1] Automation failure",
        "description": "TestLink evidence\nDedupe Key: testlink-agent:abc123",
        "tracker_id": "1",
        "priority_id": "2",
        "dedupe_marker": "testlink-agent:abc123",
    }
    values.update(overrides)
    return values


def write_test_png(directory: str, *, name: str = "screenshot.png", marker: bytes = b"A") -> Path:
    path = Path(directory) / name
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + marker)
    return path


WEBM_HEADER = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm"
MKV_HEADER = b"\x1a\x45\xdf\xa3\xa3\x42\x86\x81\x01\x42\x82\x88matroska"
MP4_HEADER = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00"
MOV_HEADER = b"\x00\x00\x00\x14ftypqt  \x00\x00\x02\x00"


def write_file(directory: str, name: str, content: bytes) -> Path:
    path = Path(directory) / name
    path.write_bytes(content)
    return path


def comment_args(**overrides):
    values = {
        "operation_id": "operation-comment-attach",
        "environment": "sandbox",
        "issue_id": "88",
        "notes": "Retest evidence attached; no status change.",
    }
    values.update(overrides)
    return values


def write_format_template(
    directory: str,
    *,
    engine: str = "markdown",
    validation: str = "strict",
) -> Path:
    path = Path(directory) / "redmine-template.json"
    path.write_text(
        json.dumps(
            {
                "project_id": "ems",
                "tracker_id": 1,
                "priority_id": 2,
                "text_format": {
                    "engine": engine,
                    "validation": validation,
                    "policy_version": 1,
                },
                "custom_fields": [],
            }
        ),
        encoding="utf-8",
    )
    return path


class RedmineMcpApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.saved_env = {
            name: os.environ.get(name)
            for name in (
                "REDMINE_ALLOW_MANAGER_FIELDS",
                "REDMINE_API_KEY",
                "REDMINE_ENV",
                "REDMINE_MCP_ENV_FILE",
                "REDMINE_PROJECT_ID",
                "REDMINE_TEMPLATE",
                "REDMINE_URL",
                "TESTLINK_AGENT_ENV_FILE",
            )
        }
        for name in self.saved_env:
            os.environ.pop(name, None)

    def tearDown(self) -> None:
        for name, value in self.saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_preview_bug_does_not_create_issue(self) -> None:
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_preview_bug(**bug_args())

        self.assertTrue(result["ok"])
        preview = result["result"]
        self.assertEqual("preview", preview["mode"])
        self.assertEqual("create", preview["action"])
        self.assertTrue(preview["planned_write"])
        self.assertEqual(64, len(preview["preview_digest"]))
        self.assertEqual([], client.created_payloads)

    def test_corporate_markdown_preview_uses_template_contract(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template = write_format_template(tmpdir)
            with patch(
                "redmine_mcp.api._runtime",
                return_value=(settings("corp", template_file=str(template)), client),
            ):
                result = api.redmine_preview_bug(
                    **bug_args(environment="corp", description="# Environment\n\nValid Markdown text.")
                )

        self.assertTrue(result["ok"])
        preview = result["result"]
        self.assertEqual("create", preview["action"])
        self.assertTrue(preview["planned_write"])
        self.assertEqual("markdown", preview["text_format"]["engine"])
        self.assertTrue(preview["format_validation"]["valid"])
        self.assertEqual("AMBIGUOUS_HASH_LINE_IN_MARKDOWN", preview["format_validation"]["warnings"][0]["code"])

    def test_corporate_textile_heading_is_blocked_in_markdown_description(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template = write_format_template(tmpdir)
            with patch(
                "redmine_mcp.api._runtime",
                return_value=(settings("corp", template_file=str(template)), client),
            ):
                result = api.redmine_preview_bug(
                    **bug_args(environment="corp", description="h3. Environment\nEvidence")
                )

        self.assertTrue(result["ok"])
        preview = result["result"]
        self.assertEqual("blocked", preview["action"])
        self.assertFalse(preview["planned_write"])
        self.assertEqual("TEXTILE_HEADING_IN_MARKDOWN", preview["format_validation"]["errors"][0]["code"])
        self.assertEqual([], client.created_payloads)

    def test_markdown_code_fence_does_not_trigger_textile_heading_error(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template = write_format_template(tmpdir)
            with patch(
                "redmine_mcp.api._runtime",
                return_value=(settings("corp", template_file=str(template)), client),
            ):
                result = api.redmine_preview_bug(
                    **bug_args(environment="corp", description="```text\nh3. Environment\n|_. Header |\n```")
                )

        self.assertTrue(result["ok"])
        self.assertEqual("create", result["result"]["action"])
        self.assertTrue(result["result"]["format_validation"]["valid"])

    def test_text_format_change_invalidates_confirmed_bug_preview(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template = write_format_template(tmpdir)
            runtime = settings("corp", template_file=str(template))
            with patch("redmine_mcp.api._runtime", return_value=(runtime, client)):
                preview = api.redmine_preview_bug(
                    **bug_args(environment="corp", description="Valid text")
                )["result"]
                write_format_template(tmpdir, engine="textile")
                result = api.redmine_create_bug(
                    **bug_args(
                        environment="corp",
                        description="Valid text",
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

        self.assertFalse(result["ok"])
        self.assertIn("preview_digest", result["error"]["error"]["message"])
        self.assertEqual([], client.created_payloads)

    def test_create_bug_requires_exact_preview_digest_and_writes_audit(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**bug_args())["result"]
                result = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

            self.assertTrue(result["ok"])
            self.assertEqual("created", result["result"]["action"])
            self.assertEqual(1, len(client.created_payloads))
            audit_path = Path(tmpdir) / result["result"]["audit_id"]
            self.assertTrue(audit_path.exists())
            audit_text = audit_path.read_text(encoding="utf-8")
            self.assertNotIn("redmine-secret", audit_text)
            audit = json.loads(audit_text)
            self.assertEqual("success", audit["status"])
            self.assertEqual(
                ["TEXT_FORMAT_NOT_CONFIGURED"],
                audit["format_validation"]["warning_codes"],
            )
            self.assertNotIn("excerpt", audit_text)

    def test_image_attachment_is_previewed_hashed_uploaded_and_audited_without_token(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            image = write_test_png(tmpdir)
            args = bug_args(
                attachments=[
                    {
                        "file": str(image),
                        "filename": "filter-result.png",
                        "description": "Filter result evidence",
                    }
                ]
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)["result"]
                self.assertEqual([], client.uploaded_files)
                self.assertEqual("upload-and-attach", preview["attachment_action"])
                self.assertEqual(1, preview["attachment_count"])
                self.assertEqual("image/png", preview["attachments"][0]["content_type"])
                self.assertEqual(64, len(preview["attachments"][0]["sha256"]))

                result = api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

            self.assertTrue(result["ok"])
            self.assertEqual("attached", result["result"]["attachment_status"])
            self.assertEqual([("filter-result.png", image.read_bytes())], client.uploaded_files)
            upload = client.created_payloads[0]["uploads"][0]
            self.assertEqual("filter-result.png", upload["filename"])
            self.assertEqual("image/png", upload["content_type"])
            self.assertIn("token", upload)
            audit_text = (Path(tmpdir) / result["result"]["audit_id"]).read_text(encoding="utf-8")

        self.assertNotIn("upload-secret", audit_text)
        self.assertNotIn('"token"', audit_text)
        self.assertEqual("attached", json.loads(audit_text)["attachment_status"])

    def test_attachment_content_change_invalidates_preview_before_upload(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            image = write_test_png(tmpdir, marker=b"before")
            args = bug_args(attachments=[{"file": str(image)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)["result"]
                image.write_bytes(b"\x89PNG\r\n\x1a\nafter")
                result = api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertFalse(result["ok"])
        self.assertIn("does not match", result["error"]["error"]["message"])
        self.assertEqual([], client.uploaded_files)
        self.assertEqual([], client.created_payloads)

    def test_unsupported_attachment_type_is_rejected_during_preview(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            attachment = Path(tmpdir) / "evidence.pdf"
            attachment.write_bytes(b"%PDF-1.4 not supported")
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_preview_bug(
                    **bug_args(attachments=[{"file": str(attachment)}])
                )

        self.assertFalse(result["ok"])
        self.assertEqual("ATTACHMENT_TYPE_UNSUPPORTED", result["error"]["error"]["code"])

    def test_attachment_upload_failure_is_audited_without_upload_token(self) -> None:
        client = FakeRedmineClient()
        client.fail_upload = True
        with TemporaryDirectory() as tmpdir:
            image = write_test_png(tmpdir)
            args = bug_args(attachments=[{"file": str(image)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)["result"]
                result = api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )
            audit_path = next(Path(tmpdir).glob("*.json"))
            audit_text = audit_path.read_text(encoding="utf-8")

        self.assertFalse(result["ok"])
        self.assertEqual([], client.created_payloads)
        self.assertNotIn("7167.upload-secret", json.dumps(result))
        self.assertIn("*****", result["error"]["error"]["message"])
        self.assertNotIn("7167.upload-secret", audit_text)
        self.assertIn("*****", audit_text)
        self.assertEqual("failed", json.loads(audit_text)["status"])

    def test_video_and_text_attachments_are_previewed_uploaded_and_audited_without_token(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            video = write_file(tmpdir, "trigger.webm", WEBM_HEADER + b"frames")
            script = write_file(
                tmpdir,
                "repro.py",
                b'import os\nPASSWORD = os.environ["EMS_PASS"]\nlogin(user, password=PASSWORD)\n',
            )
            args = bug_args(attachments=[{"file": str(video)}, {"file": str(script)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)["result"]
                self.assertEqual([], client.uploaded_files)
                result = api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )
            audit_text = (Path(tmpdir) / result["result"]["audit_id"]).read_text(encoding="utf-8")

        self.assertEqual(
            [("video", "video/webm"), ("text", "text/x-python")],
            [(item["kind"], item["content_type"]) for item in preview["attachments"]],
        )
        self.assertNotIn("content_scan", preview["attachments"][0])
        self.assertEqual("passed", preview["attachments"][1]["content_scan"]["status"])
        self.assertTrue(result["ok"])
        self.assertEqual(2, result["result"]["attachment_count"])
        self.assertEqual(["trigger.webm", "repro.py"], [name for name, _ in client.uploaded_files])
        uploads = client.created_payloads[0]["uploads"]
        self.assertEqual(["video/webm", "text/x-python"], [item["content_type"] for item in uploads])
        self.assertNotIn("upload-secret", audit_text)
        self.assertNotIn("upload-secret", json.dumps(result))
        self.assertEqual("text", json.loads(audit_text)["attachments"][1]["kind"])

    def test_text_attachment_change_invalidates_preview_before_upload(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            log = write_file(tmpdir, "run.log", b"step 1 ok\n")
            args = bug_args(attachments=[{"file": str(log)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)["result"]
                log.write_bytes(b"step 1 failed\n")
                result = api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertFalse(result["ok"])
        self.assertEqual([], client.uploaded_files)
        self.assertEqual([], client.created_payloads)

    def test_text_attachment_with_credential_is_flagged_not_blocked(self) -> None:
        client = FakeRedmineClient()
        content = "GET /api ok\nCookie: sessionid=Zx81secretvalue\n測試帳密 admin/Ems12345\n".encode("utf-8")
        with TemporaryDirectory() as tmpdir:
            log = write_file(tmpdir, "session.log", content)
            args = bug_args(attachments=[{"file": str(log)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_bug(**args)["result"]
                result = api.redmine_create_bug(
                    **args, write=True, preview_digest=preview["preview_digest"], audit_dir=tmpdir
                )
            audit_text = (Path(tmpdir) / result["result"]["audit_id"]).read_text(encoding="utf-8")

        scan = preview["attachments"][0]["content_scan"]
        self.assertEqual("flagged", scan["status"])
        self.assertEqual(
            [{"line": 2, "rule": "credential-assignment"}, {"line": 3, "rule": "chinese-credential-label"}],
            scan["findings"],
        )
        warning = next(item for item in preview["warnings"] if "session.log" in item)
        self.assertIn("line 2: credential-assignment", warning)
        self.assertEqual("create", preview["action"])
        for secret in ("Zx81secretvalue", "Ems12345"):
            self.assertNotIn(secret, json.dumps(preview, ensure_ascii=False))
            self.assertNotIn(secret, json.dumps(result, ensure_ascii=False))
            self.assertNotIn(secret, audit_text)
        self.assertTrue(result["ok"])
        self.assertEqual([("session.log", content)], client.uploaded_files)

    def test_comment_preview_warns_about_flagged_text_attachment(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            script = write_file(tmpdir, "repro.py", b'PASSWORD = "Ems12345"\n')
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_comment(**comment_args(attachments=[{"file": str(script)}]))["result"]

        self.assertTrue(preview["planned_write"])
        self.assertTrue(any("repro.py" in item and "line 1" in item for item in preview["warnings"]))
        self.assertNotIn("Ems12345", json.dumps(preview))

    def test_comment_attachments_are_digest_bound_and_sent_with_notes(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            video = write_file(tmpdir, "retest.mp4", MP4_HEADER + b"frames")
            args = comment_args(attachments=[{"file": str(video), "description": "Retest run"}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_comment(**args)["result"]
                self.assertEqual([], client.uploaded_files)
                self.assertEqual("upload-and-attach", preview["attachment_action"])
                video.write_bytes(MP4_HEADER + b"other frames")
                stale = api.redmine_add_comment(
                    **args, write=True, preview_digest=preview["preview_digest"], audit_dir=tmpdir
                )
                self.assertFalse(stale["ok"])
                self.assertEqual([], client.uploaded_files)
                preview = api.redmine_preview_comment(**args)["result"]
                result = api.redmine_add_comment(
                    **args, write=True, preview_digest=preview["preview_digest"], audit_dir=tmpdir
                )
            audit_text = (Path(tmpdir) / result["result"]["audit_id"]).read_text(encoding="utf-8")

        self.assertTrue(result["ok"])
        self.assertEqual("attached", result["result"]["attachment_status"])
        self.assertEqual([("88", args["notes"])], client.comments)
        self.assertEqual(
            [{"filename": "retest.mp4", "content_type": "video/mp4", "description": "Retest run"}],
            [{key: value for key, value in item.items() if key != "token"} for item in client.comment_uploads[0]],
        )
        self.assertNotIn("upload-secret", audit_text)
        self.assertNotIn("upload-secret", json.dumps(result))
        self.assertEqual("video/mp4", json.loads(audit_text)["attachments"][0]["content_type"])

    def test_comment_without_attachments_keeps_notes_only_call(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_comment(**comment_args())["result"]
                result = api.redmine_add_comment(
                    **comment_args(), write=True, preview_digest=preview["preview_digest"], audit_dir=tmpdir
                )

        self.assertTrue(result["ok"])
        self.assertEqual("none", result["result"]["attachment_status"])
        self.assertEqual([], client.comment_uploads)

    def test_comment_attachment_upload_failure_adds_no_comment_or_token(self) -> None:
        client = FakeRedmineClient()
        client.fail_upload = True
        with TemporaryDirectory() as tmpdir:
            script = write_file(tmpdir, "repro.sh", b"#!/bin/sh\ncurl -s https://ems.example/api\n")
            args = comment_args(attachments=[{"file": str(script)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_comment(**args)["result"]
                result = api.redmine_add_comment(
                    **args, write=True, preview_digest=preview["preview_digest"], audit_dir=tmpdir
                )
            audit_text = next(Path(tmpdir).glob("*.json")).read_text(encoding="utf-8")

        self.assertFalse(result["ok"])
        self.assertEqual([], client.comments)
        self.assertNotIn("7167.upload-secret", json.dumps(result))
        self.assertNotIn("7167.upload-secret", audit_text)
        self.assertEqual("failed", json.loads(audit_text)["status"])
        self.assertEqual(1, json.loads(audit_text)["attachment_count"])

    def test_reused_issue_does_not_upload_or_duplicate_image_attachment(self) -> None:
        client = FakeRedmineClient()
        client.open_issue = RedmineIssue(
            id="88",
            url="https://redmine.example.com/issues/88",
            subject="Existing",
            reused=True,
        )
        with TemporaryDirectory() as tmpdir:
            image = write_test_png(tmpdir)
            args = bug_args(attachments=[{"file": str(image)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)["result"]
                result = api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertEqual("not-uploaded-reused", preview["attachment_action"])
        self.assertTrue(preview["warnings"])
        self.assertTrue(result["ok"])
        self.assertEqual("not-uploaded-reused", result["result"]["attachment_status"])
        self.assertEqual([], client.uploaded_files)
        self.assertEqual([], client.created_payloads)

    def test_changed_description_invalidates_preview_and_is_audited(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**bug_args())["result"]
                result = api.redmine_create_bug(
                    **bug_args(
                        description="Changed after preview\nDedupe Key: testlink-agent:abc123",
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

            self.assertFalse(result["ok"])
            self.assertEqual("redmine-bug-write", result["error"]["error"]["stage"])
            self.assertEqual([], client.created_payloads)
            audits = list(Path(tmpdir).glob("*.json"))
            self.assertEqual(1, len(audits))
            self.assertEqual("failed", json.loads(audits[0].read_text(encoding="utf-8"))["status"])

    def test_external_create_failure_updates_started_audit_without_secret(self) -> None:
        client = FakeRedmineClient()
        client.fail_create = True
        os.environ["REDMINE_API_KEY"] = "redmine-secret"
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**bug_args())["result"]
                result = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

            audits = list(Path(tmpdir).glob("*.json"))
            self.assertEqual(1, len(audits))
            audit_text = audits[0].read_text(encoding="utf-8")
            audit = json.loads(audit_text)

        self.assertFalse(result["ok"])
        self.assertEqual("failed", audit["status"])
        self.assertNotIn("redmine-secret", audit_text)
        self.assertIn("*****", audit_text)

    def test_dedupe_cannot_be_disabled(self) -> None:
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_preview_bug(**bug_args(dedupe="none"))

        self.assertFalse(result["ok"])
        self.assertEqual("DEDUPE_REQUIRED", result["error"]["error"]["code"])

    def test_open_dedupe_issue_is_reused_without_create(self) -> None:
        client = FakeRedmineClient()
        client.open_issue = RedmineIssue(
            id="88",
            url="https://redmine.example.com/issues/88",
            subject="Existing",
            reused=True,
        )
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**bug_args())["result"]
                result = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

        self.assertEqual("reuse", preview["action"])
        self.assertFalse(preview["planned_write"])
        self.assertTrue(result["ok"])
        self.assertEqual("reused", result["result"]["action"])
        self.assertTrue(result["result"]["issue"]["reused"])
        self.assertEqual([], client.created_payloads)

    def test_closed_dedupe_issue_blocks_write_and_never_reopens(self) -> None:
        client = FakeRedmineClient()
        client.closed_issue = RedmineIssue(
            id="99",
            url="https://redmine.example.com/issues/99",
            subject="Closed issue",
            state="closed",
        )
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**bug_args())["result"]
                result = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

        self.assertEqual("blocked", preview["action"])
        self.assertFalse(result["ok"])
        self.assertEqual([], client.created_payloads)

    def test_concurrent_state_change_requires_new_preview_and_prevents_duplicate(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**bug_args())["result"]
                client.open_issue = RedmineIssue(
                    id="77",
                    url="https://redmine.example.com/issues/77",
                    subject="Created by another actor",
                    reused=True,
                )
                result = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

        self.assertFalse(result["ok"])
        self.assertIn("does not match", result["error"]["error"]["message"])
        self.assertEqual([], client.created_payloads)

    def test_manager_fields_are_previewed_as_blocked_by_default(self) -> None:
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            preview = api.redmine_preview_bug(**bug_args(assigned_to_id="123"))["result"]

        self.assertEqual("blocked", preview["action"])
        self.assertEqual(["assigned_to_id"], preview["blocked_fields"])

    def test_manager_fields_require_explicit_local_override(self) -> None:
        os.environ["REDMINE_ALLOW_MANAGER_FIELDS"] = "true"
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            preview = api.redmine_preview_bug(**bug_args(assigned_to_id="123"))["result"]

        self.assertEqual("create", preview["action"])
        self.assertTrue(preview["manager_fields_enabled"])

    def test_comment_is_preview_first_and_digest_bound(self) -> None:
        client = FakeRedmineClient()
        args = {
            "operation_id": "operation-comment-1",
            "environment": "sandbox",
            "issue_id": "88",
            "notes": "Automation evidence only; no status change.",
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_add_comment(**args)["result"]
                self.assertEqual([], client.comments)
                result = api.redmine_add_comment(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertTrue(result["ok"])
        self.assertEqual("added", result["result"]["status"])
        self.assertEqual([("88", args["notes"])], client.comments)

    def test_corporate_comment_blocks_textile_heading(self) -> None:
        client = FakeRedmineClient()
        args = {
            "operation_id": "operation-comment-format",
            "environment": "corp",
            "issue_id": "88",
            "notes": "h3. Retest evidence",
        }
        with TemporaryDirectory() as tmpdir:
            template = write_format_template(tmpdir)
            with patch(
                "redmine_mcp.api._runtime",
                return_value=(settings("corp", template_file=str(template)), client),
            ):
                preview = api.redmine_preview_comment(**args)["result"]
                result = api.redmine_add_comment(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertEqual("blocked", preview["action"])
        self.assertFalse(preview["planned_write"])
        self.assertEqual("TEXTILE_HEADING_IN_MARKDOWN", preview["format_validation"]["errors"][0]["code"])
        self.assertFalse(result["ok"])
        self.assertEqual("WRITE_BLOCKED", result["error"]["error"]["code"])
        self.assertEqual([], client.comments)

    def test_corporate_comment_allows_textile_examples_inside_code_fence(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template = write_format_template(tmpdir)
            with patch(
                "redmine_mcp.api._runtime",
                return_value=(settings("corp", template_file=str(template)), client),
            ):
                preview = api.redmine_preview_comment(
                    operation_id="operation-comment-code",
                    environment="corp",
                    issue_id="88",
                    notes="```text\nh3. Environment\n|_. Header |\n```",
                )["result"]

        self.assertEqual("add-comment", preview["action"])
        self.assertTrue(preview["planned_write"])
        self.assertTrue(preview["format_validation"]["valid"])

    def test_failed_comment_applied_by_redmine_is_recovered_without_duplicate(self) -> None:
        client = FakeRedmineClient()
        client.timeout_after_comment = True
        args = {
            "operation_id": "operation-comment-timeout",
            "environment": "sandbox",
            "issue_id": "88",
            "notes": "Evidence",
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_add_comment(**args)["result"]
                write_args = {
                    **args,
                    "write": True,
                    "preview_digest": preview["preview_digest"],
                    "audit_dir": tmpdir,
                }
                first = api.redmine_add_comment(**write_args)
                audit_path = next(Path(tmpdir).glob("*.json"))
                self.assertEqual("failed", json.loads(audit_path.read_text(encoding="utf-8"))["status"])
                client.timeout_after_comment = False
                retry = api.redmine_add_comment(**write_args)
            recovered = json.loads(audit_path.read_text(encoding="utf-8"))

        self.assertFalse(first["ok"])
        self.assertTrue(retry["ok"])
        self.assertEqual("skipped-resume", retry["result"]["status"])
        self.assertEqual([("88", "Evidence")], client.comments)
        self.assertEqual("added", recovered["status"])
        self.assertTrue(recovered["recovered"])

    def test_failed_comment_not_applied_by_redmine_is_retried(self) -> None:
        client = FakeRedmineClient()
        client.fail_comment = True
        args = {
            "operation_id": "operation-comment-rejected",
            "environment": "sandbox",
            "issue_id": "88",
            "notes": "Evidence",
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_add_comment(**args)["result"]
                write_args = {
                    **args,
                    "write": True,
                    "preview_digest": preview["preview_digest"],
                    "audit_dir": tmpdir,
                }
                first = api.redmine_add_comment(**write_args)
                client.fail_comment = False
                retry = api.redmine_add_comment(**write_args)

        self.assertFalse(first["ok"])
        self.assertTrue(retry["ok"])
        self.assertEqual("added", retry["result"]["status"])
        self.assertEqual(1, len(client.journals))

    def test_successful_comment_retry_is_idempotently_skipped(self) -> None:
        client = FakeRedmineClient()
        args = {
            "operation_id": "operation-comment-retry",
            "environment": "sandbox",
            "issue_id": "88",
            "notes": "Evidence",
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_add_comment(**args)["result"]
                write_operation_audit(
                    {
                        "schema_version": "1.0",
                        "operation_id": args["operation_id"],
                        "environment": "sandbox",
                        "action": "add-comment",
                        "status": "added",
                        "preview_digest": preview["preview_digest"],
                    },
                    tmpdir,
                )
                result = api.redmine_add_comment(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertTrue(result["ok"])
        self.assertEqual("skipped-resume", result["result"]["status"])
        self.assertEqual([], client.comments)

    def test_started_comment_recovers_matching_journal(self) -> None:
        client = FakeRedmineClient()
        client.journals.append({"id": "7", "notes": "Evidence"})
        args = {
            "operation_id": "operation-comment-recover",
            "environment": "sandbox",
            "issue_id": "88",
            "notes": "Evidence",
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_add_comment(**args)["result"]
                audit_path = write_operation_audit(
                    {
                        "schema_version": "1.0",
                        "operation_id": args["operation_id"],
                        "environment": "sandbox",
                        "action": "add-comment",
                        "status": "started",
                        "preview_digest": preview["preview_digest"],
                    },
                    tmpdir,
                )
                result = api.redmine_add_comment(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )
                recovered = json.loads(audit_path.read_text(encoding="utf-8"))

        self.assertTrue(result["ok"])
        self.assertEqual("skipped-resume", result["result"]["status"])
        self.assertTrue(recovered["recovered"])
        self.assertEqual([], client.comments)

    def test_started_comment_fails_closed_without_matching_journal(self) -> None:
        client = FakeRedmineClient()
        args = {
            "operation_id": "operation-comment-indeterminate",
            "environment": "sandbox",
            "issue_id": "88",
            "notes": "Evidence",
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_add_comment(**args)["result"]
                write_operation_audit(
                    {
                        "schema_version": "1.0",
                        "operation_id": args["operation_id"],
                        "environment": "sandbox",
                        "action": "add-comment",
                        "status": "started",
                        "preview_digest": preview["preview_digest"],
                    },
                    tmpdir,
                )
                result = api.redmine_add_comment(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertFalse(result["ok"])
        self.assertEqual("INDETERMINATE_OPERATION", result["error"]["error"]["code"])
        self.assertEqual([], client.comments)

    def test_started_comment_with_attachments_resumes_without_reupload_or_duplicate(self) -> None:
        client = FakeRedmineClient()
        real_write_audit = api.write_operation_audit

        def crash_after_redmine_write(record, *args, **kwargs):
            # Redmine accepted the comment, then the process died before finishing the audit.
            if record.get("status") != "started":
                raise OSError("simulated crash")
            return real_write_audit(record, *args, **kwargs)

        with TemporaryDirectory() as tmpdir:
            log = write_file(tmpdir, "run.log", b"step 1 failed\n")
            args = comment_args(attachments=[{"file": str(log)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_comment(**args)["result"]
                write_args = {
                    **args,
                    "write": True,
                    "preview_digest": preview["preview_digest"],
                    "audit_dir": tmpdir,
                }
                with patch("redmine_mcp.api.write_operation_audit", side_effect=crash_after_redmine_write):
                    first = api.redmine_add_comment(**write_args)
                audit_path = next(Path(tmpdir).glob("*.json"))
                self.assertEqual("started", json.loads(audit_path.read_text(encoding="utf-8"))["status"])
                retry = api.redmine_add_comment(**write_args)
            recovered = json.loads(audit_path.read_text(encoding="utf-8"))

        self.assertFalse(first["ok"])
        self.assertTrue(retry["ok"])
        self.assertEqual("skipped-resume", retry["result"]["status"])
        self.assertEqual(1, len(client.uploaded_files))
        self.assertEqual(1, len(client.comments))
        self.assertEqual(1, len(client.comment_uploads))
        self.assertTrue(recovered["recovered"])
        self.assertEqual("added", recovered["status"])
        self.assertEqual(1, recovered["attachment_count"])
        self.assertNotIn("upload-secret", audit_path.name + json.dumps(recovered) + json.dumps(retry))

    def test_started_comment_with_attachments_fails_closed_before_upload(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            video = write_file(tmpdir, "retest.webm", WEBM_HEADER + b"frames")
            args = comment_args(attachments=[{"file": str(video)}])
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_comment(**args)["result"]
                write_operation_audit(
                    {
                        "schema_version": "1.0",
                        "operation_id": args["operation_id"],
                        "environment": "sandbox",
                        "action": "add-comment",
                        "status": "started",
                        "preview_digest": preview["preview_digest"],
                    },
                    tmpdir,
                )
                result = api.redmine_add_comment(
                    **args, write=True, preview_digest=preview["preview_digest"], audit_dir=tmpdir
                )

        self.assertFalse(result["ok"])
        self.assertEqual("INDETERMINATE_OPERATION", result["error"]["error"]["code"])
        self.assertEqual([], client.uploaded_files)
        self.assertEqual([], client.comments)

    def test_environment_mismatch_fails_before_client_action(self) -> None:
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings("corp"), client)):
            result = api.redmine_preview_bug(**bug_args(environment="sandbox"))

        self.assertFalse(result["ok"])
        self.assertEqual("ENVIRONMENT_MISMATCH", result["error"]["error"]["code"])
        self.assertEqual([], client.created_payloads)

    def test_config_requires_explicit_environment(self) -> None:
        os.environ["REDMINE_URL"] = "https://redmine.example.com"
        os.environ["REDMINE_API_KEY"] = "redmine-secret"
        with self.assertRaisesRegex(RedmineMcpError, "explicitly set"):
            load_redmine_settings()

    def test_config_supports_utf8_bom_on_environment_key(self) -> None:
        with TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / "redmine.env"
            env_file.write_text(
                "REDMINE_ENV=sandbox\n"
                "REDMINE_URL=https://redmine.example.com\n"
                "REDMINE_API_KEY=replace-with-redmine-key\n",
                encoding="utf-8-sig",
            )

            loaded = load_redmine_settings(env_file=str(env_file))

        self.assertEqual("sandbox", loaded.environment)
        self.assertEqual("https://redmine.example.com", loaded.url)

    def test_config_loads_default_template_file(self) -> None:
        with TemporaryDirectory() as tmpdir:
            template = write_format_template(tmpdir)
            env_file = Path(tmpdir) / "redmine.env"
            env_file.write_text(
                "REDMINE_ENV=sandbox\n"
                "REDMINE_URL=https://redmine.example.com\n"
                "REDMINE_API_KEY=replace-with-redmine-key\n"
                f"REDMINE_TEMPLATE={template}\n",
                encoding="utf-8",
            )

            loaded = load_redmine_settings(env_file=str(env_file))

        self.assertEqual(str(template), loaded.template_file)

    def test_health_and_search_return_safe_summary(self) -> None:
        client = FakeRedmineClient()
        client.open_issue = RedmineIssue(
            id="88",
            url="https://redmine.example.com/issues/88",
            subject="Existing",
        )
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            health = api.redmine_health(operation_id="operation-health", environment="sandbox")
            search = api.redmine_search_issues(operation_id="operation-search", environment="sandbox")

        self.assertTrue(health["result"]["authenticated"])
        self.assertEqual("qa-user", health["result"]["login"])
        self.assertEqual(1, search["result"]["issue_count"])

    def test_get_issue_returns_full_content_with_journals_and_excludes_watchers(self) -> None:
        client = FakeRedmineClient()
        client.issue_detail_override = {
            "id": 88,
            "subject": "MODEL-1 crash",
            "description": "Full repro steps.",
            "status": {"id": 1, "name": "New"},
            "tracker": {"id": 1, "name": "Bug"},
            "priority": {"id": 5, "name": "L2"},
            "project": {"id": 42, "name": "MODEL-1"},
            "author": {"id": 3, "name": "QA Bot"},
            "assigned_to": {"id": 9, "name": "Owner"},
            "custom_fields": [
                {"id": 31, "name": "Test case No", "value": "PRJ-20189"},
                {"id": 34, "name": "Reporter ", "value": ["QA Bot"]},
            ],
            "journals": [
                {
                    "id": 501,
                    "user": {"id": 3, "name": "QA Bot"},
                    "notes": "Retested on build 123.",
                    "created_on": "2026-01-01T00:00:00Z",
                    "details": [
                        {"property": "attr", "name": "status_id", "old_value": "1", "new_value": "3"},
                        {"property": "cf", "name": "31", "old_value": "", "new_value": "PRJ-20189"},
                        {"property": "cf", "name": "119", "old_value": "Wish", "new_value": None},
                    ],
                }
            ],
            "attachments": [
                {"id": 9001, "filename": "log.txt", "filesize": 128, "content_type": "text/plain"}
            ],
            "watchers": [{"id": 3, "name": "QA Bot"}],
            "spent_hours": 4.5,
        }
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_get_issue(
                operation_id="operation-get-issue",
                environment="sandbox",
                issue_id="88",
            )

        self.assertTrue(result["ok"])
        issue = result["result"]["issue"]
        self.assertEqual("Full repro steps.", issue["description"])
        self.assertEqual("PRJ-20189", issue["custom_fields"][0]["value"])
        self.assertEqual("Reporter", issue["custom_fields"][1]["name"])
        self.assertEqual(1, issue["journal_count"])
        self.assertEqual("Retested on build 123.", issue["journals"][0]["notes"])
        status_detail, cf_detail, hidden_detail = issue["journals"][0]["details"]
        self.assertEqual(("New", "Resolved"), (status_detail["old_label"], status_detail["new_label"]))
        self.assertEqual("Test case No", cf_detail["field_name"])
        self.assertNotIn("field_name", hidden_detail)
        self.assertEqual("Wish", hidden_detail["old_value"])
        self.assertNotIn("new_value", hidden_detail)
        self.assertEqual(1, issue["attachment_count"])
        self.assertNotIn("watchers", issue)
        self.assertNotIn("spent_hours", issue)
        self.assertEqual({"credentials": 0, "emails": 0}, result["result"]["redactions"])

    def test_get_issue_omits_empty_values_but_keeps_every_journal(self) -> None:
        client = FakeRedmineClient()
        client.issue_detail_override = {
            "id": 88,
            "subject": "MODEL-1 crash",
            "description": "Steps.",
            "status": {"id": 7, "name": "Released"},
            "assigned_to": None,
            "due_date": None,
            "custom_fields": [
                {"id": 31, "name": "Test case No", "value": "PRJ-20189"},
                {"id": 12, "name": "CSO", "value": ""},
                {"id": 19, "name": "Region", "value": []},
                {"id": 40, "name": "Owner", "value": None},
                {"id": 211, "name": "AI Generated", "value": "0"},
            ],
            "journals": [
                {
                    "id": 1,
                    "user": {"id": 3, "name": "QA"},
                    "notes": "",
                    "private_notes": False,
                    "created_on": "2026-01-01T00:00:00Z",
                    "details": [{"property": "cf", "name": "12", "old_value": None, "new_value": "x"}],
                },
                {"id": 2, "user": {"id": 3, "name": "QA"}, "notes": "", "created_on": "2026-01-02T00:00:00Z"},
                {
                    "id": 3,
                    "user": {"id": 4, "name": "RD"},
                    "notes": "Root cause found.",
                    "private_notes": True,
                    "created_on": "2026-01-03T00:00:00Z",
                },
            ],
        }
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_get_issue(
                operation_id="operation-get-issue", environment="sandbox", issue_id="88"
            )

        issue = result["result"]["issue"]
        self.assertEqual(
            [{"id": 31, "name": "Test case No", "value": "PRJ-20189"}, {"id": 211, "name": "AI Generated", "value": "0"}],
            issue["custom_fields"],
        )
        self.assertEqual([12, 19, 40], issue["empty_custom_field_ids"])
        self.assertNotIn("assigned_to", issue)
        self.assertNotIn("due_date", issue)
        self.assertEqual(3, issue["journal_count"])
        first, second, third = issue["journals"]
        self.assertEqual({"id", "user", "created_on", "details"}, set(first))
        self.assertEqual(
            [{"property": "cf", "name": "12", "field_name": "CSO", "new_value": "x"}], first["details"]
        )
        self.assertEqual({"id", "user", "created_on"}, set(second))
        self.assertEqual("Root cause found.", third["notes"])
        self.assertTrue(third["private"])

    def test_get_issue_masks_embedded_credentials_and_email_local_parts(self) -> None:
        client = FakeRedmineClient()
        client.issue_detail_override = {
            "id": 89,
            "subject": "NETCONF edit-config fails",
            "description": "Reproduce with ssh -p 22 admin@10.1.1.1 then login password=Dev1ce!pw，後續保留。",
            "custom_fields": [{"id": 123, "name": "Reporter Email", "value": "qa.person@example.com"}],
            "journals": [
                {
                    "id": 1089491,
                    "notes": "netconf-console2 --host 10.1.1.1 --port 830 -u admin -p Zy@secret1 --rpc get.xml",
                    "details": [
                        {
                            "property": "attr",
                            "name": "description",
                            "old_value": "sshpass -p oldpass ssh root@dut",
                            "new_value": "see ftp://ftpuser:ftppw@files.example.com/fw.bin",
                        }
                    ],
                }
            ],
        }
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_get_issue(
                operation_id="operation-get-issue-redact",
                environment="sandbox",
                issue_id="89",
            )

        self.assertTrue(result["ok"])
        text = json.dumps(result, ensure_ascii=False)
        for secret in ("Dev1ce!pw", "Zy@secret1", "oldpass", "ftppw", "qa.person"):
            self.assertNotIn(secret, text)
        issue = result["result"]["issue"]
        self.assertIn("ssh -p 22 admin@10.1.1.1", issue["description"])
        self.assertIn("password=*****，後續保留。", issue["description"])
        self.assertIn("-u admin -p ***** --rpc get.xml", issue["journals"][0]["notes"])
        self.assertEqual("*****@example.com", issue["custom_fields"][0]["value"])
        self.assertEqual({"credentials": 4, "emails": 1}, result["result"]["redactions"])

    def test_list_projects_reports_totals_and_filters_by_query(self) -> None:
        client = FakeRedmineClient()
        client.projects = [
            {"id": 738, "identifier": "ems-map", "name": "EMS Map", "status": 1},
            {"id": 77, "identifier": "product-series", "name": "Product-series", "status": 1},
        ]
        client.project_total = 250
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_list_projects(
                operation_id="operation-list-projects",
                environment="sandbox",
                query="PRODUCT",
            )

        self.assertTrue(result["ok"])
        self.assertEqual(250, result["result"]["total_count"])
        self.assertTrue(result["result"]["truncated"])
        self.assertEqual(["product-series"], [project["identifier"] for project in result["result"]["projects"]])

    def test_search_builds_redmine_filters_and_returns_requested_custom_fields(self) -> None:
        client = FakeRedmineClient()
        client.search_results = [
            {
                "id": 259782,
                "subject": "[Regression] NETCONF",
                "status": {"name": "Resolved"},
                "custom_fields": [
                    {"id": 43, "name": "Fix Version", "value": "V1.00(ABCD.0)b5"},
                    {"id": 31, "name": "Test case No", "value": "PRJ-20189"},
                    {"id": 123, "name": "Reporter Email", "value": "qa.person@example.com"},
                ],
            }
        ]
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_search_issues(
                operation_id="operation-search-filters",
                environment="sandbox",
                project_id="product-series",
                status_id="*",
                subject_contains="NETCONF",
                custom_field_filters=[{"id": "43", "value": "b5", "match": "contains"}],
                include_custom_fields=["31", "123"],
                closed_from="2026-09-01",
                closed_to="2026-09-30",
                offset=100,
            )

        self.assertTrue(result["ok"])
        query = client.search_queries[0]
        self.assertEqual("~b5", query["cf_43"])
        self.assertEqual("~NETCONF", query["subject"])
        self.assertEqual("><2026-09-01|2026-09-30", query["closed_on"])
        self.assertEqual(100, query["offset"])
        issue = result["result"]["issues"][0]
        self.assertEqual(
            [
                {"id": 31, "name": "Test case No", "value": "PRJ-20189"},
                {"id": 123, "name": "Reporter Email", "value": "*****@example.com"},
            ],
            issue["custom_fields"],
        )
        self.assertEqual(1, result["result"]["total_count"])

    def test_search_fails_closed_when_redmine_ignores_custom_field_filter(self) -> None:
        client = FakeRedmineClient()
        client.search_results = [
            {"id": 1, "subject": "match", "custom_fields": [{"id": 43, "value": "V1.00(ABCD.0)b5"}]},
            {"id": 2, "subject": "leaked-other-build", "custom_fields": [{"id": 43, "value": "V0.99(ABCD.0)b9"}]},
        ]
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_search_issues(
                operation_id="operation-search-ignored",
                environment="sandbox",
                custom_field_filters=[{"id": "43", "value": "V1.00(ABCD.0)b5"}],
            )

        self.assertFalse(result["ok"])
        self.assertEqual("FILTER_NOT_APPLIED", result["error"]["error"]["code"])
        self.assertNotIn("leaked-other-build", json.dumps(result))

    def test_search_fails_closed_when_redmine_ignores_subject_filter(self) -> None:
        client = FakeRedmineClient()
        client.search_results = [
            {"id": 1, "subject": "[RESTful] IPv6 ipconf missing", "custom_fields": []},
            {"id": 2, "subject": "unrelated-latest-issue", "custom_fields": []},
        ]
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_search_issues(
                operation_id="operation-search-subject-ignored",
                environment="sandbox",
                subject_contains="ipv6",
            )

        self.assertFalse(result["ok"])
        self.assertEqual("FILTER_NOT_APPLIED", result["error"]["error"]["code"])
        self.assertNotIn("unrelated-latest-issue", json.dumps(result))

    def test_search_subject_filter_match_is_case_insensitive(self) -> None:
        client = FakeRedmineClient()
        client.search_results = [{"id": 1, "subject": "[RESTful] IPv6 ipconf missing", "custom_fields": []}]
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_search_issues(
                operation_id="operation-search-subject-ok",
                environment="sandbox",
                subject_contains="ipv6",
            )

        self.assertTrue(result["ok"])
        self.assertEqual(["1"], [issue["id"] for issue in result["result"]["issues"]])

    def test_unknown_tool_argument_is_rejected_before_redmine_call(self) -> None:
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.call_tool(
                "redmine_search_issues",
                {"operation_id": "operation-unknown-arg", "environment": "sandbox", "cf_filter": "43"},
            )

        self.assertFalse(result["ok"])
        self.assertEqual("INVALID_ARGUMENT", result["error"]["error"]["code"])
        self.assertEqual([], client.search_queries)

    def test_search_rejects_non_numeric_custom_field_id_and_bad_dates(self) -> None:
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            bad_id = api.redmine_search_issues(
                operation_id="operation-search-bad-id",
                environment="sandbox",
                custom_field_filters=[{"id": "43&status_id=*", "value": "x"}],
            )
            bad_date = api.redmine_search_issues(
                operation_id="operation-search-bad-date",
                environment="sandbox",
                updated_from="09/01/2026",
            )

        self.assertEqual("INVALID_ARGUMENT", bad_id["error"]["error"]["code"])
        self.assertEqual("INVALID_ARGUMENT", bad_date["error"]["error"]["code"])
        self.assertEqual([], client.search_queries)

    def test_project_metadata_returns_safe_field_summary(self) -> None:
        client = FakeRedmineClient()
        with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
            result = api.redmine_get_project_metadata(
                operation_id="operation-metadata",
                environment="sandbox",
            )

        self.assertTrue(result["ok"])
        self.assertEqual("EMS", result["result"]["project"]["name"])
        self.assertEqual("Priority", result["result"]["custom_fields"][0]["name"])
        self.assertNotIn("possible_values", result["result"]["custom_fields"][0])

    def test_template_validation_and_rendered_template_bug_preview(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "priority_id": 2,
                        "required_custom_fields": ["Severity"],
                        "custom_fields": [{"id": 10, "name": "Severity", "value": "Major"}],
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                validation = api.redmine_validate_template(
                    operation_id="operation-template",
                    environment="sandbox",
                    template_file=str(template_path),
                )
                preview = api.redmine_preview_bug(
                    **bug_args(
                        tracker_id=None,
                        priority_id=None,
                        template_file=str(template_path),
                    )
                )

        self.assertTrue(validation["ok"])
        self.assertTrue(validation["result"]["valid"])
        self.assertTrue(preview["ok"])
        self.assertEqual("create", preview["result"]["action"])

    def test_company_field_contract_resolves_severity_and_previews_distinct_priority(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "severity": {
                            "transport_field": "priority_id",
                            "default": "L2",
                            "values": {"L3": 4, "L2": 5, "L1": 6},
                        },
                        "priority": {
                            "transport_field": "custom_fields",
                            "custom_field_id": 119,
                            "allowed_values": [],
                            "default": None,
                        },
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_preview_bug(
                    **bug_args(
                        tracker_id=None,
                        priority_id=None,
                        template_file=str(template_path),
                    )
                )["result"]

        self.assertEqual("L2", preview["issue_fields"]["severity"]["label"])
        self.assertEqual("5", preview["issue_fields"]["severity"]["priority_id"])
        self.assertEqual("L2 (Redmine priority_id=5)", preview["issue_fields"]["severity"]["display"])
        self.assertEqual("blank (custom field ID 119)", preview["issue_fields"]["priority"]["display"])
        self.assertEqual("119", preview["issue_fields"]["priority"]["custom_field_id"])
        self.assertEqual("5", preview["issue_payload"]["priority_id"])
        self.assertNotIn("custom_fields", preview["issue_payload"])

    def test_company_field_contract_rejects_wrong_raw_severity_id(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "severity": {
                            "transport_field": "priority_id",
                            "default": "L2",
                            "values": {"L3": 4, "L2": 5, "L1": 6},
                        },
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_preview_bug(
                    **bug_args(priority_id="4", template_file=str(template_path))
                )

        self.assertFalse(result["ok"])
        self.assertEqual("SEVERITY_PRIORITY_CONFLICT", result["error"]["error"]["code"])

    def test_unconfirmed_custom_priority_value_is_rejected(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "severity": {
                            "transport_field": "priority_id",
                            "default": "L2",
                            "values": {"L3": 4, "L2": 5, "L1": 6},
                        },
                        "priority": {
                            "transport_field": "custom_fields",
                            "custom_field_id": 119,
                            "allowed_values": [],
                        },
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_preview_bug(
                    **bug_args(
                        priority_id=None,
                        custom_priority="L2",
                        template_file=str(template_path),
                    )
                )

        self.assertFalse(result["ok"])
        self.assertEqual("INVALID_CUSTOM_PRIORITY", result["error"]["error"]["code"])

    def test_template_validation_rejects_unconfirmed_direct_priority_field_value(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "severity": {
                            "transport_field": "priority_id",
                            "default": "L2",
                            "values": {"L3": 4, "L2": 5, "L1": 6},
                        },
                        "priority": {
                            "transport_field": "custom_fields",
                            "custom_field_id": 119,
                            "allowed_values": [],
                        },
                        "custom_fields": [{"id": 119, "name": "Priority", "value": "L2"}],
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_validate_template(
                    operation_id="operation-template-priority",
                    environment="sandbox",
                    template_file=str(template_path),
                )

        self.assertFalse(result["ok"])
        self.assertEqual("INVALID_CUSTOM_PRIORITY", result["error"]["error"]["code"])

    def test_template_validation_rejects_duplicate_custom_field_ids(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "priority_id": 5,
                        "custom_fields": [
                            {"id": 119, "name": "Priority", "value": ""},
                            {"id": 119, "name": "Priority Alias", "value": ""},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_validate_template(
                    operation_id="operation-template-duplicate-id",
                    environment="sandbox",
                    template_file=str(template_path),
                )

        self.assertFalse(result["ok"])
        self.assertEqual("TEMPLATE_INVALID", result["error"]["error"]["code"])

    def test_semantic_fields_change_preview_digest_and_route_priority_to_field_119(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "severity": {
                            "transport_field": "priority_id",
                            "default": "L2",
                            "values": {"L3": 4, "L2": 5, "L1": 6},
                        },
                        "priority": {
                            "transport_field": "custom_fields",
                            "custom_field_id": 119,
                            "allowed_values": ["P1", "P2"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                first = api.redmine_preview_bug(
                    **bug_args(
                        priority_id=None,
                        severity="L2",
                        custom_priority="P1",
                        template_file=str(template_path),
                    )
                )["result"]
                second = api.redmine_preview_bug(
                    **bug_args(
                        priority_id=None,
                        severity="L1",
                        custom_priority="P1",
                        template_file=str(template_path),
                    )
                )["result"]
                third = api.redmine_preview_bug(
                    **bug_args(
                        priority_id=None,
                        severity="L2",
                        custom_priority="P2",
                        template_file=str(template_path),
                    )
                )["result"]

        self.assertEqual("5", first["issue_payload"]["priority_id"])
        self.assertEqual([{"id": "119", "value": "P1"}], first["issue_payload"]["custom_fields"])
        self.assertNotEqual(first["preview_digest"], second["preview_digest"])
        self.assertNotEqual(first["preview_digest"], third["preview_digest"])

    def test_created_company_issue_readback_verifies_severity_and_blank_priority(self) -> None:
        client = FakeRedmineClient()
        client.issue_readback_override = {
            "id": "12345",
            "priority": {"id": 5, "name": "L2"},
            "custom_fields": [{"id": 119, "name": "Priority", "value": ""}],
        }
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "severity": {
                            "transport_field": "priority_id",
                            "default": "L2",
                            "values": {"L3": 4, "L2": 5, "L1": 6},
                        },
                        "priority": {
                            "transport_field": "custom_fields",
                            "custom_field_id": 119,
                            "allowed_values": [],
                        },
                    }
                ),
                encoding="utf-8",
            )
            args = bug_args(
                tracker_id=None,
                priority_id=None,
                template_file=str(template_path),
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)["result"]
                result = api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["preview_digest"],
                    audit_dir=tmpdir,
                )

        self.assertTrue(result["ok"])
        verification = result["result"]["field_verification"]
        self.assertEqual("verified", verification["status"])
        self.assertTrue(verification["severity"]["match"])
        self.assertTrue(verification["priority"]["match"])
        self.assertEqual("", verification["priority"]["actual_value"])

    def _create_with_priority_readback(self, custom_fields: list, priority_value: str | None = None) -> dict:
        client = FakeRedmineClient()
        client.issue_readback_override = {
            "id": "12345",
            "priority": {"id": 5, "name": "L2"},
            "custom_fields": custom_fields,
        }
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "example-project",
                        "tracker_id": 1,
                        "severity": {
                            "transport_field": "priority_id",
                            "default": "L2",
                            "values": {"L3": 4, "L2": 5, "L1": 6},
                        },
                        "priority": {
                            "transport_field": "custom_fields",
                            "custom_field_id": 119,
                            "allowed_values": ["P1"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            extra = {"custom_priority": priority_value} if priority_value is not None else {}
            args = bug_args(tracker_id=None, priority_id=None, template_file=str(template_path), **extra)
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**args)
                if not preview["ok"]:
                    return preview
                return api.redmine_create_bug(
                    **args,
                    write=True,
                    preview_digest=preview["result"]["preview_digest"],
                    audit_dir=tmpdir,
                )

    def test_priority_field_absent_on_issue_matches_blank_expectation(self) -> None:
        # Some projects do not enable custom field 119, so their issues omit it entirely.
        result = self._create_with_priority_readback([{"id": 15, "name": "Product Line", "value": "X"}])

        self.assertTrue(result["ok"], result)
        verification = result["result"]["field_verification"]
        self.assertEqual("verified", verification["status"])
        self.assertFalse(verification["priority"]["found"])
        self.assertTrue(verification["priority"]["match"])

    def test_priority_field_absent_on_issue_fails_when_value_expected(self) -> None:
        result = self._create_with_priority_readback([], priority_value="P1")

        self.assertFalse(result["ok"])
        self.assertEqual("VERIFICATION_FAILED", result["error"]["error"]["code"])
        self.assertFalse(result["error"]["partial_result"]["field_verification"]["priority"]["match"])

    def test_priority_field_with_different_value_still_fails(self) -> None:
        result = self._create_with_priority_readback([{"id": 119, "name": "Priority", "value": "P2"}])

        self.assertFalse(result["ok"])
        self.assertEqual("VERIFICATION_FAILED", result["error"]["error"]["code"])

    def test_created_issue_readback_mismatch_fails_and_audits_issue_identity(self) -> None:
        client = FakeRedmineClient()
        client.issue_readback_override = {
            "id": "12345",
            "priority": {"id": 4, "name": "L3"},
            "custom_fields": [],
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                preview = api.redmine_create_bug(**bug_args())["result"]
                result = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )
            audit_files = list(Path(tmpdir).glob("*.json"))
            audit = json.loads(audit_files[0].read_text(encoding="utf-8"))

        self.assertFalse(result["ok"])
        self.assertEqual("VERIFICATION_FAILED", result["error"]["error"]["code"])
        self.assertEqual("12345", result["error"]["partial_result"]["issue"]["id"])
        self.assertEqual(
            "verification_failed",
            result["error"]["partial_result"]["field_verification"]["status"],
        )
        self.assertEqual("12345", audit["issue"]["id"])
        self.assertEqual("verification-failed", audit["status"])
        self.assertEqual("verification_failed", audit["field_verification"]["status"])

    def test_verification_failure_retry_reuses_issue_without_duplicate_create(self) -> None:
        client = FakeRedmineClient()
        client.issue_readback_override = {
            "id": "12345",
            "priority": {"id": 4, "name": "L3"},
            "custom_fields": [],
        }
        with TemporaryDirectory() as tmpdir:
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                first_preview = api.redmine_create_bug(**bug_args())["result"]
                failed = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=first_preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )
                retry_preview = api.redmine_create_bug(**bug_args())["result"]
                retried = api.redmine_create_bug(
                    **bug_args(
                        write=True,
                        preview_digest=retry_preview["preview_digest"],
                        audit_dir=tmpdir,
                    )
                )

        self.assertFalse(failed["ok"])
        self.assertEqual("reuse", retry_preview["action"])
        self.assertTrue(retried["ok"])
        self.assertEqual("reused", retried["result"]["action"])
        self.assertEqual(1, len(client.created_payloads))

    def test_template_accepts_object_required_field_descriptors(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "priority_id": 2,
                        "required_custom_fields": [{"id": 10, "name": "Severity"}],
                        "custom_fields": [{"id": 10, "name": "Severity", "value": "Major"}],
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                validation = api.redmine_validate_template(
                    operation_id="operation-template-object-required",
                    environment="sandbox",
                    template_file=str(template_path),
                )

        self.assertTrue(validation["ok"])
        self.assertEqual(["Severity"], validation["result"]["required_custom_fields"])

    def test_unresolved_template_tokens_fail_before_preview(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "priority_id": 2,
                        "custom_fields": [{"id": 10, "name": "FW Ver", "value": "{{context.build}}"}],
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_preview_bug(
                    **bug_args(
                        tracker_id=None,
                        priority_id=None,
                        template_file=str(template_path),
                    )
                )

        self.assertFalse(result["ok"])
        self.assertEqual("TEMPLATE_UNRESOLVED", result["error"]["error"]["code"])
        self.assertIn("FW Ver (id 10)", result["error"]["error"]["message"])

    def _token_template(self, tmpdir: str) -> Path:
        template_path = Path(tmpdir) / "redmine-template.json"
        template_path.write_text(
            json.dumps(
                {
                    "project_id": "ems",
                    "tracker_id": 1,
                    "text_format": {"engine": "markdown", "validation": "strict", "policy_version": 1},
                    "severity": {
                        "transport_field": "priority_id",
                        "default": "L2",
                        "values": {"L3": 4, "L2": 5, "L1": 6},
                    },
                    "priority": {"transport_field": "custom_fields", "custom_field_id": 119, "allowed_values": []},
                    "required_custom_fields": [{"id": 5, "name": "FW Ver"}, {"id": 15, "name": "Product Line"}],
                    "custom_fields": [
                        {"id": 5, "name": "FW Ver", "value": "{{header.EMS Version}}"},
                        {"id": 15, "name": "Product Line", "value": "EMS"},
                        {"id": 18, "name": "Report Date", "value": "{{report_date}}"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        return template_path

    def test_direct_preview_reports_each_unresolved_template_field(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = self._token_template(tmpdir)
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_preview_bug(
                    **bug_args(
                        tracker_id=None,
                        priority_id=None,
                        template_file=str(template_path),
                        custom_fields=[{"id": 166, "value": "EMS-NBI"}],
                    )
                )

        self.assertFalse(result["ok"])
        error = result["error"]["error"]
        self.assertEqual("TEMPLATE_UNRESOLVED", error["code"])
        self.assertIn("FW Ver (id 5)", error["message"])
        self.assertIn("Report Date (id 18)", error["message"])
        self.assertNotIn("Product Line", error["message"])

    def test_caller_custom_fields_override_template_tokens_by_id(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = self._token_template(tmpdir)
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_preview_bug(
                    **bug_args(
                        tracker_id=None,
                        priority_id=None,
                        severity="L2",
                        template_file=str(template_path),
                        custom_fields=[
                            {"id": "5", "value": "V2.00(ABCD.0)"},
                            {"id": 18, "value": "2026-10-14"},
                            {"id": 166, "value": "EMS-NBI"},
                            {"id": 168, "value": "Abnormal"},
                            {"id": 35, "value": "Design issue"},
                        ],
                    )
                )

        self.assertTrue(result["ok"], result)
        preview = result["result"]
        self.assertEqual(
            [
                {"id": "5", "value": "V2.00(ABCD.0)"},
                {"id": 15, "value": "EMS"},
                {"id": 18, "value": "2026-10-14"},
                {"id": 166, "value": "EMS-NBI"},
                {"id": 168, "value": "Abnormal"},
                {"id": 35, "value": "Design issue"},
            ],
            preview["issue_payload"]["custom_fields"],
        )
        self.assertEqual("5", preview["issue_payload"]["priority_id"])
        self.assertIsNone(preview["issue_fields"]["priority"]["value"])
        self.assertIsNone(client.last_issue_payload)

    def test_duplicate_caller_custom_field_ids_are_rejected(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = self._token_template(tmpdir)
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_preview_bug(
                    **bug_args(
                        tracker_id=None,
                        priority_id=None,
                        template_file=str(template_path),
                        custom_fields=[{"id": 5, "value": "a"}, {"id": "5", "value": "b"}],
                    )
                )

        self.assertFalse(result["ok"])
        self.assertEqual("INVALID_ARGUMENT", result["error"]["error"]["code"])

    def test_template_cannot_set_status(self) -> None:
        client = FakeRedmineClient()
        with TemporaryDirectory() as tmpdir:
            template_path = Path(tmpdir) / "redmine-template.json"
            template_path.write_text(
                json.dumps(
                    {
                        "project_id": "ems",
                        "tracker_id": 1,
                        "priority_id": 2,
                        "status_id": 3,
                    }
                ),
                encoding="utf-8",
            )
            with patch("redmine_mcp.api._runtime", return_value=(settings(), client)):
                result = api.redmine_validate_template(
                    operation_id="operation-template-status",
                    environment="sandbox",
                    template_file=str(template_path),
                )

        self.assertFalse(result["ok"])
        self.assertEqual("RESTRICTED_FIELD", result["error"]["error"]["code"])


class AttachmentPreparationTests(unittest.TestCase):
    def prepare(self, directory: str, *files: tuple[str, bytes]):
        return attachments.prepare_attachments(
            [{"file": str(write_file(directory, name, content))} for name, content in files]
        )

    def assert_rejected(self, code: str, directory: str, *files: tuple[str, bytes]) -> RedmineMcpError:
        with self.assertRaises(RedmineMcpError) as raised:
            self.prepare(directory, *files)
        self.assertEqual(code, raised.exception.code)
        return raised.exception

    def test_video_types_are_detected_from_content(self) -> None:
        with TemporaryDirectory() as tmpdir:
            prepared = self.prepare(
                tmpdir,
                ("a.webm", WEBM_HEADER + b"x"),
                ("b.mkv", MKV_HEADER + b"x"),
                ("c.mp4", MP4_HEADER + b"x"),
            ) + self.prepare(tmpdir, ("d.mov", MOV_HEADER + b"x"))
        self.assertEqual(
            ["video/webm", "video/x-matroska", "video/mp4", "video/quicktime"],
            [item.content_type for item in prepared],
        )
        self.assertEqual({"video"}, {item.kind for item in prepared})

    def test_extension_must_match_binary_content(self) -> None:
        with TemporaryDirectory() as tmpdir:
            self.assert_rejected("ATTACHMENT_TYPE_MISMATCH", tmpdir, ("a.mp4", WEBM_HEADER + b"x"))
            self.assert_rejected("ATTACHMENT_TYPE_MISMATCH", tmpdir, ("b.log", b"\x89PNG\r\n\x1a\nx"))
            self.assert_rejected("ATTACHMENT_TYPE_UNSUPPORTED", tmpdir, ("c.webm", b"not a video"))

    def test_text_must_be_utf8_without_nul(self) -> None:
        with TemporaryDirectory() as tmpdir:
            self.assert_rejected("ATTACHMENT_ENCODING_INVALID", tmpdir, ("a.txt", "日誌".encode("big5")))
            self.assert_rejected("ATTACHMENT_TYPE_MISMATCH", tmpdir, ("b.log", b"ok\x00binary"))
            prepared = self.prepare(
                tmpdir,
                ("c.csv", b"\xef\xbb\xbfcase,result\nTC-1,pass\n"),
                ("d.jsonl", '{"step": "排程", "ok": false}\n'.encode("utf-8")),
                ("e.md", b"# Notes\n"),
                ("f.json", b'{"token": null, "password": "*****"}'),
                ("g.txt", b"BMW firmware notes\n"),
            )
            bmp = self.prepare(tmpdir, ("h.bmp", b"BM\x10\x00\x00\x00\x00\x00\x00\x00\x0e\x00\x00\x00"))
        self.assertEqual(
            ["text/csv", "application/x-ndjson", "text/markdown", "application/json", "text/plain"],
            [item.content_type for item in prepared],
        )
        self.assertEqual("image/bmp", bmp[0].content_type)

    def test_per_kind_size_limits(self) -> None:
        with TemporaryDirectory() as tmpdir:
            self.assert_rejected(
                "ATTACHMENT_LIMIT_EXCEEDED",
                tmpdir,
                ("big.txt", b"a" * (attachments.MAX_TEXT_ATTACHMENT_BYTES + 1)),
            )
            with patch.dict(attachments._KIND_LIMITS, {"video": (3, 16)}):
                self.assert_rejected("ATTACHMENT_LIMIT_EXCEEDED", tmpdir, ("big.webm", WEBM_HEADER + b"x"))
        self.assertEqual(20 * 1024 * 1024, attachments.MAX_VIDEO_ATTACHMENT_BYTES)
        self.assertEqual((5, 10 * 1024 * 1024), attachments._KIND_LIMITS["image"])

    def test_count_and_total_limits(self) -> None:
        with TemporaryDirectory() as tmpdir:
            self.assert_rejected(
                "ATTACHMENT_LIMIT_EXCEEDED",
                tmpdir,
                *[(f"v{index}.webm", WEBM_HEADER + bytes([index])) for index in range(4)],
            )
            self.assert_rejected(
                "ATTACHMENT_LIMIT_EXCEEDED",
                tmpdir,
                *[(f"t{index}.txt", b"x") for index in range(attachments.MAX_ATTACHMENTS + 1)],
            )
            with patch("redmine_mcp.attachments.MAX_TOTAL_ATTACHMENT_BYTES", 30):
                self.assert_rejected(
                    "ATTACHMENT_LIMIT_EXCEEDED",
                    tmpdir,
                    ("a.txt", b"x" * 20),
                    ("b.txt", b"y" * 20),
                )

    def test_secret_rules_flag_without_returning_values(self) -> None:
        cases = [
            ("a.log", "password=Hunter2x", "credential-assignment"),
            ("b.json", '{"apiKey": "k-1234567890"}', "credential-assignment"),
            ("c.txt", "X-Redmine-API-Key: 0123456789abcdef", "credential-assignment"),
            ("d.log", "Cookie: csrftoken=abc123; sessionid=def456", "credential-assignment"),
            ("e.jsonl", '{"registrationId": "reg-998877"}', "credential-assignment"),
            ("f.log", "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9", "authorization-header"),
            ("g.sh", "ems-cli --user admin --password Hunter2x", "password-flag"),
            ("h.sh", "sshpass -p Hunter2x ssh admin@10.0.0.1", "sshpass"),
            ("i.txt", "https://admin:Hunter2x@ems.example/api", "url-userinfo"),
            ("j.txt", "-----BEGIN RSA PRIVATE KEY-----", "private-key-block"),
            ("k.py", 'PASSWORD = "Hunter2x"', "credential-assignment"),
            ("l.txt", "EMS 密碼：Hunter2x", "chinese-credential-label"),
            ("m.log", "帳密 admin/Hunter2x", "chinese-credential-label"),
            ("n.md", "帳密: admin / Hunter2x", "chinese-credential-label"),
            ("o.py", "# 測試帳號密碼為 Hunter2x", "chinese-credential-label"),
            ("p.txt", "密钥=Hunter2x", "chinese-credential-label"),
            (
                "q.jsonl",
                '{"session": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZG1pbiJ9.c2lnbmF0dXJlLXZhbHVl"}',
                "jwt",
            ),
        ]
        for name, line, rule in cases:
            with self.subTest(name=name), TemporaryDirectory() as tmpdir:
                prepared = self.prepare(tmpdir, (name, f"ok\n{line}\n".encode("utf-8")))
                metadata = [item.metadata() for item in prepared]
                scan = metadata[0]["content_scan"]
                self.assertEqual("flagged", scan["status"])
                self.assertIn({"line": 2, "rule": rule}, scan["findings"])
                reported = json.dumps(metadata) + " ".join(attachments.attachment_warnings(metadata))
                self.assertIn(f"line 2: {rule}", reported)
                for secret in ("Hunter2x", "k-1234567890", "0123456789abcdef", "def456", "reg-998877", "eyJhbGci"):
                    self.assertNotIn(secret, reported)

    def test_placeholders_and_code_references_are_not_hits(self) -> None:
        clean = {
            ".log": [
                "password=*****",
                "password: <password>",
                "token=$EMS_TOKEN",
                'password="${EMS_PASS}"',
                '"token": null',
                "sessionid=",
                "max_tokens=100 token_count: 12",
                "Authorization: Bearer $TOKEN",
                "密碼：見附件",
                "請確認密碼是否正確",
                "修改密碼 API 失敗",
                "密碼：*****",
                "密碼: N/A",
                "帳密：<account>/<password>",
                "header eyJhbGciOiJIUzI1NiJ9 alone is not a token",
            ],
            ".py": [
                'password = os.environ["EMS_PASS"]',
                "login(user, password=args.password)",
                'headers = {"Authorization": f"Bearer {token}"}',
                'token = f"{prefix}"',
            ],
            ".sh": ['ems-cli --user admin --password "$EMS_PASS"', "PASSWORD=$EMS_PASS"],
        }
        for suffix, lines in clean.items():
            for line in lines:
                with self.subTest(suffix=suffix, line=line):
                    self.assertEqual([], scan_text(line, suffix=suffix))

    def test_configured_credential_value_is_a_hit(self) -> None:
        with patch.dict(os.environ, {"REDMINE_API_KEY": "configured-key-777"}):
            findings = scan_text("note configured-key-777 here", suffix=".txt")
        self.assertEqual(["configured-credential"], [item.rule for item in findings])


class RedmineClientTests(unittest.TestCase):
    def test_upload_attachment_uses_binary_body_filename_query_and_returns_token(self) -> None:
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def read(self):
                return b'{"upload":{"token":"7167.server-secret"}}'

        captured = []

        def fake_urlopen(request, timeout):
            captured.append((request, timeout))
            return FakeResponse()

        client = RedmineClient("https://redmine.example.com", "redmine-secret", timeout=17)
        with patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
            token = client.upload_attachment(filename="filter result.png", content=b"PNG bytes")

        request, timeout = captured[0]
        self.assertEqual("7167.server-secret", token)
        self.assertEqual(17, timeout)
        self.assertEqual("POST", request.method)
        self.assertEqual(b"PNG bytes", request.data)
        self.assertIn("/uploads.json?filename=filter+result.png", request.full_url)
        self.assertEqual("application/octet-stream", request.get_header("Content-type"))

    def test_list_projects_follows_pagination_until_total_count(self) -> None:
        class PagedClient(RedmineClient):
            def __init__(self):
                super().__init__("https://redmine.example.com", "redmine-secret")
                self.offsets = []

            def request_json(self, method, path, payload=None, query=None):
                self.offsets.append(query["offset"])
                start = query["offset"]
                count = min(100, 150 - start)
                return {
                    "projects": [{"id": start + index} for index in range(count)],
                    "total_count": 150,
                }

        client = PagedClient()
        listing = client.list_projects()

        self.assertEqual([0, 100], client.offsets)
        self.assertEqual(150, len(listing["projects"]))
        self.assertEqual(150, listing["total_count"])

    def test_add_comment_uses_notes_only_payload(self) -> None:
        class RecordingClient(RedmineClient):
            def __init__(self):
                super().__init__("https://redmine.example.com", "redmine-secret")
                self.calls = []

            def request_json(self, method, path, payload=None, query=None):
                self.calls.append((method, path, payload, query))
                return {}

        client = RecordingClient()
        client.add_comment("123", "Evidence")

        self.assertEqual(
            [("PUT", "/issues/123.json", {"issue": {"notes": "Evidence"}}, None)],
            client.calls,
        )

    def test_add_comment_with_uploads_sends_notes_and_uploads_only(self) -> None:
        class RecordingClient(RedmineClient):
            def __init__(self):
                super().__init__("https://redmine.example.com", "redmine-secret")
                self.calls = []

            def request_json(self, method, path, payload=None, query=None):
                self.calls.append((method, path, payload, query))
                return {}

        client = RecordingClient()
        uploads = [{"token": "t", "filename": "a.log", "content_type": "text/plain"}]
        client.add_comment("123", "Evidence", uploads=uploads)

        self.assertEqual(
            [("PUT", "/issues/123.json", {"issue": {"notes": "Evidence", "uploads": uploads}}, None)],
            client.calls,
        )


if __name__ == "__main__":
    unittest.main()
