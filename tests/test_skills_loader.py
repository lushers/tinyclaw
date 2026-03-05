"""
tests/test_skills_loader.py

测试 claw/skills/loader.py
  - list_skills: 扫描内置 skills、返回 SkillMeta
  - always: memory skill 标记为 always=true
  - load_skill: 按名称返回 body 文本
  - get_always_skills: 只返回 always=true 且可用的 skill
  - build_skills_summary: Level 1 摘要格式
  - load_skills_for_context: Level 2 完整 body 封装
  - build_instruction_context: always skills 自动包含
  - 可用性检测: requires.bins 缺失时过滤
  - 用户 workspace skills 优先于内置
"""

import os
import tempfile
import textwrap
import unittest
from pathlib import Path


def _make_skill(base_dir: Path, name: str, description: str, always: bool = False,
                requires_bins: list = None, body: str = "# Body\nSome content."):
    d = base_dir / name
    d.mkdir(parents=True, exist_ok=True)
    frontmatter_lines = [
        "---",
        f"name: {name}",
        f"description: \"{description}\"",
        f"always: {str(always).lower()}",
    ]
    if requires_bins:
        frontmatter_lines += [
            "metadata:",
            "  nanobot:",
            "    requires:",
            f"      bins: [{', '.join(requires_bins)}]",
        ]
    frontmatter_lines.append("---")
    content = "\n".join(frontmatter_lines) + "\n" + body
    (d / "SKILL.md").write_text(content, encoding="utf-8")


class TestSkillsLoaderBuiltin(unittest.TestCase):
    """测试内置 skills（memory / coding / web）。"""

    def _loader(self):
        from claw.skills.loader import SkillsLoader
        # 用不存在的 workspace，避免加载用户 skills
        return SkillsLoader(workspace=Path("/tmp/_no_user_skills_xyz"))

    def test_list_skills_returns_list(self):
        loader = self._loader()
        skills = loader.list_skills()
        self.assertIsInstance(skills, list)
        self.assertGreater(len(skills), 0)

    def test_memory_skill_exists(self):
        loader = self._loader()
        names = [s.name for s in loader.list_skills()]
        self.assertIn("memory", names)

    def test_memory_skill_is_always(self):
        loader = self._loader()
        memory = next(s for s in loader.list_skills() if s.name == "memory")
        self.assertTrue(memory.always)

    def test_skill_has_description(self):
        loader = self._loader()
        for s in loader.list_skills():
            self.assertTrue(s.description, f"skill '{s.name}' has empty description")

    def test_load_skill_returns_text(self):
        loader = self._loader()
        body = loader.load_skill("memory")
        self.assertIsNotNone(body)
        self.assertGreater(len(body), 10)

    def test_load_nonexistent_returns_none(self):
        loader = self._loader()
        self.assertIsNone(loader.load_skill("no_such_skill_xyz"))

    def test_get_always_skills_contains_memory(self):
        loader = self._loader()
        always = loader.get_always_skills()
        self.assertIn("memory", always)

    def test_build_skills_summary_format(self):
        loader = self._loader()
        summary = loader.build_skills_summary()
        self.assertIn("<available_skills>", summary)
        self.assertIn("</available_skills>", summary)
        self.assertIn("memory", summary)

    def test_build_instruction_context_includes_always_skill_body(self):
        loader = self._loader()
        ctx = loader.build_instruction_context()
        # memory body 应被包含（skill name=memory 标签）
        self.assertIn('skill name="memory"', ctx)

    def test_build_instruction_context_with_extra_skill(self):
        loader = self._loader()
        ctx = loader.build_instruction_context(enabled_skills=["coding"])
        self.assertIn('skill name="coding"', ctx)

    def test_build_instruction_context_empty_without_skills(self):
        """没有任何 skill 时返回空字符串。"""
        from claw.skills.loader import SkillsLoader
        loader = SkillsLoader.__new__(SkillsLoader)
        loader._workspace = Path("/tmp/_no_ws")
        loader._user_dir = Path("/tmp/_no_ws/skills")
        # 用一个空的 builtin dir
        loader._BUILTIN_DIR = Path("/tmp/_empty_builtin_xyz")
        ctx = loader.build_instruction_context()
        self.assertEqual(ctx, "")


class TestSkillsLoaderCustom(unittest.TestCase):
    """测试用户 workspace skills 和可用性检测。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _loader(self):
        from claw.skills.loader import SkillsLoader
        return SkillsLoader(workspace=self.ws)

    def test_user_skill_loaded(self):
        _make_skill(
            self.ws / "skills",
            "myskill",
            "My custom skill",
            body="# Custom\nDo something.",
        )
        loader = self._loader()
        names = [s.name for s in loader.list_skills()]
        self.assertIn("myskill", names)

    def test_user_skill_overrides_builtin(self):
        """用户 workspace 中的 memory skill 应覆盖内置版本。"""
        _make_skill(
            self.ws / "skills",
            "memory",
            "User override memory",
            always=True,
            body="# Override\nCustom memory.",
        )
        loader = self._loader()
        body = loader.load_skill("memory")
        self.assertIn("Custom memory", body)

    def test_unavailable_skill_filtered(self):
        """requires.bins 中的命令不存在时，skill 应被过滤。"""
        _make_skill(
            self.ws / "skills",
            "requires_nonexistent_bin",
            "Needs nonexistent_binary_xyz",
            requires_bins=["nonexistent_binary_xyz_9999"],
        )
        loader = self._loader()
        names = [s.name for s in loader.list_skills(filter_unavailable=True)]
        self.assertNotIn("requires_nonexistent_bin", names)

    def test_unavailable_skill_visible_without_filter(self):
        _make_skill(
            self.ws / "skills",
            "requires_nonexistent_bin2",
            "Needs binary",
            requires_bins=["nonexistent_binary_xyz_9999"],
        )
        loader = self._loader()
        names = [s.name for s in loader.list_skills(filter_unavailable=False)]
        self.assertIn("requires_nonexistent_bin2", names)

    def test_load_skills_for_context_format(self):
        _make_skill(
            self.ws / "skills",
            "alpha",
            "Alpha skill",
            body="# Alpha\nDo alpha things.",
        )
        loader = self._loader()
        ctx = loader.load_skills_for_context(["alpha"])
        self.assertIn('<skill name="alpha">', ctx)
        self.assertIn("Do alpha things", ctx)
        self.assertIn("</skill>", ctx)


if __name__ == "__main__":
    unittest.main()
