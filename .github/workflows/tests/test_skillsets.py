"""Tests for PMOVES skill sets (skills/*/skillset.json) and skillsets.py."""

import copy
import json
import subprocess

import pytest

import skillsets
from registry_utils import should_skip_dir


def _schema() -> dict:
    return skillsets.load_json(skillsets.SCHEMA_PATH)


def _minimal() -> dict:
    return {
        "id": "demo",
        "description": "demo set",
        "source": {
            "repo": "POWERFULMOVES/PMOVES-skills",
            "branch": "main",
            "ref": "0" * 40,
            "skills_path": "skills/github",
        },
        "scope": "global",
        "skills": [
            {"name": "alpha", "status": "canonical", "purpose": "a"},
            {
                "name": "beta",
                "status": "adopt",
                "purpose": "b",
                "adopt_from": {"repo": "POWERFULMOVES/other", "path": "skills/beta"},
            },
        ],
        "harnesses": {
            "claude-code": {
                "delivery": "skills-cli",
                "skills_cli_agent": "claude-code",
                "project_dir": ".claude/skills",
                "global_dir": "~/.claude/skills",
            },
            "codex": {
                "delivery": "skills-cli",
                "skills_cli_agent": "codex",
                "project_dir": ".agents/skills",
                "global_dir": "~/.codex/skills",
            },
            "agent-zero": {
                "delivery": "native",
                "native_plugin": {"repo": "POWERFULMOVES/PMOVES-a0-plugins", "path": "plugins/x"},
            },
        },
        "replaces": [
            {
                "copy": {"repo": "POWERFULMOVES/PMOVES.AI", "path": ".claude/skills/old"},
                "harness": "claude-code",
                "action": "retire",
                "replaced_by": ["alpha"],
            }
        ],
    }


class TestRepoSkillsets:
    def test_repo_skillsets_validate(self):
        assert skillsets.find_skillsets(), "expected at least one skills/*/skillset.json"
        assert skillsets.validate_all() == []

    def test_github_set_sources_from_skills_catalog(self):
        data = skillsets.load_json(skillsets.SKILLS_DIR / "github" / "skillset.json")
        assert data["source"]["repo"] == "POWERFULMOVES/PMOVES-skills"
        assert data["source"]["skills_path"] == "skills/github"
        canonical = {s["name"] for s in data["skills"] if s["status"] == "canonical"}
        assert {"github-pr-workflow", "github-issues", "github-auth"} <= canonical

    def test_archon_skills_are_kept_with_archon(self):
        data = skillsets.load_json(skillsets.SKILLS_DIR / "github" / "skillset.json")
        archon = [r for r in data["replaces"] if r["copy"]["repo"] == "POWERFULMOVES/PMOVES-Archon"]
        assert archon and all(r["action"] == "keep" for r in archon)

    def test_skills_dir_is_not_an_agent_entry(self):
        assert should_skip_dir("skills")


class TestValidate:
    def test_minimal_is_valid(self):
        assert skillsets.validate_skillset(_minimal(), _schema(), "demo") == []

    def test_id_must_match_directory(self):
        errors = skillsets.validate_skillset(_minimal(), _schema(), "other")
        assert any("does not match its directory" in e for e in errors)

    def test_ref_must_be_full_sha(self):
        data = _minimal()
        data["source"]["ref"] = "main"
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any(e.startswith("schema: source/ref") for e in errors)

    def test_path_traversal_rejected(self):
        data = _minimal()
        data["harnesses"]["codex"]["project_dir"] = "../escape"
        assert skillsets.validate_skillset(data, _schema(), "demo")

    def test_adopt_needs_adopt_from(self):
        data = _minimal()
        del data["skills"][1]["adopt_from"]
        assert skillsets.validate_skillset(data, _schema(), "demo")

    def test_native_needs_plugin(self):
        data = _minimal()
        del data["harnesses"]["agent-zero"]["native_plugin"]
        assert skillsets.validate_skillset(data, _schema(), "demo")

    def test_duplicate_skill_names(self):
        data = _minimal()
        data["skills"].append(copy.deepcopy(data["skills"][0]))
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any("repeat" in e for e in errors)

    def test_replaced_by_must_name_a_skill(self):
        data = _minimal()
        data["replaces"][0]["replaced_by"] = ["nope"]
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any("unknown skills: nope" in e for e in errors)

    def test_replaces_harness_must_exist(self):
        data = _minimal()
        data["replaces"][0]["harness"] = "ghost"
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any("'ghost' is not in harnesses" in e for e in errors)

    def test_keep_cannot_be_replaced(self):
        data = _minimal()
        data["replaces"][0]["action"] = "keep"
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any("kept copy" in e for e in errors)

    def test_wrap_must_name_targets(self):
        data = _minimal()
        data["replaces"][0].update(action="wrap", replaced_by=[])
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any("wrap must name" in e for e in errors)

    def test_shared_cli_agent(self):
        data = _minimal()
        data["harnesses"]["codex"]["skills_cli_agent"] = "claude-code"
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any("share CLI agent" in e for e in errors)

    def test_needs_a_canonical_skill(self):
        data = _minimal()
        data["skills"] = [data["skills"][1]]
        data["replaces"] = []
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert any("no canonical skill" in e for e in errors)


