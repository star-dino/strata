# Strata

[简体中文](README.md) · **English**

**Strata is a lightweight framework for building, testing, and sharing AI agent capabilities.**

Would a hand-traced jawline improve a character’s profile? Would the expression still look right from the front? Strata records inputs and deliverables so you can compare results, costs, and regressions with and without a capability.

A **capability** can take the form of a style guide, a measurement tool, a prompt, or a workflow. For example, the [Gufeng paper style guide](src/strata/styles/gufeng-paper/README.md) works on its own. A Skill is one way to package a capability, with `SKILL.md` as its entry point.

**Available today · Blender character stills**

Bring reference images and a visual brief. Supply a base mesh or start from scratch. Strata uses separate Codex CLI sessions for production and review. You get a still, an editable scene, and a build script. Compare consecutive versions in a blind review or rebuild the scene from source in a clean directory. Each run supports a draft and up to two revisions.

**Experimental · Workflows and handoffs**

[Workflow ledgers (中文)](docs/workflow-ledger.md) track author handoffs, human decisions, and costs across runs. You can save a still workflow with its selected pack versions or run [offline Python steps (中文)](docs/steps.md) without Blender or a model login.

**In development · A catalog of tested capabilities**

Blender is our first case study. We aim to keep the core small, let official and community authors maintain their own capabilities, and tie verification to specific versions. The project is experimental. A community catalog and automatic model recommendations are not yet available. CLI messages and reports are in Chinese.

