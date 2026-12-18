# Skill sets

The agent entries in this registry say how to launch each harness. The skill
sets here say which skills every harness gets, and where those skills come
from, so the same job is not copied into each harness by hand.

Each set is `skills/<id>/skillset.json`, checked against
[`skillset.schema.json`](skillset.schema.json). A set names:

- **source**: one repo at a pinned commit. The skills are read from there and
  nowhere else.
- **scope**: `global` installs into each harness's user-level skills dir;
  `project` into the repo's per-harness dir.
- **skills**: `canonical` skills live in the source now and are installed.
  `adopt` skills belong in the set but have not moved into the source yet, so
  nothing is installed for them.
- **harnesses**: per harness, how it receives the set. `skills-cli` harnesses
  get copies through the PMOVES-skills CLI (fork of vercel-labs/skills, which
  knows every harness's skills dir). `native` harnesses, such as Agent Zero,
  take their own plugin format and are listed with that plugin.
- **replaces**: the older copies of the same job, each marked `retire`
  (remove once the set is installed), `wrap` (keep a thin native entry that
  defers to the set) or `keep` (PMOVES-specific, not a copy).

## Sets

| Set | Source | Skills |
| --- | --- | --- |
| [`github`](github/skillset.json) | PMOVES-Archon, `PMOVES.AI-Edition-Hardened` | `archon-cli`, `triage`, `release`; `github` waiting to move in |

### Why GitHub work comes from Archon

Archon already runs GitHub work as workflows (fix an issue, review a PR,
resolve conflicts, sync with main, release) and its forge adapter reports
whether each GitHub write was applied and read back. Its skill resolver reads
`.agents/skills` and `.claude/skills`, at project and user level, so an Archon
run sees the same skills a harness does. Before this set, the same gh playbook
lived in four places outside Archon (a Claude skill, Claude slash commands, a
Hermes skill and an Agent Zero plugin), and Crush, Codex, OpenCode and Kimi
had none.

The general `gh` skill (`github`) is the Hermes one today. It is marked
`adopt`: it moves into PMOVES-Archon's `.claude/skills/github`, and from then
on Hermes receives it back through this set like every other harness.

## Tooling

```bash
# Validate every set (also runs in CI through tests/test_skillsets.py)
uv run --with jsonschema .github/workflows/skillsets.py validate

# Show how each harness receives a set
uv run --with jsonschema .github/workflows/skillsets.py plan github

# Check a local Archon checkout and print the exact install command,
# as JSON for a launcher's projection step
uv run --with jsonschema .github/workflows/skillsets.py plan github \
  --archon-root /path/to/PMOVES-Archon --json
```

`plan` installs nothing. It prints the PMOVES-skills CLI argv
(`skills add <archon>/.claude/skills -s ... -a ... --copy -y -g`) and the
environment to run it with. With `--archon-root` it fails when a canonical
skill is missing from the checkout, and warns when the checkout is not at the
pinned commit.

## Wiring into PMOVES.AI

PMOVES.AI's launchers install skills through `pm-skills-project.sh`
(PMOVES.AI #3351, staged as launcher patches). That step projects
`.claude/skills`; the GitHub set is one more call in the same step, with the
argv from `skillsets.py plan github --archon-root PMOVES-Archon --json`. Copies
are generated per machine and never tracked, as the projection doctrine says.
