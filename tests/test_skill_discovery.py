"""Unit tests for kagy_toolbox.skill_discovery."""

from __future__ import annotations

from pathlib import Path

from kagy_toolbox.env_detect import detect_environment
from kagy_toolbox.skill_discovery import (
    discover_skills,
    install_local_skill,
    parse_skill_frontmatter,
    search_skills,
)


def _write_skill(root: Path, folder: str, content: str) -> Path:
    d = root / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(content, encoding="utf-8")
    return d


def test_parse_multiline_folded_frontmatter() -> None:
    md = """---
name: sample-skill
description: >-
  First line of description
  second line of description.
---

# Body
"""
    meta, issues = parse_skill_frontmatter(md)
    assert issues == []
    assert meta["name"] == "sample-skill"
    assert meta["description"] == "First line of description second line of description."


def test_parse_invalid_frontmatter_reports_issues() -> None:
    meta, issues = parse_skill_frontmatter("# No frontmatter here\n")
    assert meta == {}
    assert issues

    meta2, issues2 = parse_skill_frontmatter("---\nname: only-name\n---\n")
    assert meta2["name"] == "only-name"
    assert any("description" in msg for msg in issues2)


def test_discover_skills_precedence_and_shadowing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ws = tmp_path / "repo"
    (ws / ".git").mkdir(parents=True)
    subdir = ws / "packages" / "app"
    subdir.mkdir(parents=True)

    _write_skill(
        ws / ".agents" / "skills",
        "dup-skill",
        "---\nname: dup-skill\ndescription: workspace override\n---\n",
    )
    _write_skill(
        home / ".gemini" / "config" / "skills",
        "dup-skill",
        "---\nname: dup-skill\ndescription: global version\n---\n",
    )
    _write_skill(
        home / ".gemini" / "config" / "plugins" / "demo-plugin" / "skills",
        "plug-skill",
        "---\nname: plug-skill\ndescription: from plugin\n---\n",
    )
    builtin_dir = _write_skill(
        home / ".gemini" / "antigravity" / "builtin" / "skills",
        "core-guide",
        "---\nname: core-guide\ndescription: builtin desktop skill\n---\n",
    )
    (builtin_dir / "references").mkdir()

    env = detect_environment(
        os_name="linux",
        home_dir=home,
        cwd=subdir,
        check_running=False,
        python_cmd="python3",
    )

    skills = discover_skills(env, include_builtin=True)
    by_scope = [(s.name, s.scope, s.shadowed_by) for s in skills]

    assert ("dup-skill", "workspace", None) in by_scope
    global_dup = next(s for s in skills if s.name == "dup-skill" and s.scope == "global")
    assert global_dup.shadowed_by is not None and "workspace" in global_dup.shadowed_by

    core = next(s for s in skills if s.name == "core-guide")
    assert core.extras == ["references"]

    hits = search_skills(skills, "plugin")
    assert [h.name for h in hits] == ["plug-skill"]


def test_install_local_skill(tmp_path: Path) -> None:
    src = _write_skill(
        tmp_path / "incoming",
        "my-helper",
        "---\nname: my-helper\ndescription: helper skill\n---\n",
    )
    target_root = tmp_path / "target_skills"
    installed = install_local_skill(src, target_root)
    assert (installed / "SKILL.md").is_file()