class TestPlan:
    def test_argv_projects_canonical_only(self):
        plan = skillsets.build_plan(_minimal())
        argv = plan["cli"]["argv"]
        assert argv[:2] == ["add", "$SKILLS_ROOT/skills/github"]
        assert argv[2:4] == ["-s", "alpha"]
        assert "beta" not in argv
        assert plan["pending_adoption"] == ["beta"]
        assert argv.count("-a") == 2
        assert argv[-3:] == ["--copy", "-y", "-g"]
        assert plan["targets"] == {"claude-code": "~/.claude/skills", "codex": "~/.codex/skills"}
        assert set(plan["native"]) == {"agent-zero"}
        assert plan["cli"]["env"] == {"DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"}

    def test_project_scope_uses_project_dirs(self):
        data = _minimal()
        data["scope"] = "project"
        plan = skillsets.build_plan(data)
        assert "-g" not in plan["cli"]["argv"]
        assert plan["targets"]["codex"] == ".agents/skills"

    def test_harness_filter(self):
        plan = skillsets.build_plan(_minimal(), only=["codex"])
        assert plan["targets"] == {"codex": "~/.codex/skills"}
        assert plan["native"] == {}

    def test_unknown_harness(self):
        with pytest.raises(KeyError):
            skillsets.build_plan(_minimal(), only=["ghost"])

    def test_source_root_checks_skills_and_pin(self, tmp_path):
        (tmp_path / "skills" / "github" / "alpha").mkdir(parents=True)
        plan = skillsets.build_plan(_minimal(), source_root=tmp_path)
        assert plan["problems"] == [f"alpha: no SKILL.md under {tmp_path / 'skills/github'}"]
        (tmp_path / "skills" / "github" / "alpha" / "SKILL.md").write_text(
            "---\nname: alpha\n---\n"
        )
        plan = skillsets.build_plan(_minimal(), source_root=tmp_path)
        assert plan["problems"] == []
        assert plan["cli"]["argv"][1] == str(tmp_path / "skills/github")

    def test_pin_drift_is_a_warning(self, tmp_path):
        skill = tmp_path / "skills" / "github" / "alpha"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: alpha\n---\n")
        git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
        plan = skillsets.build_plan(_minimal(), source_root=tmp_path)
        assert plan["problems"] == []
        assert len(plan["warnings"]) == 1 and "pins 000000000000" in plan["warnings"][0]


class TestCli:
    def test_validate_command(self, capsys):
        assert skillsets.main(["validate"]) == 0
        assert "skill sets OK" in capsys.readouterr().out

    def test_plan_json(self, capsys):
        assert skillsets.main(["plan", "github", "--json"]) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["source"]["repo"] == "POWERFULMOVES/PMOVES-skills"
        assert "agent-zero" in plan["native"]

    def test_plan_unknown_set(self, capsys):
        assert skillsets.main(["plan", "nope"]) == 2

    def test_plan_fails_without_schema(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(skillsets, "SCHEMA_PATH", tmp_path / "missing.schema.json")
        assert skillsets.main(["plan", "github"]) == 1
        assert "missing schema" in capsys.readouterr().err

    def test_plan_from_temp_skills_dir(self, tmp_path, capsys):
        set_dir = tmp_path / "demo"
        set_dir.mkdir()
        (set_dir / "skillset.json").write_text(json.dumps(_minimal()))
        assert skillsets.main(["plan", "demo", "--skills-dir", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert "waiting to move into the source: beta" in out
        assert "agent-zero -> native plugin" in out


class TestReviewFixes:
    @pytest.mark.parametrize("bad", ["C:/escape", "..\\escape", "a\\b", "/abs"])
    def test_relpath_rejects_windows_and_absolute(self, bad):
        data = _minimal()
        data["source"]["skills_path"] = bad
        assert skillsets.validate_skillset(data, _schema(), "demo")

    def test_relpath_keeps_ordinary_paths(self):
        data = _minimal()
        data["source"]["skills_path"] = "skills/github"
        assert skillsets.validate_skillset(data, _schema(), "demo") == []

    def test_no_success_without_jsonschema(self, monkeypatch):
        monkeypatch.setattr(skillsets, "HAS_JSONSCHEMA", False)
        data = _minimal()
        data["source"]["ref"] = "main"
        errors = skillsets.validate_skillset(data, _schema(), "demo")
        assert errors and "jsonschema" in errors[0]

    def test_relative_source_root_is_made_absolute(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        plan = skillsets.build_plan(_minimal(), source_root=skillsets.Path("skills/PMOVES-skills"))
        assert plan["cli"]["argv"][1] == str(tmp_path / "skills/PMOVES-skills/skills/github")

    def test_displayed_command_keeps_argument_boundaries(self, tmp_path):
        root = tmp_path / "catalog checkout"
        text = skillsets.format_plan(skillsets.build_plan(_minimal(), source_root=root))
        assert f"skills add '{root}/skills/github'" in text

    def test_displayed_command_keeps_skills_root_expandable(self):
        text = skillsets.format_plan(skillsets.build_plan(_minimal()))
        assert 'skills add "$SKILLS_ROOT/skills/github"' in text
