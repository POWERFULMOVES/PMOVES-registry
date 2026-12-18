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
| [`github`](github/skillset.json) | PMOVES-skills, `PMOVES.AI-Edition-Hardened`, `skills/github` | 16 skills, all canonical (`github-*` plus the 8 PMOVES skills moved in by PMOVES-skills #10) |

### Where the skills come from

[PMOVES-skills](https://github.com/POWERFULMOVES/PMOVES-skills) is the skill
catalog for the whole fleet. Its `PMOVES.AI-Edition-Hardened` branch is what
PMOVES.AI pins at `skills/PMOVES-skills`, so every set here sources from that
branch at a pinned commit. A set in this registry never carries skill files of
its own; it only says which catalog skills each harness gets and which older
copies they replace.

Archon is one capability provider, not the source. It reads skills from
`.claude/skills` and `.agents/skills` like any harness, so it gets the same
catalog skills. Its own skills (`archon-cli`, `triage`, `release`) work on and
through Archon and stay in PMOVES-Archon, marked `keep`.

The eight skills that lived only in PMOVES.AI (`ci-expedition`, `pmoves-pr-merge`,
`pr-monitor` and five more) moved into the catalog in PMOVES-skills #10, so they
are `canonical` here now and the PMOVES.AI copies can retire.

## Tooling

```bash
# Validate every set. CI runs tests/test_skillsets.py only when a change touches
# Build Registry's path filters (.github/workflows/**, *.schema.json, ...).
# A change to skills/** alone starts nothing: gh workflow run build-registry.yml --ref <branch>
uv run --with jsonschema .github/workflows/skillsets.py validate

# Show how each harness receives a set
uv run --with jsonschema .github/workflows/skillsets.py plan github

# Check a local PMOVES-skills checkout and print the exact install command,
# as JSON for a launcher's projection step
uv run --with jsonschema .github/workflows/skillsets.py plan github \
  --source-root /path/to/PMOVES.AI/skills/PMOVES-skills --json
```

`plan` installs nothing. It prints the PMOVES-skills CLI argv
(`skills add <catalog>/skills/github -s ... -a ... --copy -y -g`) and the
environment to run it with. With `--source-root` it fails when a canonical
skill is missing from the checkout, and warns when the checkout is not at the
pinned commit.

## Wiring into PMOVES.AI

PMOVES.AI's launchers install skills through `pm-skills-project.sh`
(PMOVES.AI #3351, staged as launcher patches). That step should project from
the `skills/PMOVES-skills` checkout; the GitHub set is the same call narrowed to
the argv from `skillsets.py plan github --source-root skills/PMOVES-skills --json`. Copies
are generated per machine and never tracked, as the projection doctrine says.
