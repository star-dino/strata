# Strata

- Use uv for Python. Run `bash tests/run_tests.sh core` and relevant tests after changes.
- For PRs, follow `CONTRIBUTING.md` and `.github/pull_request_template.md`. Review the full diff against the base branch and report missing evidence separately from optional suggestions.
- Keep project data, credentials and run evidence outside this repository.
- Retain a private, resumable CLI session and its thread ID for every experiment attempt, including retries and blind reviews. Never use ephemeral sessions. Keep each attempt isolated and resume only the explicitly selected thread.
- Export only allowlisted files. Preserve raw CLI event streams locally and keep blind reviews isolated.
- Keep controlled experiments strictly single-variable: lock base, landmarks, refs, model/effort, and base `brief.txt`/`delivery.txt` verbatim, changing only the single variable under test (never smuggle extra diagnostic hints or multi-variable tweaks).
- Keep runtime instructions concise and in English. Write project documentation in Chinese.

## Project direction and experiment retrospectives

- Before recommending next steps, auditing past work, or changing prompts, tools, data or workflows, read [project direction](docs/direction.md) and [experiment guidance](docs/experiments.md#从已有轨迹选择辅助). State what is already documented, what the evidence supports, and what remains a hypothesis. For version claims check [compatibility](docs/compatibility.md). For human preferences check [creative review](docs/creative-review.md).
- Start with the actual inputs, official events, source changes and artifacts. Check what the author did unaided, what changed after a cue or measurement, and what survived to delivery. Consider removing redundant help and check for lost strengths before proposing more instructions or new runs.

## Operating Strata (For Orchestrating Agents)

- **Read the manuals before dispatching**: `README.md` (still workflow and config), `docs/workflows.md` (optional workflows, styles, capabilities, checkpoints and LayerFS), `docs/experiments.md` (single-variable A/B checks, cross-review, usage and decision records), and `docs/creative-review.md` (human feedback and repair).
- **Single-run workflow**: `prepare` (creates an out-of-repo run dir and freezes inputs/config) → `draft --dry-run` (inspect `review_goal`, `author_files`, `base_sha256` before spending quota) → `draft` → `review <run> v0` → `status` → optional `repair` (up to `v2`). Never hand-edit frozen inputs or run dirs; create a new run if settings change.
- **Controlled A/B experiments (`./strata experiment`)**:
  - Check existing records (`experiment usage`, `experiment observe`) or run local tests first; only launch two new runs when testing whether the model uses a pack/guide/script and improves output.
  - Lock two fresh runs before dispatching: `prepare` both → `experiment check` / `experiment plan <pair> <baseline> <candidate> --variable repeat|pack:<name>|file:<name>/<relpath>` (pass `--checkpoints <left> <right>` when resuming identical stage code) → `draft --dry-run` on both → `draft` on both → `experiment compare <pair>` (isolated blind A/B; never writes back to run verdicts) → `experiment report <pair>` → `experiment record <pair> --decision keep|optional|retest|retire ...`.
  - Keep runtime settings identical across both runs, including LayerFS on/off and binary build (LayerFS serializes author writes via `PreToolUse` hooks and adds timing/symlink constraints), model/effort, budgets, `max_channel_delta`, base, refs, and verbatim `brief.txt`/`delivery.txt`.
- **Provenance & staleness check**: Export `./strata experiment provenance <pair> --json --out <file>` and review the card for private information before sharing. Before reusing findings, follow [version checks](docs/experiments.md#复用结论前核对版本) and run `./strata experiment verify-provenance <file> --model <m> --effort <e> --codex <cli> --blender <bin> --layerfs <bin> --strict`. Add `--pack <dir>` for each pack. Use `--no-layerfs` instead of `--layerfs <bin>` if disabled. Resolve `incomplete` or `stale` and assess host differences before reuse.
- **Reproducibility gate (`max_channel_delta`)**: New runs default to `1` (maximum single-channel RGBA delta across all pixels between delivered `render.png` and `proof.png`/`rebuilt.png`; exceeding it auto-adds an engineering P1 → `revise`). Keep `1` for same-GPU deterministic builds; only widen at `prepare` time (`--max-channel-delta N` or `[render].max_channel_delta`, `0–255`) when verified nondeterminism (such as denoiser jitter or software/cross-backend rendering) causes isolated edge drift.
