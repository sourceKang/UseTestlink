"""Keep the install, upgrade and rollback commands in step with PACKAGE_VERSION."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from qa_mcp_contracts.release import PACKAGE_VERSION


ROOT = Path(__file__).resolve().parent.parent
INSTALL_REF = re.compile(r"UseTestlink\.git@v(\d+(?:\.\d+)*)")


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def _split_rollback(text: str) -> tuple[str, str]:
    head, marker, rollback = text.partition("\n## Rollback")
    return head, marker + rollback


class ReleaseDocsTests(unittest.TestCase):
    def test_readme_installs_the_current_release(self) -> None:
        refs = INSTALL_REF.findall((ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertTrue(refs, "README.md has no tagged install command")
        self.assertEqual({PACKAGE_VERSION}, set(refs))

    def test_deployment_install_and_upgrade_use_the_current_release(self) -> None:
        head, _ = _split_rollback((ROOT / "docs" / "deployment.md").read_text(encoding="utf-8"))
        refs = INSTALL_REF.findall(head)
        self.assertTrue(refs, "docs/deployment.md has no tagged install command")
        self.assertEqual({PACKAGE_VERSION}, set(refs))

    def test_deployment_rollback_names_an_older_release(self) -> None:
        _, rollback = _split_rollback((ROOT / "docs" / "deployment.md").read_text(encoding="utf-8"))
        refs = INSTALL_REF.findall(rollback)
        self.assertTrue(refs, "docs/deployment.md has no Rollback install command")
        for ref in refs:
            self.assertLess(_version(ref), _version(PACKAGE_VERSION), f"rollback to v{ref}")

    def test_deployment_has_upgrade_notes_for_the_current_release(self) -> None:
        text = (ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")
        self.assertIn(f"From v{PACKAGE_VERSION},", text)


if __name__ == "__main__":
    unittest.main()
