#!/usr/bin/env python3
"""Validate PMOVES skill sets and print how each harness receives them.

A skill set (skills/<id>/skillset.json) names one source repo at a pinned ref,
the skills it carries, the harnesses that receive them, and the older copies it
replaces. This script is the registry side of that contract:

    skillsets.py validate                       # every skills/*/skillset.json
    skillsets.py plan github                    # PMOVES-skills CLI argv per scope
    skillsets.py plan github --source-root PATH --json

`plan` does not install anything. It prints the argv that a launcher's
projection step (PMOVES.AI pm-skills-project.sh) runs with the PMOVES-skills
CLI, so every harness gets the same skills from the same pinned source.
With --source-root it also checks that the checkout holds every canonical skill
and reports when the checkout's HEAD is not the pinned ref.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / "skills"
SCHEMA_PATH = SKILLS_DIR / "skillset.schema.json"
SKILLSET_FILE = "skillset.json"
CLI_ENV = {"DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"}

try:
    import jsonschema

    HAS_JSONSCHEMA = True
except ImportError:  # pragma: no cover - exercised only without the extra
    HAS_JSONSCHEMA = False


def find_skillsets(skills_dir: Path = SKILLS_DIR) -> list[Path]:
    """Return every skills/<id>/skillset.json, sorted."""
    if not skills_dir.is_dir():
        return []
    return sorted(p for p in skills_dir.glob(f"*/{SKILLSET_FILE}") if p.is_file())


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def validate_skillset(data: dict, schema: dict | None, dir_name: str | None = None) -> list[str]:
    """Schema plus the cross-field rules a JSON schema cannot express."""
    errors: list[str] = []
    if schema is not None and not HAS_JSONSCHEMA:
        # Never report success with the schema's rules (e.g. the full-commit
        # pin) unchecked.
        return [
            "jsonschema is not installed, so the schema cannot be checked "
            "(run with: uv run --with jsonschema ...)"
        ]
    if schema is not None:
        validator = jsonschema.Draft202012Validator(schema)
        for err in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
            where = "/".join(str(p) for p in err.path) or "(root)"
            errors.append(f"schema: {where}: {err.message}")
        if errors:
            return errors

    if dir_name is not None and data.get("id") != dir_name:
        errors.append(f"id {data.get('id')!r} does not match its directory {dir_name!r}")

    names = [s.get("name") for s in data.get("skills", [])]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        errors.append(f"skill names repeat: {', '.join(dupes)}")
    if not any(s.get("status") == "canonical" for s in data.get("skills", [])):
        errors.append("no canonical skill: nothing would be projected")

    agents: dict[str, str] = {}
    for harness, cfg in data.get("harnesses", {}).items():
        agent = cfg.get("skills_cli_agent")
        if agent is None:
            continue
        if agent in agents:
            errors.append(f"harnesses {agents[agent]!r} and {harness!r} share CLI agent {agent!r}")
        agents[agent] = harness

    known = set(names)
    for i, rep in enumerate(data.get("replaces", [])):
        harness = rep.get("harness")
        if harness not in data.get("harnesses", {}):
            errors.append(f"replaces[{i}]: harness {harness!r} is not in harnesses")
        missing = [n for n in rep.get("replaced_by", []) if n not in known]
        if missing:
            errors.append(f"replaces[{i}]: replaced_by names unknown skills: {', '.join(missing)}")
        if rep.get("action") == "wrap" and not rep.get("replaced_by"):
            errors.append(f"replaces[{i}]: a wrap must name the skills it defers to")
        if rep.get("action") == "keep" and rep.get("replaced_by"):
            errors.append(f"replaces[{i}]: a kept copy cannot be replaced_by anything")
    return errors


def validate_all(skills_dir: Path = SKILLS_DIR, schema_path: Path = SCHEMA_PATH) -> list[str]:
    schema = load_json(schema_path) if schema_path.exists() else None
    if schema is None:
        return [f"missing schema {schema_path}"]
    errors: list[str] = []
    for path in find_skillsets(skills_dir):
        try:
            data = load_json(path)
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{path.parent.name}: cannot read {SKILLSET_FILE}: {exc}")
            continue
        for err in validate_skillset(data, schema, path.parent.name):
            errors.append(f"{path.parent.name}: {err}")
    return errors


def git_head(root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def build_plan(
    data: dict,
    source_root: Path | None = None,
    only: list[str] | None = None,
) -> dict:
    """Return the projection plan for one skill set.

    The plan holds one PMOVES-skills CLI argv covering every skills-cli
    harness (the CLI takes one -a per agent), the harnesses that take the set
    natively instead, the skills still waiting to move into the source repo,
    and any problems found in the source checkout.
    """
    source = data["source"]
    if source_root is not None:
        # The skills CLI reads a bare relative path like skills/PMOVES-skills/...
        # as GitHub owner/repo shorthand, so always emit an absolute path.
        source_root = Path(source_root).absolute()
    canonical = [s["name"] for s in data["skills"] if s["status"] == "canonical"]
    pending = [s["name"] for s in data["skills"] if s["status"] == "adopt"]

    harnesses = data["harnesses"]
    if only:
        unknown = [h for h in only if h not in harnesses]
        if unknown:
            raise KeyError(f"unknown harness: {', '.join(unknown)}")
        harnesses = {h: harnesses[h] for h in only}

    cli = {h: c for h, c in harnesses.items() if c["delivery"] == "skills-cli"}
    native = {h: c for h, c in harnesses.items() if c["delivery"] == "native"}

    src_arg = (
        str(source_root / source["skills_path"])
        if source_root
        else f"$SKILLS_ROOT/{source['skills_path']}"
    )
    argv: list[str] = ["add", src_arg]
    for name in canonical:
        argv += ["-s", name]
    for cfg in cli.values():
        argv += ["-a", cfg["skills_cli_agent"]]
    argv += ["--copy", "-y"]
    if data["scope"] == "global":
        argv.append("-g")

    problems: list[str] = []
    warnings: list[str] = []
    head = None
    if source_root is not None:
        skills_root = source_root / source["skills_path"]
        for name in canonical:
            if not (skills_root / name / "SKILL.md").is_file():
                problems.append(f"{name}: no SKILL.md under {skills_root}")
        head = git_head(source_root)
        if head is None:
            warnings.append(f"{source_root} is not a git checkout; cannot compare to the pin")
        elif head != source["ref"]:
            warnings.append(f"{source_root} is at {head[:12]}, the set pins {source['ref'][:12]}")

    dir_key = "global_dir" if data["scope"] == "global" else "project_dir"
    return {
        "id": data["id"],
        "source": {"repo": source["repo"], "ref": source["ref"], "head": head},
        "scope": data["scope"],
        "skills": canonical,
        "pending_adoption": pending,
        "cli": {"env": dict(CLI_ENV), "argv": argv if cli else []},
        "targets": {h: c[dir_key] for h, c in cli.items()},
        "native": {h: c["native_plugin"] for h, c in native.items()},
        "problems": problems,
        "warnings": warnings,
    }


def _shell_arg(arg: str) -> str:
    """Quote one argv item for display, keeping $SKILLS_ROOT expandable."""
    if arg.startswith("$SKILLS_ROOT/"):
        rest = arg[len("$SKILLS_ROOT/") :]
        if shlex.quote(rest) == rest:
            return f'"$SKILLS_ROOT/{rest}"'
        return '"$SKILLS_ROOT/"' + shlex.quote(rest)
    return shlex.quote(arg)


def format_plan(plan: dict) -> str:
    lines = [
        f"skill set {plan['id']}: {len(plan['skills'])} skills from "
        f"{plan['source']['repo']}@{plan['source']['ref'][:12]} ({plan['scope']})",
        "  skills: " + ", ".join(plan["skills"]),
    ]
    if plan["pending_adoption"]:
        lines.append("  waiting to move into the source: " + ", ".join(plan["pending_adoption"]))
    if plan["cli"]["argv"]:
        env = " ".join(f"{k}={shlex.quote(str(v))}" for k, v in plan["cli"]["env"].items())
        lines.append(f"  run: {env} skills " + " ".join(_shell_arg(a) for a in plan["cli"]["argv"]))
    for harness, target in plan["targets"].items():
        lines.append(f"    {harness} -> {target}")
    for harness, plugin in plan["native"].items():
        lines.append(f"    {harness} -> native plugin {plugin['repo']}:{plugin['path']}")
    for w in plan["warnings"]:
        lines.append(f"  WARN {w}")
    for p in plan["problems"]:
        lines.append(f"  ERROR {p}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="validate every skills/*/skillset.json")
    p_plan = sub.add_parser("plan", help="print how each harness receives a skill set")
    p_plan.add_argument("id", help="skill set id (directory under skills/)")
    p_plan.add_argument(
        "--source-root",
        dest="source_root",
        type=Path,
        help="local checkout of the set's source repo",
    )
    p_plan.add_argument("--harness", action="append", help="limit to these harnesses")
    p_plan.add_argument("--json", action="store_true", help="print the plan as JSON")
    p_plan.add_argument("--skills-dir", type=Path, default=SKILLS_DIR, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.cmd == "validate":
        errors = validate_all()
        for err in errors:
            print(f"ERROR {err}", file=sys.stderr)
        count = len(find_skillsets())
        if errors:
            return 1
        print(f"skill sets OK ({count})")
        return 0

    path = args.skills_dir / args.id / SKILLSET_FILE
    if not path.is_file():
        print(f"ERROR no skill set {args.id!r} at {path}", file=sys.stderr)
        return 2
    data = load_json(path)
    # Without the schema, validate_skillset skips the schema rules (the full-commit
    # pin among them), so a plan would pass a manifest that validate rejects.
    if not SCHEMA_PATH.exists():
        print(f"ERROR missing schema {SCHEMA_PATH}", file=sys.stderr)
        return 1
    schema = load_json(SCHEMA_PATH)
    errors = validate_skillset(data, schema, args.id)
    if errors:
        for err in errors:
            print(f"ERROR {err}", file=sys.stderr)
        return 1
    try:
        plan = build_plan(data, args.source_root, args.harness)
    except KeyError as exc:
        print(f"ERROR {exc.args[0]}", file=sys.stderr)
        return 2
    print(json.dumps(plan, indent=2) if args.json else format_plan(plan))
    return 1 if plan["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
