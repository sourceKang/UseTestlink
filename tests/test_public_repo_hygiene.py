"""Keep corporate network details out of this public repository.

The generic checks below run everywhere. Site-specific terms (custom endpoint names, internal
project identifiers) must not be written here either, so they are read from the git-ignored
`local/public_repo_denylist.txt`, one regular expression per line; that check is skipped on
machines without the file. A git worktree has no `local/`, so there the file is read from the
main checkout that owns the worktree.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
DENYLIST_NAME = Path("local") / "public_repo_denylist.txt"
GENERIC_PATTERNS = {
    "private IPv4 in 172.16/12": re.compile(r"\b172\.(1[6-9]|2[0-9]|3[01])\.\d{1,3}\.\d{1,3}\b"),
    "private IPv4 in 192.168/16": re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b"),
    "corporate host name": re.compile(r"\b[a-z0-9-]+\.zyxel\.com(\.tw)?\b", re.IGNORECASE),
}


def tracked_text_files() -> list[Path]:
    try:
        output = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
        ).stdout.decode("utf-8")
    except (OSError, subprocess.CalledProcessError):
        return []
    files = []
    for name in filter(None, output.split("\0")):
        path = ROOT / name
        if path.is_file() and path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".gif", ".ico", ".whl"}:
            files.append(path)
    return files


def isolated_git_env() -> dict[str, str]:
    """Environment for git on a throwaway repository.

    A git hook (the pre-commit hook runs this suite) exports GIT_DIR, GIT_INDEX_FILE and similar
    variables; passed on, `git init` would reinitialise the real repository instead of the
    temporary one.
    """
    return {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}


def local_denylist_path(root: Path = ROOT) -> Path | None:
    """Return the denylist of this checkout, or of the main checkout when root is a worktree."""
    own = root / DENYLIST_NAME
    if own.is_file():
        return own
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=root,
            capture_output=True,
            check=True,
            env=isolated_git_env(),
        ).stdout.decode("utf-8").strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    main = Path(common).parent / DENYLIST_NAME
    return main if main.is_file() else None


def findings(patterns: dict[str, re.Pattern[str]]) -> list[str]:
    found = []
    for path in tracked_text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for label, pattern in patterns.items():
            for number, line in enumerate(text.splitlines(), start=1):
                if pattern.search(line):
                    found.append(f"{path.relative_to(ROOT)}:{number}: {label}")
    return found


class PublicRepoHygieneTests(unittest.TestCase):
    def setUp(self) -> None:
        if not tracked_text_files():
            self.skipTest("git is unavailable or this is not a git checkout")

    def test_no_private_addresses_or_corporate_host_names(self) -> None:
        self.assertEqual([], findings(GENERIC_PATTERNS))

    def test_no_terms_from_the_local_denylist(self) -> None:
        denylist = local_denylist_path()
        if denylist is None:
            self.skipTest("no local/public_repo_denylist.txt on this machine")
        patterns = {
            f"local denylist entry {index}": re.compile(line.strip(), re.IGNORECASE)
            for index, line in enumerate(denylist.read_text(encoding="utf-8").splitlines(), start=1)
            if line.strip() and not line.lstrip().startswith("#")
        }
        # Report only the entry number so a failure message does not repeat the term.
        self.assertEqual([], findings(patterns))


class LocalDenylistPathTests(unittest.TestCase):
    def _git(self, cwd: Path, *args: str) -> None:
        subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=True, env=isolated_git_env())

    def test_isolated_git_env_drops_hook_variables(self) -> None:
        hook_env = {"GIT_DIR": "x", "GIT_INDEX_FILE": "x", "GIT_WORK_TREE": "x", "PATH": "keep"}
        with mock.patch.dict(os.environ, hook_env, clear=True):
            self.assertEqual({"PATH": "keep"}, isolated_git_env())

    def test_worktree_reads_the_main_checkout_denylist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "main"
            main.mkdir()
            try:
                self._git(main, "init", "-q")
                self._git(main, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                          "commit", "-q", "--allow-empty", "-m", "init")
                self._git(main, "worktree", "add", "-q", "--detach", str(Path(tmp) / "wt"))
            except (OSError, subprocess.CalledProcessError):
                self.skipTest("git is unavailable")
            worktree = Path(tmp) / "wt"
            self.assertIsNone(local_denylist_path(worktree))
            denylist = main / DENYLIST_NAME
            denylist.parent.mkdir()
            denylist.write_text("example-term\n", encoding="utf-8")
            self.assertEqual(denylist.resolve(), local_denylist_path(worktree).resolve())
            self.assertEqual(denylist, local_denylist_path(main))
            own = worktree / DENYLIST_NAME
            own.parent.mkdir()
            own.write_text("other\n", encoding="utf-8")
            self.assertEqual(own, local_denylist_path(worktree))
            self._git(main, "worktree", "remove", "--force", str(worktree))


if __name__ == "__main__":
    unittest.main()
