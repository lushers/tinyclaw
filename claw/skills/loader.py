"""
claw/skills/loader.py - Skill（技能）加载器

Skill 是面向 Agent 的 Markdown 知识文档，告诉 Agent 如何使用已有工具完成特定领域任务。
不同于代码插件，Skill 是"给 Agent 读的文档"。

渐进式加载（三级披露）：
  Level 1 — 摘要（始终在 context）：所有 skill 的 name + description
  Level 2 — 正文（按需加载）：SKILL.md 的完整 body 内容
  Level 3 — 附属文件（Agent 自行 read_file）：SKILL.md 中引用的脚本/文档

Skill 文件格式（YAML frontmatter + Markdown body）：
  ---
  name: github
  description: "操作 GitHub 仓库"
  always: false
  metadata:
    nanobot:
      emoji: "🐙"
      requires:
        bins: ["gh"]
        env: ["GITHUB_TOKEN"]
  ---
  # GitHub Skill
  ...

优先级：{CLAW_WORKSPACE}/skills/{name}/SKILL.md > 内置 skills
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)


@dataclass
class SkillRequirements:
    bins: list[str] = field(default_factory=list)
    env: list[str] = field(default_factory=list)


@dataclass
class SkillMeta:
    name: str
    description: str
    always: bool = False
    emoji: str = ""
    requires: SkillRequirements = field(default_factory=SkillRequirements)
    path: Optional[Path] = None

    def is_available(self) -> bool:
        for b in self.requires.bins:
            if not shutil.which(b):
                return False
        for e in self.requires.env:
            if not os.environ.get(e):
                return False
        return True


def _parse_frontmatter(path: Path) -> tuple[dict, str]:
    """解析 YAML frontmatter，返回 (meta_dict, body_text)。"""
    try:
        import yaml as _yaml
    except ImportError:
        return {}, path.read_text(encoding="utf-8")

    text = path.read_text(encoding="utf-8")
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    try:
        meta = _yaml.safe_load(m.group(1)) or {}
    except Exception:
        meta = {}
    body = text[m.end():]
    return meta, body


class SkillsLoader:
    """
    加载并管理 Skill 知识包。

    搜索路径（用户 > 内置，同名 skill 用户版优先）：
      1. {CLAW_WORKSPACE}/skills/{name}/SKILL.md
      2. {package}/skills/builtin/{name}/SKILL.md
    """

    _BUILTIN_DIR = Path(__file__).parent / "builtin"

    def __init__(self, workspace: Optional[Path] = None) -> None:
        self._workspace = workspace or Path(
            os.environ.get("CLAW_WORKSPACE", Path.cwd())
        )
        self._user_dir = self._workspace / "skills"

    # ── 扫描 ──────────────────────────────────────────────────────────────────

    def _iter_skill_paths(self):
        """按优先级 yield (name, Path) 去重。"""
        seen: set[str] = set()
        for base in (self._user_dir, self._BUILTIN_DIR):
            if not base.exists():
                continue
            for skill_dir in sorted(base.iterdir()):
                skill_file = skill_dir / "SKILL.md"
                if skill_dir.is_dir() and skill_file.exists():
                    name = skill_dir.name
                    if name not in seen:
                        seen.add(name)
                        yield name, skill_file

    # ── 公开 API ──────────────────────────────────────────────────────────────

    def list_skills(self, filter_unavailable: bool = True) -> list[SkillMeta]:
        """返回所有（可用的）skill 元数据列表。"""
        result: list[SkillMeta] = []
        for name, path in self._iter_skill_paths():
            meta, _ = _parse_frontmatter(path)
            nb = meta.get("metadata", {}).get("nanobot", {})
            raw_req = nb.get("requires", {})
            req = SkillRequirements(
                bins=raw_req.get("bins", []),
                env=raw_req.get("env", []),
            )
            skill = SkillMeta(
                name=meta.get("name", name),
                description=meta.get("description", ""),
                always=bool(meta.get("always", False)),
                emoji=nb.get("emoji", ""),
                requires=req,
                path=path,
            )
            if filter_unavailable and not skill.is_available():
                continue
            result.append(skill)
        return result

    def load_skill(self, name: str) -> Optional[str]:
        """返回指定 skill 的 body 文本（Level 2），找不到返回 None。"""
        for skill_name, path in self._iter_skill_paths():
            if skill_name == name:
                _, body = _parse_frontmatter(path)
                return body.strip()
        return None

    def get_always_skills(self) -> list[str]:
        """返回所有标记 always: true 且可用的 skill 名称。"""
        return [s.name for s in self.list_skills() if s.always]

    def build_skills_summary(self) -> str:
        """Level 1：所有可用 skill 的摘要列表（适合放在 system prompt 开头）。"""
        skills = self.list_skills()
        if not skills:
            return ""
        lines = ["<available_skills>"]
        for s in skills:
            prefix = s.emoji + " " if s.emoji else ""
            lines.append(f"- **{prefix}{s.name}**: {s.description}")
        lines.append("</available_skills>")
        return "\n".join(lines)

    def load_skills_for_context(self, names: list[str]) -> str:
        """Level 2：将指定 skill 的完整 SKILL.md body 格式化为 context 字符串。"""
        parts: list[str] = []
        for name in names:
            content = self.load_skill(name)
            if content:
                parts.append(f'<skill name="{name}">\n{content}\n</skill>')
        return "\n\n".join(parts)

    def build_instruction_context(
        self,
        enabled_skills: Optional[list[str]] = None,
    ) -> str:
        """
        构建完整 skill context 字符串，用于追加到 Agent instruction。

        包含：
          - Level 1：所有可用 skill 的摘要
          - Level 2：always=true 的 skill + enabled_skills 的完整内容
        """
        parts: list[str] = []

        summary = self.build_skills_summary()
        if summary:
            parts.append(summary)

        to_load: set[str] = set(self.get_always_skills())
        if enabled_skills:
            to_load.update(enabled_skills)

        if to_load:
            full = self.load_skills_for_context(sorted(to_load))
            if full:
                parts.append(full)

        return "\n\n".join(parts)
