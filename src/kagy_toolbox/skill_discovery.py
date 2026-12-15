"""Discover, inspect, validate, and install Antigravity skills across all scopes."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path

from kagy_toolbox.env_detect import AntigravityEnv

WORKSPACE_SKILL_ROOTS = (
    (".agents", "skills"),
    (".agent", "skills"),
    ("_agents", "skills"),
    ("_agent", "skills"),
)
EXTRA_SUBDIRS = ("scripts", "references", "examples", "resources")


@dataclass(frozen=True)
class SkillInfo:
    """Metadata and validation state of a discovered Antigravity skill."""

    name: str
    description: str
    scope: str
    source_label: str
    priority: int
    skill_dir: Path
    skill_md_path: Path
    extras: list[str] = field(default_factory=list)
    shadowed_by: str | None = None
    issues: list[str] = field(default_factory=list)


def _strip_quotes(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
        return val[1:-1]
    return val


def _fold_block_lines(lines: list[str], folded: bool) -> str:
    if not lines:
        return ""
    indents = [len(ln) - len(ln.lstrip(" ")) for ln in lines if ln.strip()]
    base_indent = min(indents) if indents else 0
    stripped = [ln[base_indent:] if len(ln) >= base_indent else ln.lstrip(" ") for ln in lines]

    if not folded:
        return "\n".join(stripped).strip()

    paragraphs: list[str] = []
    buf: list[str] = []
    for ln in stripped:
        if not ln.strip():
            if buf:
                paragraphs.append(" ".join(buf))
                buf = []
        else:
            buf.append(ln.strip())
    if buf:
        paragraphs.append(" ".join(buf))
    return "\n".join(paragraphs).strip()


def parse_skill_frontmatter(text: str) -> tuple[dict[str, str], list[str]]:
    """Parse YAML frontmatter from SKILL.md using only the Python standard library."""
    issues: list[str] = []
    cleaned = text.lstrip("\ufeff")
    lines = cleaned.splitlines()

    if not lines or lines[0].strip() != "---":
        issues.append("缺少 YAML frontmatter 起始标记 `---`")
        return {}, issues

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        issues.append("YAML frontmatter 未闭合（缺少结束标记 `---`）")
        return {}, issues

    fm_lines = lines[1:end_idx]
    meta: dict[str, str] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue

        if ":" not in line or line[0].isspace():
            i += 1
            continue

        key, raw_val = line.split(":", 1)
        key = key.strip()
        val_part = raw_val.strip()

        if val_part in (">", ">-", "|", "|-"):
            folded = val_part.startswith(">")
            block: list[str] = []
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if nxt.strip() == "" or nxt[0].isspace():
                    block.append(nxt)
                    i += 1
                else:
                    break
            meta[key] = _fold_block_lines(block, folded=folded)
            continue

        meta[key] = _strip_quotes(val_part)
        i += 1

    if not meta.get("name"):
        issues.append("frontmatter 缺少必填字段 `name`")
    if not meta.get("description"):
        issues.append("frontmatter 缺少必填字段 `description`")

    return meta, issues


def _iter_workspace_ancestors(start_dir: Path, max_depth: int = 8) -> list[Path]:
    ancestors: list[Path] = []
    cur = start_dir.resolve()
    for _ in range(max_depth):
        ancestors.append(cur)
        if (cur / ".git").exists():
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return ancestors


def _scan_skills_root(
    skills_root: Path,
    *,
    scope: str,
    source_label: str,
    priority: int,
    seen_dirs: set[Path],
) -> list[SkillInfo]:
    if not skills_root.is_dir():
        return []

    found: list[SkillInfo] = []
    for entry in sorted(skills_root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            continue

        resolved = entry.resolve()
        if resolved in seen_dirs:
            continue
        seen_dirs.add(resolved)

        try:
            text = skill_md.read_text(encoding="utf-8", errors="replace")
            meta, issues = parse_skill_frontmatter(text)
        except OSError as exc:
            meta, issues = {}, [f"无法读取 SKILL.md: {exc}"]

        name = meta.get("name") or entry.name
        desc = meta.get("description") or ""
        extras = [sub for sub in EXTRA_SUBDIRS if (entry / sub).is_dir()]

        found.append(
            SkillInfo(
                name=name,
                description=desc,
                scope=scope,
                source_label=source_label,
                priority=priority,
                skill_dir=entry,
                skill_md_path=skill_md,
                extras=extras,
                issues=issues,
            )
        )
    return found


def discover_skills(
    env: AntigravityEnv,
    *,
    workspace_dir: Path | None = None,
    include_builtin: bool = True,
) -> list[SkillInfo]:
    """Discover skills across workspace, global, plugin, and built-in scopes."""
    seen_dirs: set[Path] = set()
    collected: list[SkillInfo] = []

    ws_start = (workspace_dir or env.cwd).expanduser()
    if ws_start.exists():
        for idx, ancestor in enumerate(_iter_workspace_ancestors(ws_start)):
            for root_parts in WORKSPACE_SKILL_ROOTS:
                root = ancestor.joinpath(*root_parts)
                collected.extend(
                    _scan_skills_root(
                        root,
                        scope="workspace",
                        source_label=f"workspace:{ancestor.name or str(ancestor)}/{root_parts[0]}",
                        priority=10 + idx,
                        seen_dirs=seen_dirs,
                    )
                )

    collected.extend(
        _scan_skills_root(
            env.global_skills_dir,
            scope="global",
            source_label="global:config/skills",
            priority=20,
            seen_dirs=seen_dirs,
        )
    )
    collected.extend(
        _scan_skills_root(
            env.legacy_skills_dir,
            scope="legacy_global",
            source_label="legacy:antigravity/skills",
            priority=25,
            seen_dirs=seen_dirs,
        )
    )

    if env.plugins_dir.is_dir():
        for plugin_dir in sorted(env.plugins_dir.iterdir(), key=lambda p: p.name.lower()):
            if not plugin_dir.is_dir():
                continue
            collected.extend(
                _scan_skills_root(
                    plugin_dir / "skills",
                    scope="plugin",
                    source_label=f"plugin:{plugin_dir.name}",
                    priority=30,
                    seen_dirs=seen_dirs,
                )
            )

    if include_builtin:
        collected.extend(
            _scan_skills_root(
                env.builtin_desktop_skills_dir,
                scope="builtin_desktop",
                source_label="builtin:desktop",
                priority=40,
                seen_dirs=seen_dirs,
            )
        )
        collected.extend(
            _scan_skills_root(
                env.builtin_cli_skills_dir,
                scope="builtin_cli",
                source_label="builtin:cli",
                priority=45,
                seen_dirs=seen_dirs,
            )
        )

    # Mark lower-priority duplicate skill names as shadowed
    collected.sort(key=lambda s: (s.priority, s.name.lower()))
    winners: dict[str, SkillInfo] = {}
    final_list: list[SkillInfo] = []
    for skill in collected:
        key = skill.name.strip().lower()
        if key in winners:
            winner = winners[key]
            final_list.append(replace(skill, shadowed_by=f"{winner.scope} ({winner.source_label})"))
        else:
            winners[key] = skill
            final_list.append(skill)

    return final_list


def search_skills(skills: list[SkillInfo], query: str) -> list[SkillInfo]:
    """Case-insensitive search across skill name, description, scope, and source."""
    q = query.strip().lower()
    if not q:
        return list(skills)
    return [
        s
        for s in skills
        if q in s.name.lower()
        or q in s.description.lower()
        or q in s.source_label.lower()
        or q in s.scope.lower()
    ]


def install_local_skill(source_dir: Path, target_skills_root: Path, *, overwrite: bool = False) -> Path:
    """Copy a local skill directory containing SKILL.md into target_skills_root."""
    src = source_dir.expanduser().resolve()
    if not src.is_dir() or not (src / "SKILL.md").is_file():
        raise ValueError(f"无效的 Skill 目录（缺少 SKILL.md）: {src}")

    target_skills_root.mkdir(parents=True, exist_ok=True)
    dst = target_skills_root / src.name
    if dst.exists():
        if not overwrite:
            raise FileExistsError(f"目标目录已存在同名 Skill: {dst}")
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return dst
