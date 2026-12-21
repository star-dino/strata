# Strata

[简体中文](README.md) · **English**

**Strata is a local toolkit for coordinating AI agents, independent reviews, and reproducible builds.**

You define the goal and the deliverables. Strata uses Codex CLI to assign production and review to separate sessions. It keeps the inputs, outputs, and verification records for each version so you can see what a revision fixed and which details are worth preserving.

**The first supported workflow creates character stills in Blender.** Supply a base mesh, reference images, and a visual brief to produce a still image, an editable Blender scene, and a script that rebuilds it. Each run supports an initial draft and up to two rounds of revisions. Bring your own character assets.

Strata is experimental. CLI messages and review reports are currently in Chinese.

[Blender workflow](#blender-workflow) · [Quick start](#quick-start) · [Results](#results) · [Configuration](#configuration) · [Other applications](#other-applications) · [Repository layout](#repository-layout) · [FAQ](#faq) · [Development and testing](#development-and-testing) · [MIT license](LICENSE)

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

The full workflow requires these dependencies.

| Dependency | Requirements |
| --- | --- |
| Operating system | Linux x86_64 with root privileges and support for private mount, PID, and network namespaces. Install Bash and utilities including `unshare`, `setpriv`, and `flock`. |
| Python | 3.11 or later. uv provisions Python, Pillow, and NumPy from the script metadata. The first run may require internet access. |
| [Blender](https://download.blender.org/release/Blender4.5/) | Extract the native Linux distribution and keep the installation directory intact. The Blender tools were tested with 4.5.9. |
| [Codex CLI](https://github.com/openai/codex) | Sign in with an account that has access to your chosen model. The isolation tests used 0.179.0 and require a compatible Linux x64 runtime layout. |
| LayerFS | New runs record author history by default. Install the Linux x64 CLI with its matching daemon, FUSE 3 and `ip`. Use `--layerfs /path/to/bin/layerfs`, set `[tools].layerfs` on the host, or put `layerfs` on PATH. Pass `--no-layerfs` to `prepare` to opt out for one run. |

> [!WARNING]
> Use a trusted, dedicated environment. Strata uses private mounts to control which files each role can see. Online Codex sessions run with `danger-full-access`, have network access, and can read the read-only mount of `auth.json`. Use trusted code and meshes, and only supply assets you have permission to share with the model service.

Set the path below to your Blender executable. The device check lists available Cycles devices. The current GPU mounts target WSL. Confirm that the device appears before using CUDA.

```bash
export BLENDER_BIN=/opt/blender/blender
bash src/strata/tools/blender.sh doctor
codex --version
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

- **Base mesh** — Supply a self-contained GLB or binary FBX file. For FBX, update the `base` path in `project.toml` to match.
- **References** — Supply at least one JPEG or PNG image. PNGs must use at most 8 bits per channel. Rotate each image to its intended display orientation before importing it.
- **Brief** — Describe the image you want. Omit author identities, model names, host paths, and previous review comments.
- **Dimensions** — The example uses 1440 × 1800 pixels. Edit the `[render]` section of `project.toml` to change the size.

Choose a project directory that does not yet exist. Keep the `AGENTS.md` and `TOOLS.md` files created by `init` unchanged. The `prepare` command verifies both templates.

### 3. Prepare a run

Replace `your-model-id` with a model ID available to your account. None of the steps through this point call an online model.

```bash
./strata prepare "$PROJECT" "$RUN" --blender "$BLENDER_BIN" --model your-model-id
./strata status "$RUN"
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

## Results

Open `$RUN/v0/snapshot/render.png` to see the image, then read `$RUN/v0/result.md`. For programmatic access, read `decision.json` alongside the report.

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

In `package/`, `proof.png` comes from rendering the saved scene again and `rebuilt.png` comes from the scene rebuilt from source. Strata compares each image with the submitted render. Inspect the images to judge whether the pixel differences matter.

## Configuration

Strata resolves each setting in descending order of priority — **command-line arguments → project settings → machine settings → built-in defaults**. Both TOML files are optional. Relative paths in a TOML file start from its directory. Relative paths on the command line start from your working directory.

| Scope | Example or command | Settings |
| --- | --- | --- |
| Machine | [machine.example.toml](configs/machine.example.toml) | Blender, Codex and LayerFS paths, shared GPU lock, default model, and reasoning effort |
| Project | [project.example.toml](configs/project.example.toml) | Brief, base mesh, reference directory, dimensions, time limits, model, and reasoning effort |
| Run | `./strata prepare --help` | Override the settings above or select a different machine configuration with `--machine` |

The default machine configuration path is `${XDG_CONFIG_HOME:-$HOME/.config}/strata/machine.toml`. Project settings go in `$PROJECT/project.toml`. Specify a model ID explicitly. Reasoning effort defaults to `high`. The author has 1–60 minutes per round and each reviewer has 1–20 minutes. Both limits default to the maximum.

Only the machine configuration and command line can set host executable paths and the shared lock. If you customize the lock and run the [Blender tools](src/strata/tools/README.md) manually, set `STRATA_GPU_LOCK` to the same path.

## Other applications

`./strata init` creates general project templates. The remaining commands currently expect a Blender still-image project with a base mesh and reference images. They check for `scene.blend`, `render.png`, and `src/build.py`. The examples below are possible extensions. Each would require code changes.

The same approach can carry over to other domains. Separate production from review, keep evidence for each version, and reproduce the result in an independent environment. Start by defining what the author must deliver and how a reviewer can verify it.

| Area | Possible deliverables | Example of independent verification |
| --- | --- | --- |
| 3D modeling | Editable model, materials, and exported asset | Import the asset into an empty scene and check scale, normals, and material references. |
| Animation and video | Animated scene or editing project and final video | Check frame rate, duration, and motion continuity. Render a selected sequence again. |
| Games | Source project, playable build, and recorded inputs | Build from source, replay the same inputs, and check key game states and win or loss conditions. |
| Backend services | Service code, API contract, and database migrations | Apply migrations to a temporary database, call the API, and check both responses and stored data. |

## Repository layout

```text
strata/
├── strata                       # Command-line entry point
├── configs/                     # Example machine and project TOML files
├── docs/creative-review.md      # Feedback and revision guide (Chinese)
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

These tests do not call online models. The `all` suite includes Linux isolation tests. Run the Blender integration tests separately.

```bash
bash tests/run_tests.sh core       # Project creation and overwrite protection
bash tests/run_tests.sh tools      # Geometry and image tools
bash tests/run_tests.sh dispatch   # Mock sessions, event validation, and blind review packages
bash tests/run_tests.sh pipeline   # Settings and simulated production, review, and revision
bash tests/run_tests.sh all        # All of the above plus Linux isolation tests
BLENDER_BIN=/opt/blender/blender bash tests/run_tests.sh tools --real
```

Run the relevant tests before submitting changes. When reporting a problem, include steps to reproduce it, dependency versions, and error messages with private details removed.

## License

Copyright © Strata Contributors. Released under the [MIT License](LICENSE).