[Quick start](#quick-start) · [Compatibility](#versions-and-compatibility) · [Results](#results) · [Configuration](#configuration) · [Testing a capability](#testing-a-capability) · [Advanced workflows (中文)](docs/workflows.md) · [Project direction (中文)](docs/direction.md) · [Contributing (中文)](CONTRIBUTING.md) · [Development and testing](#development-and-testing) · [MIT license](LICENSE)

## Blender workflow

| Stage | What Strata does | What you can check |
| --- | --- | --- |
| Preparation | Copies the brief, mesh, and references. Records the image dimensions, model ID, tool paths, and file checksums. | Which inputs and settings the run uses |
| Production | An author session writes Blender scripts and renders the scene in a separate workspace. | The image (`render.png`), editable scene (`scene.blend`), and build script (`src/build.py`) |
| Blind visual review | A reviewer sees the brief, an anonymized render, and the references. Source code and production logs stay outside the review package. | Composition, shapes, occlusion, and details worth preserving |
| Engineering review | Strata checks geometry, renders the saved scene again, then rebuilds the scene from the mesh and source code and renders it. | How both renders differ from the submitted image, and whether the scene can be edited and rebuilt |
| Revision | A fresh session revises the scene based on feedback. Alongside the visual and engineering reviews, a separate reviewer compares the two consecutive versions randomly labeled A and B. | Which details improved and which were lost |

For example, moving a character’s bangs can make the eyes easier to see while flattening the layers of hair. The comparison report records both effects. Strata matches A and B to their version numbers only after the reviews finish.

## Quick start

### 1. Check your environment

Clone the repository or extract the source archive, then open Bash in the repository root. Run `./strata` directly without a global installation. To explore the commands and test project creation, install [uv](https://docs.astral.sh/uv/) and run the following commands.

```bash
./strata --help
bash tests/run_tests.sh core
```

If you linked `strata` into your PATH, run `strata root` from any directory. It resolves symlinks and prints the absolute path to the active source tree. Compare it with `./strata root` in the repository to check that both commands use the same code.

#### Versions and compatibility

**Try other versions and share your results.** These are examples of checks we ran. Strata does not enforce these Blender or Codex CLI version numbers. Start a new run when switching builds so you can still reproduce the earlier one.

| Component | Test coverage or integration status | How to select it |
| --- | --- | --- |
| [Blender](https://www.blender.org/download/) | 4.5.9 LTS passed geometry, scene build, and rendering tests. | `[tools].blender` or `--blender` |
| [Codex CLI](https://github.com/openai/codex) | Current agent harness. Earlier isolation tests used 0.179.0. Version 0.180.0 passed nine offline isolation tests. These checks do not exercise online models. | `[tools].codex` or `--codex` |
| Antigravity CLI (AGY) | Planned. Dispatch, event handling, and session retention still need an adapter. | No switch yet. `--codex` selects a Codex installation only. |
| Model and reasoning effort | Availability depends on your account and harness. Evaluate each capability on the relevant model and task. | `[model].name` and `reasoning_effort`, or `--model` and `--effort` |

**Requirements for the current still-image workflow**

- Linux x86_64 with root privileges, private mount, PID and network namespaces, Bash, `unshare`, `setpriv`, and `flock`. Use Python 3.11 or later. uv provisions the script dependencies and may need internet access on first use.
- Keep the complete native Linux Blender distribution in its own directory. Codex CLI needs a compatible Linux x64 runtime layout with `bin/codex` and `codex-path/rg`. Online runs require a signed-in account with access to the model.
- GPU mounts currently target WSL. Before using CUDA, check that Cycles lists the device below.

New runs record [LayerFS author history](docs/workflows.md#layerfs-作者历史) by default. Install the Linux x64 CLI and matching daemon, FUSE 3, and `ip`, or pass `--no-layerfs` to `prepare` to skip per-step history. Sessions and event logs are still retained.

> [!WARNING]
> Use a trusted, dedicated environment. Strata uses private mounts to control which files each role can see. Online Codex sessions run with `danger-full-access`, have network access, and can read the read-only mount of `auth.json`. Use trusted code and meshes, and only supply assets you have permission to share with the model service.

The example uses your PATH. If either executable is elsewhere, set its variable to the full path. The preparation command below passes both choices explicitly.

```bash
export BLENDER_BIN="${BLENDER_BIN:-$(command -v blender)}"
CODEX_BIN="${CODEX_BIN:-$(command -v codex)}"
bash src/strata/tools/blender.sh doctor
"$CODEX_BIN" --version
```

### 2. Create a project and add assets

A **project** holds the brief and assets you can reuse. A **run** holds a copy of the inputs, the versions produced, and the review records for one job. Keep both outside the source repository and keep the run directory outside the project directory.

The commands below create a fresh directory under `$HOME/strata-work/` and print its path. Replace both `/path/to/` examples with your own asset paths. Use the same Bash session throughout the walkthrough.

```bash
mkdir -p "$HOME/strata-work"
WORK="$(mktemp -d "$HOME/strata-work/portrait.XXXXXXXX")"
echo "$WORK"
PROJECT="$WORK/project"
RUN="$WORK/run-001"

./strata init "$PROJECT"
cp configs/project.example.toml "$PROJECT/project.toml"
mkdir -p "$PROJECT/assets" "$PROJECT/ref"
cp /path/to/base.glb "$PROJECT/assets/base.glb"
cp /path/to/reference.png "$PROJECT/ref/01.png"

cat > "$PROJECT/brief.md" <<'BRIEF'
Create a waist-up portrait against a light gray background with the key light coming from the upper left.
Keep the hairstyle silhouette and outfit colors from the references. Make both eyes clearly visible.
BRIEF
```

- **Starting point** — Use a self-contained GLB, binary FBX, or trusted, self-contained Blender scene. Zstandard-compressed `.blend` files require Python 3.14 or later. Match the `base` path in `project.toml` to the file. To start from scratch, skip copying the mesh, remove `base`, and pass `--from-scratch` to `prepare`.
- **References** — Supply at least one JPEG or PNG image. PNGs must use at most 8 bits per channel. Rotate each image to its intended display orientation before importing it.
- **Brief** — Describe the image you want. Omit author identities, model names, host paths, and previous review comments.
- **Dimensions** — The example uses 1440 × 1800 pixels. Edit the `[render]` section of `project.toml` to change the size.

Choose a project directory that does not yet exist. Keep the `AGENTS.md` and `TOOLS.md` files created by `init` unchanged. The `prepare` command verifies both templates.

### 3. Prepare a run

Replace `your-model-id` with a model ID available to your account. None of the steps through this point call an online model.

```bash
./strata prepare "$PROJECT" "$RUN" --blender "$BLENDER_BIN" --codex "$CODEX_BIN" --model your-model-id
./strata status "$RUN"
./strata draft "$RUN" --dry-run
```

The `prepare` command saves the inputs and effective settings for this run. If you change the project settings, run `prepare` again with a new directory such as `$WORK/run-002`. Existing runs keep their original settings.

For a Chinese period animation look with ink lines and light washes, add `--style gufeng-paper` to `prepare`. The optional [paper style guide](src/strata/styles/gufeng-paper/README.md) goes to the draft and revision authors only. It works with a base mesh or with `--from-scratch` after removing `base` from the project configuration. No external skill is required. Include the desired visual qualities in the brief if reviewers should assess them. Use `./strata draft "$RUN" --dry-run` to check the guide under `author_files` and the public brief under `review_goal`.

### 4. Create and review the draft

**Model usage starts here.** The `draft` command starts the author session. The `review` command starts separate visual and engineering reviews of the draft. Wait for each command to finish successfully before running the next one.

```bash
./strata draft "$RUN"
./strata review "$RUN" v0
./strata status "$RUN"
cat "$RUN/v0/result.md"
```

Each attempt, including retries, gets a private session. For the first author attempt, see `$RUN/v0/author/1/run.events.jsonl` for raw events, `status.json` beside it for the thread ID, and `$RUN/v0/author/session-1/sessions/` for session files. Blind reviews use anonymous staging directories until they are archived. Keep the full run private. Resume only an explicitly verified thread and keep other roles’ sessions out of review packages. Old ephemeral sessions cannot be reconstructed from event logs.

The draft and revision previews report `brief_sha256` and `delivery_sha256` for the original file bytes, including whitespace. A missing digest is `null`. Check `review_goal` for later changes.

## Results

Open `$RUN/v0/snapshot/render.png` to see the image, then read `$RUN/v0/result.md`. For programmatic access, read `decision.json` alongside the report.

To study how authors reassess their own work, preserve the initial answer and resume the original thread ID in an isolated copy of its session and working files. Record subsequent events separately. Fresh reviewers only test independent assessment. Keep session files, raw logs and follow-ups local and out of deliverables, author inputs and review packages.

```text
run-001/
├── case.json                   # Model, time limits, paths, and role templates
├── input/                      # Copies of the mesh, references, and tools
├── work/v0/                    # Author workspace, including local scripts in studies/
└── v0/                         # Revisions add v1/ and v2/ alongside v0/
    ├── snapshot/
    │   ├── render.png          # Submitted image
    │   ├── scene.blend         # Editable scene
    │   └── src/build.py        # Build script, optionally with other Python and JSON files
    ├── author/                 # Production records
    ├── visual/                 # Blind visual review records
    ├── engineering/package/    # Geometry report, verification renders, and pixel differences
    ├── result.md               # Review summary
    └── decision.json           # Machine-readable decision
```

| Decision | Meaning | Next step |
| --- | --- | --- |
| `accepted` | The evidence is complete and the current version has no P0 or P1 findings. | Inspect the deliverables. Use `--change` if the brief has changed. |
| `revise` | A P0 issue compromises the core result or a P1 issue significantly affects quality. | Read `issues` and `keep`, then start a revision if you have a round left. |
| `incomplete` | A reviewer identified a gap in essential evidence. | Run `status` and investigate the missing evidence before proceeding. |

### Revise and compare versions

If the draft receives a `revise` decision, run the commands below. For a second revision, change `--from v0` to `--from v1` and review `v2`.

```bash
./strata repair "$RUN" --from v0 --dry-run
./strata repair "$RUN" --from v0
./strata review "$RUN" v1
cat "$RUN/v1/result.md"
```

Use the same options for the preview and the actual revision. You can combine both of these options.

- `--author-note "$WORK/feedback.md"` sends feedback only to the author of this revision. The preview shows a digest in `author_note_sha256`. The full text stays in the local task and author request records.
- `--change "$WORK/change.md"` updates the visual requirements for authors and reviewers from this revision onward. Check `review_goal` in the preview. Revising an accepted version still requires an explicit change.

Each revision also produces a `compare/` directory. The `losses` field in `decision.json` lists details each version lost relative to the other.

### Record feedback on an anonymous image

After storing both versions with `library add`, use `library note` to record a viewer's comment locally. For example, suppose A in the `v1` comparison corresponds to `v0`.

```bash
LIB="$HOME/strata-work/library"
./strata library add "$LIB" "Portrait" "$RUN/v0"
./strata library add "$LIB" "Portrait" "$RUN/v1"
./strata library note "$LIB" "Portrait" v0 'I prefer the expression in A.' \
  --shown v1 "$RUN/v1/compare/package/A.png"
```

Use the viewer's actual words and the exact image shown. Labels are randomized for each comparison. The original PNG can be renamed. A screenshot, a re-encoded image, an ambiguous match, or a version mismatch stops the write. Library notes stay local and do not affect review decisions. See the [feedback guide in Chinese](docs/creative-review.md).

### Reproduce a render

To check whether a version can be rebuilt from source, choose a new output directory outside both the repository and the run directory. This step runs Blender without calling an online model.

```bash
./strata reproduce "$RUN" v0 "$WORK/reproduction-v0"
cat "$WORK/reproduction-v0/package/comparison.json"
```

In `package/`, `proof.png` comes from rendering the saved scene again and `rebuilt.png` comes from the scene rebuilt from source. Strata compares each image with the submitted render. The standalone check measures differences and leaves the decision intact.

For new runs, `prepare` freezes `max_channel_delta` from the project's `[render]` table. Override it with `--max-channel-delta`. The range is 0–255 and the default is 1. Use 0 for an exact pixel match. During review, if any RGBA channel in either verification render exceeds this limit at any pixel, Strata records a P1 finding and blocks acceptance. Older runs without this setting retain their original rules.

## Configuration

Strata resolves each setting in descending order of priority — **command-line arguments → project settings → machine settings → built-in defaults**. Both TOML files are optional. Relative paths in a TOML file start from its directory. Relative paths on the command line start from your working directory.

| Scope | Example or command | Settings |
| --- | --- | --- |
| Machine | [machine.example.toml](configs/machine.example.toml) | Blender, Codex and LayerFS paths, shared GPU lock, default model, and reasoning effort |
| Project | [project.example.toml](configs/project.example.toml) | Brief, base mesh, references, dimensions, reproduction tolerance, time limits, model, and reasoning effort |
| Run | `./strata prepare --help` | Override the settings above or select a different machine configuration with `--machine` |

The default machine configuration path is `${XDG_CONFIG_HOME:-$HOME/.config}/strata/machine.toml`. Project settings go in `$PROJECT/project.toml`. Specify a model ID explicitly. Reasoning effort defaults to `high`. The author has 1–60 minutes per round and each reviewer has 1–20 minutes. Both limits default to the maximum.

Only the machine configuration and command line can set host executable paths and the shared lock. If you customize the lock and run the [Blender tools](src/strata/tools/README.md) manually, set `STRATA_GPU_LOCK` to the same path.

**Keeping multiple installations.** Save a [machine configuration](configs/machine.example.toml) for each environment. Select one with `--machine` when preparing a fresh run. Omit `--blender` and `--codex` here so the configuration file controls the paths.

```bash
./strata prepare "$PROJECT" "$WORK/run-002" --machine /path/to/alternate.toml --model your-model-id
```

Preparation records the Blender executable checksum and Codex path. Keep older installations intact. When reporting another version, include the build, checks performed, and what passed or failed. See the [compatibility guide (中文)](docs/compatibility.md).

## Testing a capability

**To measure a capability’s contribution, run the same task without it.** A revision starts with the previous work and feedback, so it cannot serve as an independent control.

1. [Review existing traces](docs/experiments.md#从已有轨迹选择辅助) to see what the author solved unaided. Choose one intended improvement and one strength to preserve. For example, check the jawline in profile and the expression from the front.
2. If a new comparison is needed, prepare separate baseline and candidate runs. Hold inputs, model, reasoning effort, and budgets constant except for the single variable under test.
3. Report blind preferences, rebuild results, time spent, and failed attempts separately. Inconclusive results and regressions are useful too.

Revision review compares consecutive versions within a run. Use [`experiment compare`](docs/experiments.md#制作并匿名比较) to request an independent blind comparison of two eligible first drafts across runs. See the [contribution guide](CONTRIBUTING.md) and [project direction](docs/direction.md) in Chinese.

## Repository layout

```text
strata/
├── strata                       # Command-line entry point
├── configs/                     # Example machine and project TOML files
├── docs/                        # Project direction and compatibility checks
├── CONTRIBUTING.md              # Contribution and experiment guidelines
├── src/
│   ├── cli.py                   # Project creation and command routing
│   ├── run.py                   # Workflow dependencies and startup
│   └── strata/
│       ├── core/                # Project templates copied by init
│       ├── dispatch/            # CLI processes, event logs, and blind review packages
│       ├── tools/               # Blender, geometry checks, and image comparisons
│       ├── settings.py          # Configuration and argument validation
│       ├── casefiles.py         # Run inputs and delivery snapshots
│       ├── briefs.py            # Author and reviewer instructions
│       ├── pipeline.py          # Version management and workflow commands
│       ├── jobs.py              # Session scheduling, time limits, and interruptions
│       ├── isolation.py         # Isolation setup and checks
│       ├── sandbox.sh           # Linux namespaces and file mounts
│       ├── inspection.py        # Geometry checks, re-rendering, and rebuilding
│       ├── reviews.py           # Independent reviews and decision summaries
│       └── report.schema.json   # Review report schema
├── tests/                       # Automated tests and Blender fixtures
├── AGENTS.md                    # Repository guidelines
├── LICENSE
├── README.md                    # Chinese documentation
└── README.en.md                 # English documentation
```

## FAQ

**Why does `init` work when `draft` fails to start?**

The `init` command only creates a project. Starting a session also requires a valid login, Linux permissions, mount support, and a compatible CLI installation. Run `codex login` and check that the runtime includes `bin/codex` and `codex-path/rg`. Run `bash tests/run_tests.sh isolation` to test the isolation environment separately.

**Can I retry an interrupted run?**

First run `./strata status "$RUN"`. Wait if the scheduler still holds the lock or the process is alive. If an external failure interrupted the first attempt, all related processes have exited and the original deadline has yet to pass, append `--recover-interrupted` to the original `draft`, `repair` or `review` command. This allows one new session with the original deadline and preserves the interrupted stream. Authors resume with the verified working files and studies. Reviewers receive the same package as before. A timeout, a final answer or missing evidence precludes recovery.

**Which files can I share?**

Choose deliverables from `snapshot/` and check asset licenses, embedded resources, and file metadata before sharing. Let Codex CLI manage credentials. Keep them out of TOML files. Keep the full run directory private because it contains host paths, source assets, prompts, and raw `*.events.jsonl` logs.

If the model service returns no model ID, the records can only confirm which model you requested. Keep the original program version and paths so you can verify past runs.

## Development and testing

You can keep local development notes in `private/` at the repository root. Git ignores this directory, so back it up separately. Keep projects, assets, and runs outside the repository. To share the source, review the file list with `git ls-tree -r --name-only HEAD`, then export the reviewed commit with `git archive --format=zip --prefix=strata/ -o ../strata.zip HEAD`. Ignore rules do not apply to tracked files.

These tests do not call online models. The `all` suite includes Linux isolation tests. Run the Blender integration tests separately with the exported `BLENDER_BIN` or Blender on your PATH.

```bash
bash tests/run_tests.sh core       # Project creation and overwrite protection
bash tests/run_tests.sh tools      # Geometry and image tools
bash tests/run_tests.sh dispatch   # Mock sessions, event validation, and blind review packages
bash tests/run_tests.sh pipeline   # Settings and simulated production, review, and revision
bash tests/run_tests.sh all        # All of the above plus Linux isolation tests
bash tests/run_tests.sh tools --real
```

Run the relevant tests before submitting changes. When reporting a problem, include steps to reproduce it, dependency versions, and error messages with private details removed.

## Gufeng paper style credit

The visual inspiration for [Gufeng on paper](src/strata/styles/gufeng-paper/README.md) comes from [Anime Character Studio](https://github.com/ycwdjb599-hub/anime-character-studio) by [@dycwjb5992363 on X](https://x.com/dycwjb5992363) · [@ycwdjb599-hub on GitHub](https://github.com/ycwdjb599-hub). The Strata team wrote its own guide and Blender workflow. [Style references and scope of credit](src/strata/styles/gufeng-paper/CREDITS.md).

## License

Copyright © Strata Contributors. Released under the [MIT License](LICENSE).

## Community

[Join the Strata Telegram group](https://t.me/+Uww7nnNUJ-4yNmNl) to share tools and workflows, compare results, and ask questions.
