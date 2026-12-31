"""Every repo skill follows the layout the router and Codex expect."""

import re
import unittest
from pathlib import Path

from redmine_mcp.tools import tools_for_toolset as redmine_tools
from testlink_mcp.tools import tools_for_toolset as testlink_tools

SKILLS = Path(__file__).resolve().parents[1] / ".agents" / "skills"
ROUTER = "testlink-agent"

# The description is all an agent sees before it picks a skill, so every write tool of the skill's
# toolsets needs a phrase there. A new write tool fails the test until its phrase is added.
WRITE_TOOL_PHRASES = {
    "redmine-issue": {
        "redmine_create_bug": "create a bug",
        "redmine_add_comment": "evidence comments",
        "redmine_update_subject": "update an issue's subject",
        "redmine_update_description": "subject or description",
        "redmine_close_issue": "close an issue when the user asks to",
    },
    "testlink-execution": {
        "testlink_report_execution": "appending protected execution results",
        "testlink_create_build": "creating a build",
        "testlink_link_bug": "linking a Redmine bug",
    },
    "testlink-worktime": {"testlink_submit_other_task": "recording or correcting one entry"},
    "testlink-release-verify": {"testlink_submit_release_note_result": "submitting one verify result"},
}
SKILL_TOOLS = {
    "redmine-issue": lambda: redmine_tools("issue") + redmine_tools("close"),
    "testlink-execution": lambda: testlink_tools("execution"),
    "testlink-worktime": lambda: testlink_tools("worktime"),
    "testlink-release-verify": lambda: testlink_tools("release-verify"),
}


def skill_dirs():
    return sorted(p for p in SKILLS.iterdir() if p.is_dir())


class SkillsLayoutTests(unittest.TestCase):
    def test_each_skill_has_skill_md_with_matching_name(self):
        for skill in skill_dirs():
            with self.subTest(skill=skill.name):
                skill_md = skill / "SKILL.md"
                self.assertTrue(skill_md.is_file(), "missing SKILL.md")
                text = skill_md.read_text(encoding="utf-8")
                self.assertTrue(text.startswith("---\n"), "missing YAML frontmatter")
                name = re.search(r"^name:\s*(\S+)\s*$", text, re.MULTILINE)
                self.assertIsNotNone(name, "frontmatter has no name")
                self.assertEqual(skill.name, name.group(1))
                self.assertRegex(text, r"(?m)^description:\s*\S", "frontmatter has no description")

    def test_descriptions_cover_every_write_tool(self):
        for skill, phrases in WRITE_TOOL_PHRASES.items():
            text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
            description = re.search(r"(?m)^description:\s*(.+)$", text).group(1)
            writes = {tool["name"] for tool in SKILL_TOOLS[skill]() if not tool["annotations"]["readOnlyHint"]}
            with self.subTest(skill=skill):
                self.assertEqual(writes, set(phrases))
            for tool, phrase in phrases.items():
                with self.subTest(skill=skill, tool=tool):
                    self.assertIn(phrase, description)

    def test_each_skill_has_codex_agent_config(self):
        for skill in skill_dirs():
            with self.subTest(skill=skill.name):
                self.assertTrue((skill / "agents" / "openai.yaml").is_file(), "missing agents/openai.yaml")

    def test_router_lists_every_skill(self):
        router = (SKILLS / ROUTER / "SKILL.md").read_text(encoding="utf-8")
        for skill in skill_dirs():
            if skill.name == ROUTER:
                continue
            with self.subTest(skill=skill.name):
                self.assertTrue(f"`{skill.name}`" in router, f"router {ROUTER}/SKILL.md does not list `{skill.name}`")

    def test_references_exist_are_cited_and_do_not_cite_docs(self):
        # install-skills rewrites docs/ paths only in SKILL.md, so a reference citing docs/ would dangle.
        for skill in skill_dirs():
            text = (skill / "SKILL.md").read_text(encoding="utf-8")
            cited = set(re.findall(r"references/([\w.-]+\.md)", text))
            present = {path.name for path in (skill / "references").glob("*.md")}
            with self.subTest(skill=skill.name):
                self.assertEqual(present, cited)
                for name in present:
                    reference = (skill / "references" / name).read_text(encoding="utf-8")
                    self.assertNotRegex(reference, r"docs/[\w.-]+\.md")

    def test_link_bug_floor_rules_stay_in_the_main_skill(self):
        # An agent that skips the reference must still see these rules.
        text = (SKILLS / "testlink-execution" / "SKILL.md").read_text(encoding="utf-8")
        for rule in ("`references/link-bug.md`", "一定會新增一筆 execution", "明確確認後只寫入一次",
                     "不可宣稱關聯成功", "`LINK_BUG_INDETERMINATE` 時不可重試", "不要讀取或修改 env 檔"):
            with self.subTest(rule=rule):
                self.assertIn(rule, text)


if __name__ == "__main__":
    unittest.main()
