#!/usr/bin/env python3
"""校验 skills 仓库中的 SKILL.md 合法性与资源引用。"""

import ast
import subprocess
import re
import shutil
import sys
from pathlib import Path

try:
    import yaml
except ImportError as exc:
    raise SystemExit(
        "error: frontmatter 校验需要 PyYAML，请先运行 "
        "python3 -m pip install -r requirements-dev.txt"
    ) from exc

NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONTMATTER_PATTERN = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.S)
LINK_PATTERN = re.compile(r"\]\(([^)]+)\)")
BACKTICK_PATH_PATTERN = re.compile(r"`((?:scripts|references|assets)/[^`\s]+)`")


def configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def parse_frontmatter_block(text):
    try:
        result = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(result, dict):
        raise ValueError("frontmatter 顶层必须是映射")
    return result


def check_skill(skill_dir):
    errors = []
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return ["缺少 SKILL.md"]
    text = skill_md.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    match = FRONTMATTER_PATTERN.match(text)
    if not match:
        return ["SKILL.md 缺少合法的 YAML frontmatter"]
    try:
        frontmatter = parse_frontmatter_block(match.group(1))
    except ValueError as exc:
        return [f"SKILL.md frontmatter 不是合法 YAML: {exc}"]
    name = frontmatter.get("name", "")
    description = frontmatter.get("description", "")
    if name != skill_dir.name:
        errors.append(f"name '{name}' 与目录名 '{skill_dir.name}' 不一致")
    if not NAME_PATTERN.match(name) or len(name) > 64:
        errors.append(f"name '{name}' 不符合规范")
    if not description or len(description) > 1024:
        errors.append("description 不能为空且长度不能超过 1024")
    body = text[match.end():]
    if len(body.splitlines()) > 500:
        errors.append("SKILL.md 正文超过 500 行，应下沉到 references/")
    for target in set(LINK_PATTERN.findall(body) + BACKTICK_PATH_PATTERN.findall(body)):
        if "://" in target or target.startswith("#") or "*" in target or "..." in target:
            continue
        path = (skill_dir / target.split("#")[0]).resolve()
        if not path.exists():
            errors.append(f"引用不存在: {target}")
    for script in sorted((skill_dir / "scripts").glob("*")):
        if script.suffix == ".py":
            try:
                ast.parse(script.read_text(encoding="utf-8"))
            except SyntaxError as exc:
                errors.append(f"{script.name} 语法错误: {exc}")
        elif script.suffix == ".mjs" and shutil.which("node"):
            if subprocess.run(["node", "--check", str(script)], capture_output=True).returncode != 0:
                errors.append(f"{script.name} 语法错误")
    return errors


def main():
    configure_stdio()
    root = Path(__file__).resolve().parent.parent
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        print("error: 缺少 skills/ 目录", file=sys.stderr)
        return 1
    skill_dirs = sorted(path for path in skills_dir.iterdir() if path.is_dir())
    if not skill_dirs:
        print("error: skills/ 下没有任何 skill", file=sys.stderr)
        return 1
    errors = []
    seen = set()
    for skill_dir in skill_dirs:
        if skill_dir.name in seen:
            errors.append(f"重复 skill 名: {skill_dir.name}")
        seen.add(skill_dir.name)
        errors.extend(f"{skill_dir.name}: {message}" for message in check_skill(skill_dir))
    if errors:
        for error in errors:
            print("error: " + error, file=sys.stderr)
        return 1
    print(f"OK: 校验通过，共 {len(skill_dirs)} 个 skill")
    return 0


if __name__ == "__main__":
    sys.exit(main())
