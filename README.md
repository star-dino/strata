# Strata

**简体中文** · [English](README.en.md)

**Strata 是一个轻量的 AI 工作流基座，帮助你通过对照实验判断 Skill、提示词和工具包是否值得用。**

给同一个模型加一份轮廓标注，角色的侧脸会更像参考图吗？正面的神态还能保留吗？Strata 的目标是让你在采用一项能力前，能看到它在什么任务、什么模型和什么版本上带来了哪些改变。

**当前可用 · Blender 角色静帧**

提供参考图和画面需求，选择从零建模或提供底模。Strata 通过 Codex CLI 分开制作与审核，交付一张静帧、可编辑场景和重建脚本。你可以查看相邻两版的匿名比较报告，也可以在干净目录中从源码重建场景。每个工单支持初稿和最多两轮返修。请自备角色素材。

**正在探索 · 可复验的能力库**

我们先用 Blender 验证整套流程。通用核心保持精简，领域工具按需引入。计划由官方和社区作者分别维护各自的能力，复验结论绑定具体版本。当前版本仍在实验中，尚未提供社区目录或自动模型推荐。命令行和审核报告使用中文。

[快速开始](#快速开始) · [版本与适配](#版本与适配) · [查看结果](#查看结果) · [看稿与返修](docs/creative-review.md) · [可选工作流](#可选工作流) · [配置](#配置) · [怎样验证一项能力](#怎样验证一项能力) · [项目方向](docs/direction.md) · [参与贡献](CONTRIBUTING.md) · [开发与测试](#开发与测试) · [MIT 许可](LICENSE)

## 静帧工作流

| 阶段 | Strata 做什么 | 你可以检查什么 |
| --- | --- | --- |
| 准备 | 复制需求、底模与参考图，记录尺寸、模型、工具路径和文件校验值 | 本次运行使用的输入和设置 |
| 制作 | 作者会话在独立工作目录中编写 Blender 脚本并渲染 | 成图 `render.png`、场景 `scene.blend` 和构建入口 `src/build.py` |
| 视觉盲审 | 审核员只根据画面需求、匿名成图和参考图判断，不接触源码与制作日志 | 构图、造型、遮挡等问题和值得保留的细节 |
| 工程审核 | 检查几何，将原场景复渲，再用底模和源码从零重建、渲染 | 两次渲染相对交付图的像素差异，以及场景是否可编辑、可重建 |
| 返修 | 新会话根据反馈修改场景。除视觉和工程审核外，Strata 还会将相邻两版随机标为 A、B，交给独立会话比较 | 哪些细节改善了，哪些细节在修改中丢失了 |

例如，调整刘海可能让眼睛更清晰，也可能削弱发丝的层次。返修后的对比报告会记录两个方向的得失。审核完成后，Strata 才把 A、B 标签对应回实际版本。

## 如何接手已有工作

先用 `./strata root` 和 `./strata base` 核对入口与代码版本。已有工单先运行 `./strata status "$RUN"`。保留工单原目录与原始事件流，跨机器时另行核对工具和素材。

| 手里有什么 | 下一步 |
| --- | --- |
| 只有需求和参考图 | [快速开始](#快速开始)，按需选底模或 `--from-scratch` |
| 希望保留古风动画的淡彩和线条 | 建单时用 [`--style gufeng-paper`](#选择画纸风格)，可从零建模或沿用底模 |
| 已选定整份底模或自包含的场景 | [按名接续指定底模](#按名接续指定底模)，建新工单时用 `--pinned-base` |
| 原底模和一份能重建造型的脚本 | 在原底模上[从阶段源码开始初稿](#从阶段源码开始初稿)，避免对成品重复施加脚本中的修改 |
| 只喜欢旧稿的某个局部 | [记录人评](#作品资料库)，把核准的局部图和适用范围作为[作者材料](#按需给作者增加材料)。保留原审核结论 |
| 已有正式交付 | [独立复现](#独立复现)或 `review`。有裁决后按[返修流程](#返修与版本对比)处理 |
| 制作中断，已有部分源码 | 先看[中断恢复条件](#常见问题)，也可以[保存阶段快照](#阶段快照)留作本地研究 |

## 快速开始

### 1. 检查环境

克隆仓库或解压源码后，在仓库根目录打开 Bash。直接使用 `./strata`，无需全局安装。只想先了解命令和建项流程，可以先安装 [uv](https://docs.astral.sh/uv/) 并运行以下两条命令。

```bash
./strata --help
bash tests/run_tests.sh core
```

如果已将 `strata` 链接到 PATH，可在任意目录运行 `strata root`。它会解析软链接，输出实际使用的源码根目录。与仓库中的 `./strata root` 对照，即可确认两种入口是否使用同一份代码。

#### 版本与适配

**欢迎用其他版本复验。** 下表记录我们跑过的检查。你可以选择本机的 Blender 和 Codex CLI 版本，表中的版本号仅供复验参考。换版本请新建工单，便于保留原有的复现环境。

| 组件 | 实测范围或接入进度 | 在哪里选择 |
| --- | --- | --- |
| [Blender](https://www.blender.org/download/) | 4.5.9 LTS 通过几何检查、场景构建与渲染测试 | `[tools].blender` 或 `--blender` |
| [Codex CLI](https://github.com/openai/codex) | 当前已接入的执行端（harness）。曾使用 0.179.0 测试隔离，0.180.0 通过 9 项离线隔离测试，未调用在线模型 | `[tools].codex` 或 `--codex` |
| Antigravity CLI（AGY） | 计划接入，需要单独适配派发、事件和会话留存 | 尚无切换选项，`--codex` 只选择 Codex 安装 |
| 模型与推理强度 | 依账号和执行端而定。某个 Skill 的收益需按任务和模型分别验证 | `[model].name`、`reasoning_effort` 或 `--model`、`--effort` |

**当前静帧流程的运行条件**

- 新工单默认启用 [LayerFS 作者历史](#layerfs-作者历史新工单默认开启)，需要完整的 Linux x64 安装、FUSE 3 和 `ip`。不需要逐步历史时，给 `prepare` 加 `--no-layerfs`。事件流和独立会话仍会保留。

- Linux x86_64、root 权限、私有挂载、PID 与网络命名空间，以及 Bash、`unshare`、`setpriv`、`flock`。Python 3.11 及以上，uv 按脚本声明准备依赖，首次运行可能需要联网。
- 保留原生 Linux Blender 的完整独立安装目录。Codex CLI 需要兼容的 Linux x64 运行时布局（`bin/codex` 和 `codex-path/rg`）。在线派发还需要登录并有权使用所选模型。
- 当前 GPU 挂载针对 WSL。使用 CUDA 前，先在下面的设备检查中确认 Cycles 能看到设备。

> [!WARNING]
> 请在可信的专用环境中运行。Strata 用私有挂载控制各角色能看到的文件。在线 Codex 会话以 `danger-full-access` 运行，可以联网，也可以读取只读挂载的 `auth.json`。请只使用可信的代码、底模和获准提供给模型服务的素材。

Blender 及其转发器、Codex 和 Python 都要使用独立、可信的安装目录。相应角色会看到整个挂载目录。请勿在其中存放项目、工单、参考图或其他私有文件。建单时检查 Blender 所在目录与项目输入的关系，实派前还会核对工作副本和登录文件与挂载目录是否重叠。检查无法识别工具目录中另存的资料。

下面按 PATH 查找程序。若未加入 PATH，直接把变量设为所选可执行文件的绝对路径。后面的建单命令会显式传入这两个值。

```bash
export BLENDER_BIN="${BLENDER_BIN:-$(command -v blender)}"
CODEX_BIN="${CODEX_BIN:-$(command -v codex)}"
bash src/strata/tools/blender.sh doctor
"$CODEX_BIN" --version
```

### 2. 创建项目并放入素材

**项目**存放可重复使用的需求和素材。**工单**保存某一次运行的输入副本、各版作品和审核记录。两者都放在源码仓库之外，工单也要放在项目目录之外。

以下命令会在 `$HOME/strata-work/` 下创建一个新目录并打印路径。请在同一个 Bash 会话中执行，先把两个 `/path/to/` 示例路径换成自己的素材路径。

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
制作一张角色半身像。使用浅灰背景，主光来自左上方。
保留参考图中的发型轮廓和服装配色，双眼清晰可见。
BRIEF
```

- **底模**支持独立的 GLB、二进制 FBX 或可信、自包含的 Blender 场景（.blend，Zstandard 压缩时需 Python 3.14+）。先核对场景内嵌文字、脚本和资源的分发范围。使用 FBX 时，同步修改 `project.toml` 中的 `base` 路径。
- **参考图**至少一张，可放多张 JPEG 或 8 位及以下的 PNG。请先将图片旋转到正确的显示方向。
- **需求**只写画面目标。请勿写入作者身份、模型名、宿主路径或历史审核意见。
- **尺寸**在示例配置中为 1440 × 1800 像素，可修改 `project.toml` 的 `[render]` 部分。

`init` 需要一个尚不存在的项目目录。请保留它生成的 `AGENTS.md` 和 `TOOLS.md` 原文，`prepare` 会校验两份模板。

### 3. 准备工单

将 `your-model-id` 换成账号可用的模型标识。到这一步为止，Strata 不会调用在线模型。

```bash
./strata prepare "$PROJECT" "$RUN" --blender "$BLENDER_BIN" --codex "$CODEX_BIN" --model your-model-id
./strata status "$RUN"
./strata draft "$RUN" --dry-run
```

`prepare` 冻结本次输入和有效配置。修改设置后另建工单。要从零建模，移除项目配置中的 `base` 项，在 `prepare` 后追加 `--from-scratch`。作者专属的附加交付说明可用 `--delivery "$WORK/delivery.md"` 提供。作者另交的附图由项目方另存、另审。需要独立机位时请在建单时[指定角度](#让视觉审核看到其他角度)。

`draft` 和 `repair` 的 `--dry-run` 只用于尚未分配的新版本。预览显示模型、基座摘要、起点、作者可见文件及校验值、工程参考图和审核角度。先读 `review_goal`，这里显示审核员会收到的画面目标和历次需求变更。再看 `author_files` 和 `author_marker`，它们只核对文件。预览含需求原文，请留在本机。

做对照时先比对 `brief_sha256` 和 `delivery_sha256`。它们记录初始需求文件和附加交付说明的原始字节，换行或首尾空格不同也能区分。未提供附加说明或旧工单缺少摘要时，对应字段为 `null`。返修新增的要求另见 `review_goal`。

预览不创建版本、工作区或计时记录，不派发模型。正式执行时还会核对登录、隔离环境和实际挂载。

### 4. 制作并审核初稿

**从这里开始会消耗模型额度。** `draft` 启动作者会话，`review` 为初稿分别启动视觉和工程审核。等待每条命令成功完成后再执行下一条。

```bash
./strata draft "$RUN"
./strata review "$RUN" v0
./strata status "$RUN"
cat "$RUN/v0/result.md"
```

每次派发和重试都有独立的私有会话。例如，首轮作者的原始事件在 `$RUN/v0/author/1/run.events.jsonl`，线程 ID 在同目录的 `status.json`，会话在 `$RUN/v0/author/session-1/sessions/`。盲审使用匿名暂存目录，结束后归档。请保留整个工单。需要续接时只选择已核对的线程 ID，不要把其他角色的会话交给审核员。旧临时会话无法从事件流补回。

## 查看结果

先打开 `$RUN/v0/snapshot/render.png` 看成图，再阅读 `$RUN/v0/result.md`。要接入自己的工具，可读取同目录的 `decision.json`。

```text
run-001/
├── case.json                   # 本次使用的模型、预算、路径和角色模板
├── input/                      # 底模、参考图和工具的副本
├── work/v0/                    # 作者工作区，studies/ 中的研究脚本仅留在本地
└── v0/                         # 返修后会新增同级的 v1/、v2/
    ├── snapshot/
    │   ├── render.png          # 交付图
    │   ├── scene.blend         # 可编辑场景
    │   └── src/build.py        # 构建入口，同目录可含其他 Python 和 JSON 文件
    ├── seed/                   # v0 从阶段起步时留存的作者起点
    ├── author/                 # 制作记录
    ├── handoff/HANDOFF.md      # 可选，仅供后继作者使用
    ├── visual/                 # 视觉盲审记录
    ├── engineering/package/    # 几何报告、复渲图、重建图和差异数据
    ├── result.md               # 审核摘要
    └── decision.json           # 结构化结论
```

| 结论 | 含义 | 下一步 |
| --- | --- | --- |
| `accepted` | 证据完整，当前版本没有 P0 或 P1 问题 | 检查交付物。若需求有变，可通过 `--change` 提交新需求 |
| `revise` | 存在影响核心结果的 P0 问题或显著影响质量的 P1 问题 | 查看 `issues` 和 `keep`，有剩余轮次时启动返修 |
| `incomplete` | 审核报告指出关键证据不足 | 运行 `status` 核对记录，查明缺口后再处理 |

### 返修与版本对比

委托人看稿后，按意见的用途选择入口。

| 想做什么 | 使用方式 | 谁会收到 |
| --- | --- | --- |
| 记录选稿理由或实际采用的部分 | [`library note`](#作品资料库) | 只存入本地资料库 |
| 告诉作者哪里显得不自然、希望保住哪些优点 | `repair --author-note "$WORK/feedback.md"` | 仅本轮返修作者 |
| 改变验收标准，例如要求画面包含完整的双手 | `repair --change "$WORK/change.md"` | 本轮及后续作者和审核员 |

如果初稿的结论是 `revise`，运行以下命令。第二轮返修将 `--from v0` 改为 `--from v1`，审核目标改为 `v2`。

```bash
./strata repair "$RUN" --from v0 --dry-run
./strata repair "$RUN" --from v0
./strata review "$RUN" v1
cat "$RUN/v1/result.md"
```

如需补充反馈，在预览和正式派发的两条 `repair` 命令中使用相同的参数和文件。`--author-note` 和 `--change` 可同时使用。预览的 `review_goal` 显示实际送审的要求，`author_note_sha256` 只显示作者反馈的文本摘要。详见[看稿与返修示例](docs/creative-review.md)。

已通过的版本若要继续修改，仍需提供 `--change`。该文件只写新的画面要求，请勿粘贴人评、返修意见、作者交接、工作日志或选择理由。系统可以拦下同名交接和与已登记私有文件字节相同的副本，改写或摘录的内容仍需人工核对。

返修版额外生成 `compare/`。可在 `decision.json` 的 `losses` 中查看两版各自损失的细节。

作者可在工作区根目录写入非空 UTF-8 文件 `HANDOFF.md`，记录未解决的问题、复验方法和需要保留的细节。交稿时单独封存，摘要写入 `snapshot.json`。返修时从封存件恢复到新工作区根目录，作者可更新或移除。保留原文件会继续传给下一轮。交接不进入交付目录、工程审核包或视觉盲审。不要把交接内容放入随场景交付的 `src/`。

派发前核对清单、隔离预检和实际挂载。交接缺失或摘要不同会停止新派发。临时服务故障后，若工作区在 `studies/` 之外有改动，自动重试会停止。先查 `status` 和原工作区，保留已有证据。旧工单沿用冻结的任务模板，已登记的旧快照不会从现有工作区补录交接。独立实验脚本若绕开 `draft`、`repair` 自行打包，需单独接入交接流程。

### 独立复现

要验证某一版能否从源码重建，可指定一个位于仓库和工单之外的新目录。此操作会运行 Blender，不调用在线模型。

```bash
./strata reproduce "$RUN" v0 "$WORK/reproduction-v0"
cat "$WORK/reproduction-v0/package/comparison.json"
```

在 `package/` 中，`proof.png` 来自原场景复渲，`rebuilt.png` 来自源码重建。两者都与交付图比较。独立复现只测量差异，不改写裁决。

新工单在 `prepare` 时冻结 `[render].max_channel_delta`，可用 `--max-channel-delta` 覆盖。范围为 0–255，默认 1，设为 0 要求逐像素一致。审核时，任一复渲图或重建图的任一 RGBA 通道差超过该值，系统会追加 P1 问题并阻止通过。旧工单没有这个字段，复核时保留原规则。

### 从阶段源码开始初稿

在尚未分配 `v0` 的工单上，准备仓外目录 `$WORK/edit`。只将审核过的 Python、JSON 放入 `src/`，把给下一位作者的说明放在同级的 `HANDOFF.md`。建议写清要保留的局部、已复验到哪一步，以及仍需确认的现象。静帧复现与动作播放分别记录。

```bash
STEP="$WORK/steps/start"
./strata checkpoint save "$RUN" "$WORK/edit" "$STEP" --note "保留正脸，检查转头轮廓"
./strata checkpoint verify "$STEP" --inputs-only
./strata draft "$RUN" --checkpoint "$STEP" --dry-run
```

核对 `author_files` 和 `checkpoint` 后，去掉 `--dry-run` 即可正式派发并消耗模型额度。后续照常运行 `./strata review "$RUN" v0`。已有试渲快照也能直接用作 `--checkpoint`，取其冻结输入。工单的 `case.json` 摘要必须相同。新工单需要重新核对底模和脚本，再用新工单保存起点。

工单继续提供冻结底模、参考图、工具和已选作者材料。阶段只补充 `src/` 与可选交接。`v0/seed/` 在本地保留起点和输入记录，阶段目的、旧场景、试渲图、日志和旧裁决都不随起点发放。已有 `v0` 不能用此选项更换起点。外部阶段目录移走后，原工单仍能从已封存的起点核验。

### 阶段快照

已用 `--pinned-base` 建单时，试渲沿用工单里的底模副本。恢复目录含原始参考和工具，只供本地制作。工程审专用图、副本外的资料库和人评不会随阶段导出。继续同一工单时保留原工单目录，`--parent` 记录来源，不替你恢复源码。

作者还在制作或中断时，可单独保存代码，不派发模型，也不运行脚本。以下命令从 `work/v0/src` 取当前的 Python 与 JSON，连同工单冻结输入保存到新目录。恢复时加 `--inputs-only`。

```bash
./strata checkpoint save "$RUN" v0 "$WORK/steps/draft" --note "改眼角之前"
./strata checkpoint restore "$WORK/steps/draft" "$WORK/edit" --inputs-only
```

如果某次对照收据包含 `source_files` 和场景摘要，给 `save` 加 `--study studies/工具名/本次目录` 可核验并保存当时的源码。记录保留收据摘要和相对路径。两种取样都不带走作者包、对照图、会话和已有渲染。源码快照只说明当时保存了哪些文件，验收仍需完整交付和独立复核。父阶段按冻结的 `case.json` 内容核对，同样内容可在不同路径接续。

想比较几次试渲时，可以从已冻结的工单和工作目录的 `src/` 开始。每次指定一个新目录，放在工单、工作目录和源码仓库之外。

```bash
./strata checkpoint run "$RUN" "$WORK/edit" "$WORK/steps/01" \
  --note "核对侧面鼻梁和远眼" --script src/build.py --output scene.blend
./strata checkpoint restore "$WORK/steps/01" "$WORK/edit-02" --inputs-only
# 修改 edit-02/src 后再运行
./strata checkpoint run "$RUN" "$WORK/edit-02" "$WORK/steps/02" \
  --parent "$WORK/steps/01" --note "保留侧面轮廓，调整眼眶" --output scene.blend
```

`run` 先冻结工单输入与源码（Python、JSON），再用空白工作副本在离线 Blender 中执行入口脚本。按脚本实际写出的文件重复传入 `--output`，可选 `scene.blend`、`neutral.blend`、`render.png`、`views/名称.png` 和 `metrics.json`。查看 `input.json` 中的目的、父阶段和改动文件，以及 `result.json` 中的产物摘要或失败原因。试渲失败也能从已冻结输入重试。

完整恢复时省略 `--inputs-only`，会核验并复制输入与产物。恢复目标必须是新目录。快照按目录完整复制并留在本机。只有显式执行此命令才会记录试渲，正式交付和盲审流程不变。

要在回退或大改前保存当前源码，可用 `save`。它不启动 Blender，恢复时使用 `--inputs-only`。保存当前工作区或试渲时会保留可选的 `HANDOFF.md`。试渲临时副本不带作者笔记。按 `--study` 保存历史源码时，当前交接不会混入旧稿。快照只覆盖执行命令时的文件。

```bash
./strata checkpoint save "$RUN" "$WORK/edit-02" "$WORK/steps/pre-edit" \
  --parent "$WORK/steps/02" --note "大改前保留源码和交接"
./strata checkpoint verify "$WORK/steps/pre-edit" --inputs-only --parent "$WORK/steps/02"
./strata checkpoint restore "$WORK/steps/pre-edit" "$WORK/recovered" --inputs-only
```

`verify` 和 `restore` 可用 `--parent` 检查直接父阶段的结果摘要、所属工单和源码增删改。目录名相同也按内容区分。未指定父目录时只核验本阶段。新记录的 `parent.relative` 相对于子快照目录，仅供定位。新版试渲在启动前写入 `input.sha256`，即使进程中断且没有结果记录，也可核验输入后只恢复输入。

### 跨机器核对基座

```bash
./strata base
./strata base --freeze "$WORK/strata-copy"
(cd "$WORK/strata-copy" && sha256sum -c SHA256SUMS && ./strata base)
```

对比两机 `base` 输出即可检查清单内运行代码、工具和模板的内容是否一致。使用工作区实际文件，覆盖尚未提交的模块。新工单、角色计时记录和阶段输入保存 `base_sha256`，`status` 提示版本差异。冻结副本另含测试、配置示例和说明，完整清单见 `SHA256SUMS`。不包含项目、登录、私有笔记、机器配置或外部依赖。请另核对 Blender、CLI 及 Python 环境。原始工单中的绝对路径仍需保留。

## 作品资料库

把资料库放在源码仓库和工单之外。下面以同一工单中已审核的 `v0` 和 `v1` 为例。只有初稿时跳过第二条 `add`。请把示例人评换成实际原话，没有反馈就跳过 `note`。

```bash
LIB="$HOME/strata-work/library"
./strata library add "$LIB" "晨光" "$RUN/v0"
./strata library add "$LIB" "晨光" "$RUN/v1"
./strata library note "$LIB" "晨光" v0 '我更喜欢初稿的眼睛。'

# 下次打开终端，只需指定同一个资料库
LIB="$HOME/strata-work/library"
./strata library find "$LIB" "眼睛"
./strata library find "$LIB" "晨光"
```

- `add` 核对工单、裁决、快照清单与原图的对应关系，只复制原图和 `decision.json`，保留原裁决路径。同一作品名下的同一版不会被覆盖。
- `note` 每次追加一条人评。转述时加 `--paraphrase-from "访谈纪要第 3 行"` 注明出处。局部关键词 `--part "眼神"`、原评分 `--score "8/10"`、理由 `--reason "目光自然"` 和实际采用情况 `--adoption "只采用配色"` 均可单独选填。
- `find` 按作品名或人评中的文字匹配，返回 JSON。打开 `image` 看原图，`decision` 指向裁决副本，`source` 指向原裁决。即使 `v1` 通过审核，偏好仍可记在 `v0`，此时 `v1` 的 `feedback` 仍为 `[]`。

这三条命令都在本地运行，不调用模型。人评不写回工单，不改变审核结论，也不进入盲审。

**按匿名主图核对版本。** 两版都已存入后，可用 `--shown` 指定比较轮次和实际展示的文件。以下假设看稿人选中的图是 `v1` 这轮比较中的 A，解盲后对应 `v0`。

```bash
./strata library note "$LIB" "晨光" v0 '我更喜欢 A 的眼神。' \
  --shown v1 "$RUN/v1/compare/package/A.png"
```

每轮 A、B 随机分配。匿名原图可以改名，截图或重新压缩的文件无法通过核对。若所记版本不符或两张主图无法区分，命令会停止写入。详见[匿名图如何对回版本](docs/creative-review.md#匿名图如何对回版本)。

### 按名接续指定底模

没有标准裁决的历史场景也可单独登记起点。名称应包含版本。先从已核准的选择记录取出 SHA-256，并将其赋给 EXPECTED。不要用待验文件自己算出的值代替选择记录。

```bash
./strata library pin "$LIB" "晨光初稿" "$PROJECT/assets/base.glb" --sha256 "$EXPECTED"
./strata library locate "$LIB" "晨光初稿"
./strata prepare "$PROJECT" "$WORK/run-002" --model your-model-id --pinned-base "$LIB" "晨光初稿"
```

登记只存路径和摘要，不复制资产，不参与审核、人评或 find。取回需要原件仍可访问。prepare 会核对原件和冻结后的副本。如果命令行或项目已有底模，生效的底模也必须和登记版逐字节一致。名称、登记路径和选择记录只供调度端查看。该功能依赖可信本地索引，无法防止有人同时改动索引和原件。已有工单复核仍使用自己的冻结副本。

## 可选工作流

### 选择画纸风格

[风格来源与致谢](#古风画纸风格致谢)

**古风动画风格（画纸风格）**适合以线条和淡彩表现人物的委托。古装题材本身不会触发它。画纸感来自衣褶的明暗分组、发丝的用线、皮肤上薄而透的色层，换成素色背景也应看得出来。

在 `prepare` 时加 `--style gufeng-paper`。以下示例沿用快速开始的变量，从参考图起稿，请先移除项目配置中的 `base`。要沿用底模，保留配置并去掉 `--from-scratch`。

```bash
PAPER="$WORK/run-paper"
./strata prepare "$PROJECT" "$PAPER" --blender "$BLENDER_BIN" --model your-model-id \
  --from-scratch --style gufeng-paper
./strata draft "$PAPER" --dry-run
```

在 `author_files` 中核对 `tools/capabilities/gufeng-paper/README.md`。初稿和返修作者都收到建单时冻结的[同一份指南](src/strata/styles/gufeng-paper/README.md)。它独立于完整的 `anime-character-studio` 技能，不需要旧工程。可同时选择其他名称的 `--capability`。省略 `--style` 时不发放风格指南。

指南只给作者。若风格也要纳入盲审，请在画面需求中写明能看见的效果，例如「古风动画风格（画纸风格），脸上是轻薄的暖色，眼睑和发束的线条有轻重，转到斜侧面仍能读清眉眼和脸缘」。审核员只看到公开目标和获准的画面材料。指南与作者记录都不进入工程重建。

**看稿时**，如果脸像上釉的陶瓷，可以用同机位检查额鼻连续亮带、眼窝灰影和腮红边界。再看斜侧面，确认减弱明暗后鼻尖、脸颊和下颌还有体积。用旧源码重建能核对工程，检验风格能否从零重现要另开无底模、无旧源码的工单看成图。

### 按需给作者增加材料

作者可以单独拿到工具、技能和经验说明。默认不附加。先在仓库、项目参考目录和工单外准备一个可信来源，逐项核准文件内容、用途及发放权。下面的例子给下一份工单加一张用光提示卡。

```bash
mkdir -p "$WORK/lighting"
printf '%s\n' 'Check the cheek highlight against the background.' > "$WORK/lighting/README.md"
PACK="$WORK/catalog/lighting"
DIGEST="$(./strata capability pack "$WORK/lighting" "$PACK" \
  --name lighting --kind guide --purpose '棚拍人像的高光检查' --file README.md)"
./strata capability list "$WORK/catalog"
NEXT="$WORK/run-light"
./strata prepare "$PROJECT" "$NEXT" --blender "$BLENDER_BIN" --model your-model-id \
  --capability "$PACK" "$DIGEST"
./strata capability list "$WORK/catalog" --for-run "$NEXT"
```

- `tool` 和 `guide` 以 `README.md` 为入口，放入作者的 `tools/capabilities/名称/`。说明包只收 Markdown 和 PNG、JPEG。工具和 `skill` 可另含 Python、JSON、YAML。技能用 `SKILL.md`，放入 `.agents/skills/名称/`。逐个重复 `--file` 列出依赖，不递归带入旁支文件。打包程序不执行这些代码。
- 专用工具可以在打包时重复给出 `--bind`，例如 `--bind assets/base.blend 底模的SHA256` 和 `--bind ref/002.jpg 原设的SHA256`。用工单中归一后的名字和文件摘要。输入缺失或内容不符就无法建单。列表中的 `mismatches` 只反映这些绑定，适用题材和风格需要选包人判断。`selected` 表示该工单选过完全相同的清单。多个包逐个重复 `--capability 目录 清单摘要`，同一工单内名称唯一。
- 建单后按冻结副本发放，返修继续使用同一组材料。选用理由保留在工单记录里。材料目录不加入盲审、工程审核、干净重建或作品快照。作者输出的内容另行检查，所需的独立重建源码应放入 `src/`。不要把私有材料写进公开需求或交付文件。摘要只能核对内容，不能证明来源可信或确认许可。
- 初稿快照完成后，运行 `./strata capability report "$NEXT" v0` 核对实际发放和终次作者公开命令中提到的路径。若发生重试或恢复，`prior_attempt` 单列第一次的状态与命令线索。每组行号指向各自的 `run.events.jsonl`。命令中没有路径时仍可能用过该包，命令成功也不足以判定采纳和改善。复核请看工具产物、改动前后的源码和同条件复测。

如已保留参考对照收据，可在 `report` 后逐次追加 `--study studies/工具名/本次目录`。收据 `receipt.json` 的 `inputs` 和 `outputs` 用工作区相对路径对应 SHA-256。输入值也可用含 `sha256` 的对象。输入须包含已发放的 `tool` 包中的 Python 文件和工单参考图。每个列出脚本的工具若绑定了参考图，本次输入应包含其中至少一张。只列 `skill` 包内的脚本无法核验工具使用。其余固定输入与工单或作品快照核对。将每张 `views/名称.png` 或 JPEG 同名复制到本次目录下的 `views/`，用 `snapshots` 记录原路径到副本路径的映射。除收据外，目录内文件都须列入输出。报告中的 `current_view_matches` 比较留存副本与工作区现图，缺图记为 `null`。工作区可以继续变化，正式作品以快照为准。作者自报的清单不证明文件由何程序生成，机位仍要单独核实。

若工具同时保存 `source/src/` 下的源码，可在收据加 `source_files`（`src/...` 路径到 SHA-256）和 `scene_sha256`（`scene.blend` 与 `neutral.blend` 到 SHA-256）。报告会把源码和主场景摘要分别与正式快照比较。历史稿与定稿可以不同。这只记录检查时的文件状态，证明能从这些源码生成对应图像还需独立重建。

### 未交卷的本地复查

作者派发有可核实的失败、停止或超时终态，且版本没有后续记录时，可用 `--unfinished` 只读核对原请求、派发证据和留下的对照。结果保留状态、退出码、原事件流摘要和 `delivered: false`。这不会派发、续时、冻结交付或改变审核状态。仍在运行、缺少进程终态或校验失败的尝试不可用。收据中留存的源码按实际副本核对，没有正式快照可供比较。

在 `studies/` 下另开工作目录的试稿，若收据按该目录记录相对路径，可在 `capability report` 和 `checkpoint save` 显式指定 `--study-root`。一次只指定一个目录，所有 `--study` 均从此处起算。主工作区和另支的现图可能不同，请分开核对。下面以另支留样为例。

```bash
./strata capability report "$NEXT" v0 --unfinished \
  --study-root studies/variant --study studies/reference/001
./strata checkpoint save "$NEXT" v0 "$WORK/variant-source" --note '保留另支源码' \
  --study-root studies/variant --study studies/reference/001
```

### 让视觉审核看到其他角度

全身正面无法说明侧面或转头时的遮挡。需要查看特定角度时，在建单命令中追加以下选项。默认仍只审主图。

```bash
--review-camera "$WORK/cameras.py" "$APPROVED_SHA256" \
--review-view front --review-view left45 --review-view right45
```

先独立检查机位脚本和摘要，确认脚本只展示本次允许的场景内容。程序会执行该脚本，请只使用可信来源。脚本只收到交付的 `scene.blend`、`tools/blender.sh`、`tools/scene.py` 和自身 `src/views.py`。从工作目录运行 `bash tools/blender.sh run src/views.py`，产出恰好所列的 `views/名称.png`。名称用小写字母开头，限小写字母、数字、短横线和下划线，共 1 至 32 个字符。视角名对盲审可见，不要携带身份或版本。角度和灯光由脚本负责，程序不根据名字猜测机位。

审核开始前，在无登录、无外网的临时副本中补渲一次，补渲时限与单个审核角色相同，另计运行时间。新旧同一视角须同尺寸，允许与主图不同。附图必须为非空的 8 位 RGB 或 RGBA PNG。只有去除元数据的图片随主图进入视觉审和比较审，例如 `A/left45.png`。同一版本的主图和各角度共享标签。审核员声明证据充分时，所列检查路径需覆盖所有附图。该声明不能替代对审核依据的检查。

补渲脚本、图片、运行记录和摘要保留在版本的 `inspection-views/`。它们独立于原作品快照、作者工作区和工程审核包。成功后再次审核只核对已冻结的附图，不重复渲染。补渲失败可查看 `inspection-views-failed-*/` 中已产生的日志，在尚未派发审核的情况下重试。已冻结的脚本、视角名单或交付变更时另建工单。

### 指定工程审核参考图

工程审默认不附参考图。若需核对指定画面，可在 `prepare` 时追加 `--engineering-ref 9`。核对两张时逐张指定，例如 `--engineering-ref 1 --engineering-ref 2`。编号按路径排序并跳过隐藏项后从 1 开始，每个编号只能选一次。派发前请核对 `case.json` 中的来源和授权。

重建和测差完成后，只有选中的匿名 PNG 副本会加入工程审核包。重编码去掉元数据，画面中可见的文字仍会保留。报告标记证据充分时，须在 `inspected` 中列齐指定路径（如 `ref/001.png` 和 `ref/002.png`），问题应指向受影响的交付文件。作者和盲审的输入不变，独立复现不附图。

### LayerFS 作者历史（新工单默认开启）

`prepare` 默认查找 PATH 中的 `layerfs`。本机配置 `[tools].layerfs` 可指定安装路径，命令行 `--layerfs /绝对路径/bin/layerfs` 优先。找不到程序时建单会报错，显式传入 `--no-layerfs` 可关闭本工单的历史记录。旧工单沿用原配置。直接调用其他脚本派发作者时，需单独接入记录和挂载流程。

已在 Linux x86_64 上用 LayerFS 2.0.0、Codex CLI 0.179.0 测试。需要完整发行目录（含 `bundle/linux-x86_64/layerfs-daemon`）、可用的 FUSE 3、`ip` 和原有隔离权限。Strata 记录两个二进制的摘要。请保留对应版本供恢复使用。

每次作者派发有独立的仓外目录和常驻挂载。作者在原生工作区创作，提示词不变。基座用前置钩子串行安排命令和补丁，收到官方完成事件后核对内容，向挂载传输有变化的文件。异步命令等实际完成才记账。命令失败留下的改动也记录，起点始终由后端确认。之后即使文件时间相同也会核对完整内容摘要，内容未变时复用上一步的提交号，保留事件和步骤，不重复请求提交。列表的统计写到标准错误，工具总数还包括不触发快照的工具。其余工具在索引中关联最近完成的版本。它不记录同一命令内部的每次写入。请避免让脱离命令的后台任务继续写文件。

历史包括工作区中的 Python、JSON、Markdown、TXT、Blend、PNG、JPG、JPEG 和 EXR 文件，跳过隐藏文件、缓存及顶层 `tools/`、`ref/`、`assets/`。冻结输入仍在 `$RUN/input`。每次派发的 `prompt.txt`、`request.json`、`run.events.jsonl` 和收据由 Strata 独立保留。历史索引把工具、事件行、版本与这些证据关联。原生交付、交接和盲审包沿用原清单。独立备份仍需保留。

```bash
./strata prepare "$PROJECT" "$RUN" --blender "$BLENDER_BIN" --model "$MODEL"
./strata draft "$RUN"
H="$RUN/v0/author/history-1"
./strata history list "$H"
./strata history list "$H" --changes-only   # 跳过起点及未变步骤，保留原步骤号
# 第 0 步是起点。按列表选择含目标文件的步骤，恢复到全新目录
./strata history restore "$H" "$WORK/part" --step 5 --path src/build.py
./strata history fork "$H" 5 profile
./strata history restore "$H" "$WORK/profile" --branch profile
# 修改完整副本后，使用上条命令返回的完整 commit 值
./strata history save "$H" profile "$WORK/profile" --expected "$COMMIT"
# 同样创建并修改另一个分支 cheeks 后，合并到新分支
./strata history merge "$H" profile cheeks combined
./strata history restore "$H" "$WORK/combined" --branch combined
```

用 `status` 查看记录数和封存状态。派发期间独占历史，结束后再操作。分支命令仅供宿主使用，不会自动改变正式版。工作副本缺少旧文件时，`save` 默认停止，仅在明确要删除时加 `--allow-delete`。分支已前移时请重新恢复。遇到合并冲突，保留两份输入单独处理。

提交失败、缺少完成事件或发现并发写入时停止放行，保留原生工作区和已取得的证据。未封存历史仅供列出和恢复已写入的步骤。已封存交付的复渲和盲审只核对 Strata 的索引与步骤摘要，无需挂载 LayerFS 存储。

## 持久研发主控

用 `./strata controller` 启动独立研发会话。主控默认可把可并行的任务分给子代理，自行核对结果，紧密相关的工作仍由主控处理。子代理共享研究上下文，其意见不能充当正式盲审。静帧作者、视觉盲审、版本比较和工程审核继续使用禁止分派的隔离会话。

在满足下方 Linux、Blender 和 Codex CLI 环境要求后，指定仓外专用目录、任务文件和模型。示例中的 `$LAB` 为该目录，`$MODEL` 为已登录账号可用的模型名。

```bash
./strata controller "$LAB" --task plan.md --model "$MODEL" --dry-run
./strata controller "$LAB" --task plan.md --model "$MODEL"
./strata controller "$LAB" --task next.md --model "$MODEL" --resume
```

预览只打印命令和提示。实际调用每次执行一轮，默认时限为 20 分钟，可用 `--minutes` 调整。主控能读取 `$LAB/work/` 中的材料，可在该目录留下交接。只放获准共享的材料。各轮指令、原始 `run.events.jsonl` 和用量保存在 `$LAB/turns/`。专属会话保存在 `$LAB/session/`，续接前核对主线程及历轮证据。请保留原目录，勿将会话目录或原始日志放入盲审包。

## 配置

同一设置按 **命令行参数 → 项目配置 → 本机配置 → 程序默认值** 的顺序取值。两份 TOML 均可省略。TOML 相对路径从配置文件所在目录解析，命令行相对路径从当前工作目录解析。

| 范围 | 文件或入口 | 可配置内容 |
| --- | --- | --- |
| 本机 | [machine.example.toml](configs/machine.example.toml) | Blender、Codex、LayerFS 路径，GPU 共享锁，默认模型与推理强度 |
| 项目 | [project.example.toml](configs/project.example.toml) | 需求、底模、参考目录、尺寸、复现容差、时间预算、模型与推理强度 |
| 本次运行 | `./strata prepare --help` | 覆盖上述选项，或通过 `--machine` 指定另一份本机配置 |

本机配置默认位于 `${XDG_CONFIG_HOME:-$HOME/.config}/strata/machine.toml`，项目配置位于 `$PROJECT/project.toml`。模型标识需要显式设置。推理强度默认为 `high`，作者每轮限时 1–60 分钟，每个审核角色限时 1–20 分钟，默认取上限。

宿主可执行文件和共享锁只能通过本机配置或命令行指定。手动运行 [Blender 工具](src/strata/tools/README.md) 时，若修改过共享锁，请将环境变量 `STRATA_GPU_LOCK` 设为同一路径。

**并行保留多套安装。** 可以为每套环境各保存一份[本机配置](configs/machine.example.toml)，在 `prepare` 时用 `--machine` 选择。以下命令沿用项目中的素材和尺寸，改用另一份本机配置。此时省略 `--blender` 和 `--codex`，否则命令行会覆盖文件里的路径。

```bash
./strata prepare "$PROJECT" "$WORK/run-002" --machine /path/to/alternate.toml --model your-model-id
```

建单时会记录 Blender 可执行文件的摘要和 Codex 路径。不要原地替换旧工单依赖的程序。复验其他版本时，请按[适配记录](docs/compatibility.md)注明实际版本、执行了哪项检查、成功或失败的范围。

## 怎样验证一项能力

**返修比较回答「这一版变好了吗」。验证 Skill 还要回答「拿掉它，结果会怎样」。** 返修作者已看过上一版及反馈，不能直接把两轮结果当作独立对照。

1. 先写下要改善的地方，以及一个不能损失的优点。例如检查侧面轮廓，同时保留正面神态。
2. 分别准备基线和候选两个独立工单。固定输入、模型、推理强度和预算，只改变要验证的那一项。
3. 分开记录盲评偏好、工程复建结果、耗时和失败次数。没有改善、无法判断或出现退化，也值得提交。

当前 CLI 自动比较同一工单的相邻版本。跨工单对照需要自行组织并隐藏版本映射。提交结果前请看[贡献指南](CONTRIBUTING.md)，维护分工和验证计划见[项目方向](docs/direction.md)。

## 仓库结构

```text
strata/
├── strata                       # 命令行入口
├── configs/                     # 本机和项目的 TOML 示例
├── docs/                        # 项目方向、版本适配与验证方法
├── CONTRIBUTING.md              # 贡献及实验要求
├── src/
│   ├── cli.py                   # 建项与命令分发
│   ├── run.py                   # 加载工作流依赖并启动调度
│   └── strata/
│       ├── core/                # init 写入项目的通用模板
│       ├── dispatch/            # CLI 进程、事件记录和盲审材料打包
│       ├── styles/              # 建单时可单独选择的作者风格指南
│       ├── tools/               # Blender、几何检测和图像比较工具
│       ├── settings.py          # 配置解析与参数校验
│       ├── base.py              # 运行代码摘要和独立副本
│       ├── checkpoint.py        # 阶段保存、试渲、核验和恢复
│       ├── casefiles.py         # 工单输入和交付快照
│       ├── capabilities.py      # 作者材料和使用记录
│       ├── controller.py        # 独立的研发主控会话
│       ├── layerfs.py           # 作者历史与分支恢复
│       ├── review_views.py      # 独立机位补渲和核验
│       ├── library.py           # 本地作品、人评与原图查找
│       ├── briefs.py            # 作者与审核员的任务说明
│       ├── pipeline.py          # 版本流程和命令实现
│       ├── jobs.py              # 会话派发、计时与中断处理
│       ├── isolation.py         # 隔离环境的构造与自检
│       ├── sandbox.sh           # Linux 命名空间和文件挂载
│       ├── inspection.py        # 几何检查、复渲与重建
│       ├── reviews.py           # 独立审核与结果汇总
│       └── report.schema.json   # 审核报告格式
├── tests/                       # 自动化测试与 Blender 测试场景
├── AGENTS.md                    # 仓库协作约定
├── LICENSE
├── README.md                    # 中文说明
└── README.en.md                 # 英文说明
```

## 常见问题

**为什么能运行 `init`，却无法启动制作？**

`init` 只创建项目。完整派发还会检查登录状态、Linux 权限、挂载能力和 CLI 安装布局。确认已运行 `codex login`，并检查安装包是否包含 `bin/codex` 和 `codex-path/rg`。可单独运行 `bash tests/run_tests.sh isolation` 验证隔离环境。

**运行中断后，可以直接重试吗？**

先运行 `./strata status "$RUN"`。如果调度器仍持锁或进程还活着，请等待。仅当确认外部故障终止了首次调度、相关进程已退出且仍在原时限内，才在原 `draft`、`repair` 或 `review` 命令末尾加 `--recover-interrupted` 尝试恢复一次。例如 `./strata draft "$RUN" --recover-interrupted`。从阶段起步的版本已保存起点，恢复时可以省略 `--checkpoint`。恢复沿用原工单和截止时间，保留中断的事件流。新作者会话承接核验过的工作区和草稿，审核则沿用相同材料。已超时、已有终稿或原始记录缺失时无法补发。

**哪些文件适合分享？**

请从 `snapshot/` 选择交付物，先检查素材许可、嵌入资源和文件元数据。凭据交给 Codex CLI 管理，切勿写入 TOML。工单包含本机路径、输入素材、提示词和原始 `*.events.jsonl`，请保留在本地。若模型没有回传标识，记录只能确认请求参数。为了复核历史记录，请保留原程序版本和运行路径。

## 开发与测试

本地研发笔记可放在仓库根目录的 `private/`，由 Git 忽略，需单独备份。项目、素材和工单仍放在仓库外。发布源码时先核对 `git ls-tree -r --name-only HEAD` 的文件清单，再用 `git archive --format=zip --prefix=strata/ -o ../strata.zip HEAD` 导出已检查的提交。忽略规则对已跟踪的文件无效。

下列测试均不调用在线模型。`all` 包含 Linux 隔离测试，真实 Blender 测试需单独运行，使用上面导出的 `BLENDER_BIN` 或 PATH 中的 Blender。

```bash
bash tests/run_tests.sh core       # 建项与覆盖保护
bash tests/run_tests.sh tools      # 几何和图像工具
bash tests/run_tests.sh dispatch   # 模拟派发、事件校验与盲审打包
bash tests/run_tests.sh pipeline   # 配置、模拟制作、审核、返修和作品资料库
bash tests/run_tests.sh all        # 以上测试和真实隔离测试
bash tests/run_tests.sh tools --real
STRATA_TEST_LAYERFS="$(command -v layerfs)" bash tests/run_tests.sh pipeline
```

提交改动前请运行相关测试。报告问题时，请提供复现步骤、依赖版本和脱敏后的错误信息。

## 古风画纸风格致谢

[古风画纸风格](src/strata/styles/gufeng-paper/README.md)的视觉灵感来自 [@dycwjb5992363（X）](https://x.com/dycwjb5992363) · [@ycwdjb599-hub（GitHub）](https://github.com/ycwdjb599-hub) 的 [Anime Character Studio](https://github.com/ycwdjb599-hub/anime-character-studio)。Strata 团队独立整理风格指南并实现 Blender 流程。[查看风格来源与署名范围](src/strata/styles/gufeng-paper/CREDITS.md)。

## 许可证

Strata 采用 [MIT 许可证](LICENSE)，版权归 Strata Contributors 所有。
