import re
from pathlib import Path
import unittest


SKILL = Path(__file__).resolve().parents[1] / "skills" / "teamdesk"


class SkillPackagingTests(unittest.TestCase):
    def test_entry_and_on_demand_references_are_integral(self):
        entry = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        links = re.findall(r"\]\((references/[^)]+)\)", entry)
        actual = {item.relative_to(SKILL).as_posix() for item in (SKILL / "references").glob("*.md")}
        self.assertLess(len(entry.splitlines()), 150)
        self.assertEqual(len(links), len(set(links)))
        self.assertEqual(set(links), actual)
        self.assertNotIn(r"C:\Workspace\TeamDesk", entry)
        self.assertIn("name: teamdesk", entry)
        self.assertIn("按需读取", entry)
        self.assertTrue((SKILL / "agents" / "openai.yaml").is_file())
