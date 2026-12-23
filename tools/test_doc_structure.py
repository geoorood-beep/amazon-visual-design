"""Structural checks on the guide: links, the short entry's line ranges and the Grok skill's references.

These check structure (headings, bold labels, links), not exact sentences, so rewording a rule does not
break them while a renamed or moved section does.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from doc_links import broken_links  # noqa: E402
from uta_core import version_problems  # noqa: E402


def read(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def labels(text):
    """Headings and bold labels, without Markdown markers or trailing punctuation."""
    found = {m.strip() for m in re.findall(r"^#{1,6}\s+(.+)$", text, re.M)}
    found |= {m.strip().rstrip("。：:") for m in re.findall(r"\*\*([^*\n]+)\*\*", text)}
    return found


class DocStructureTest(unittest.TestCase):
    def test_version_is_the_same_everywhere_and_in_the_changelog(self):
        self.assertEqual(version_problems(ROOT), [])

    def test_relative_links_resolve(self):
        self.assertEqual(broken_links(ROOT), [])

    def test_short_entry_line_ranges_open_their_sections(self):
        lines = read("UTA_STYLE.md").splitlines()
        rows = re.findall(r"(\d+\.\d+)[^（\n]*（(\d+)–(\d+)）", read("UTA_STYLE_START.md"))
        self.assertTrue(rows)
        for section, first, last in rows:
            with self.subTest(section=section):
                self.assertRegex(lines[int(first) - 1], rf"^#{{2,4}} {re.escape(section.split('.')[0])}\.")
                self.assertLessEqual(int(first), int(last))
                self.assertLessEqual(int(last), len(lines))

    def test_skill_references_name_existing_sections(self):
        guide_labels = labels(read("UTA_STYLE.md"))
        skill = read("grok", "grok-UTAstyle-skill.md")
        references = re.findall(r"规范(?: \d+(?:\.\d+)?)?「([^」]+)」", skill)
        self.assertTrue(references)
        for name in references:
            with self.subTest(reference=name):
                self.assertTrue(any(name in label for label in guide_labels), f"no section or label named {name}")

    def test_pet_pose_gate_is_routed_and_contains_all_four_checks(self):
        for path in ("UTA_STYLE_START.md", "UTA_STYLE.md"):
            self.assertIn("](PET_POSE.md)", read(path))
        pose = read("PET_POSE.md")
        for label in ("犬种／个体体型", "骨骼姿态", "产品尺寸与外观", "同框比例及接触"):
            with self.subTest(check=label):
                self.assertIn("| " + label + " |", pose)
        self.assertIn("](AUDIT_REPORT.md)", pose)

    def test_star_is_never_a_silent_default(self):
        for name, text in (("UTA_STYLE.md", read("UTA_STYLE.md")), ("skill", read("grok", "grok-UTAstyle-skill.md"))):
            with self.subTest(document=name):
                # Choosing 「全部按推荐」 is an explicit choice; anything else "按 ★" would fill unanswered items.
                self.assertEqual(re.findall(r"(?<!全部)(?<!不能)(?<!不)按 ?★(?!』)", text), [])


if __name__ == "__main__":
    unittest.main()
