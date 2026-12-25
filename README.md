# Strata

**简体中文** · [English](README.en.md)

**Strata 是一个轻量、可扩展的 AI Agent 能力开发与验证框架。**

给同一个模型加一份轮廓标注，角色的侧脸会更像参考图吗？正面的神态还能保留吗？Strata 帮你保留输入和交付物，对照加入一项能力前后的效果、代价与退化。

**能力（Capability）** 可以是一份风格指南、一个测量工具、一套提示词或一套工作流。Skill 是其中一种交付形式，以 `SKILL.md` 为入口。比如，[古风画纸](docs/workflows.md#选择画纸风格)是一份可以独立使用的风格指南。

**当前可用 · Blender 角色静帧**

提供参考图和画面需求，选择从零建模或提供底模。Strata 通过 Codex CLI 分开制作与审核，交付一张静帧、可编辑场景和重建脚本。你可以查看相邻两版的匿名比较报告，也可以在干净目录中从源码重建场景。每个工单支持初稿和最多两轮返修。请自备角色素材。

## 按任务选择入口

| 你要做什么 | 从哪里开始 |
| --- | --- |
| 做一张静帧 | [快速开始](#快速开始)中先建单、预览，再决定是否派发制作和审核 |
| 接手续作或找回旧稿 | 先查[工单状态](#如何接手已有工作)，区分[会话续接](docs/sessions.md)、[阶段源码](docs/workflows.md#阶段快照)与 [LayerFS 分支](docs/storage.md#分支与回退) |
| 核验一次交付 | 在新目录[独立复渲和重建](#独立复现)，本地检查无需调用模型 |
| 判断一项能力有没有用 | [先查已有轨迹](docs/experiments.md#从已有轨迹选择辅助)，需要新对照时用 `experiment plan` 锁定单一变量，再匿名比较 |
| 连续验证多组对照 | 用 [`batch plan`](docs/batch.md) 预览已登记的实验对。核准计划后 `batch run` 才会消耗模型额度 |
| 复用流程和结论 | 用 [`workflow`](docs/workflow-ledger.md) 记录版本、交接与选稿。复用结论前[核对复现声明](docs/experiments.md#复用结论前核对版本) |

Blender 是第一个应用。也可以在没有 Blender 或模型登录的环境里运行[离线脚本](docs/steps.md)。工作流与本机批次仍在实验中，社区目录和自动模型推荐尚在规划。命令行和审核报告使用中文。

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
| 希望保留古风动画的淡彩和线条 | 建单时用 [`--style gufeng-paper`](docs/workflows.md#选择画纸风格)，可从零建模或沿用底模 |
| 已选定整份底模或自包含的场景 | [按名接续指定底模](docs/workflows.md#按名接续指定底模)，建新工单时用 `--pinned-base` |
| 原底模和一份能重建造型的脚本 | 在原底模上[从阶段源码开始初稿](docs/workflows.md#从阶段源码开始初稿)，避免对成品重复施加脚本中的修改 |
| 只喜欢旧稿的某个局部 | [记录人评](docs/workflows.md#作品资料库)，把核准的局部图和适用范围作为[作者材料](docs/workflows.md#按需给作者增加材料)。保留原审核结论 |
| 已有正式交付 | [独立复现](#独立复现)或 `review`。有裁决后按[返修流程](#返修与版本对比)处理 |
| 制作中断，已有部分源码 | 先看[中断恢复条件](docs/sessions.md)。需要另开探索时可[保存阶段快照](docs/workflows.md#阶段快照) |
| 从另一台机器取回存档 | 核对[备份清单与恢复步骤](docs/storage.md)，同一批次只由一台机器派发 |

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
| 模型与推理强度 | 依账号和执行端而定。一项能力的收益需按任务和模型分别验证 | `[model].name`、`reasoning_effort` 或 `--model`、`--effort` |

在[版本与适配记录](docs/compatibility.md#现有记录)中查看分版本的隔离、批次和重建结果。批次测试使用真实 Blender 与 LayerFS，模型响应用离线程序模拟。

**当前静帧流程的运行条件**

- 新工单默认启用 [LayerFS 作者历史](docs/workflows.md#layerfs-作者历史)，需要完整的 Linux x64 安装、FUSE 3 和 `ip`。不需要逐步历史时，给 `prepare` 加 `--no-layerfs`。事件流和独立会话仍会保留。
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
- **从零建模**时跳过底模复制，移除 `project.toml` 中的 `base`，并在下一步的 `prepare` 命令后追加 `--from-scratch`。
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

`prepare` 冻结本次输入和有效配置。修改设置后另建工单。作者专属的附加交付说明可用 `--delivery "$WORK/delivery.md"` 提供。作者另交的附图由项目方另存、另审。需要独立机位时请在建单时[指定角度](docs/workflows.md#让视觉审核看到其他角度)。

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

新工单默认允许复渲和干净重建的最大单通道差为 1/255（按全图所有像素的 RGBA 单点最大值计算，用来兜住同机同 GPU 的正常浮点舍入）。可在建单时用 `--max-channel-delta` 或项目配置 `[render].max_channel_delta` 设置 0 至 255 的整数；若项目使用了降噪器或软件/跨后端渲染且确认存在孤立边缘抖动，可在建单时显式放宽。超过限值会自动产生工程 P1 项触发返修，旧工单沿用原裁决规则。

## 查看结果

先打开 `$RUN/v0/snapshot/render.png` 看成图，再阅读 `$RUN/v0/result.md`。要接入自己的工具，可读取同目录的 `decision.json`。

要验证作者制作后能否发现问题，先封存首答，再复制该次会话和相应工作材料，在隔离副本上按原线程 ID 续接。另存后续事件流。全新会话的判断只能说明独立读图能力。会话、原始日志和续接记录仅限本地，禁止放入交付、作者输入或盲审包。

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
| 记录选稿理由或实际采用的部分 | [`library note`](docs/workflows.md#作品资料库) | 只存入本地资料库 |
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

## 可选工作流

按需要选择[进阶操作](docs/workflows.md)。只有明确选择的风格指南和能力包才会交给作者。

| 想做的事 | 对应入口 |
| --- | --- |
| 在已确认的造型上继续制作 | [阶段源码与快照](docs/workflows.md#从阶段源码开始初稿) |
| 给作者添加指南、工具或 Skill | [打包、绑定和核对作者材料](docs/workflows.md#按需给作者增加材料) |
| 保留淡彩与有轻重的线条 | [古风画纸风格](docs/workflows.md#选择画纸风格) · [风格来源](#古风画纸风格致谢) |
| 检查斜侧面或背面 | [补充审核视角](docs/workflows.md#让视觉审核看到其他角度) · [工程参考图](docs/workflows.md#指定工程审核参考图) |
| 查找改动，恢复中间一步 | [LayerFS 作者历史](docs/workflows.md#layerfs-作者历史) · [未交卷复查](docs/workflows.md#未交卷的本地复查) |
| 保留人评和版本 | [作品资料库](docs/workflows.md#作品资料库) · [看稿与返修](docs/creative-review.md) |
| 换机器或接手研究 | [冻结基座](docs/workflows.md#跨机器核对基座) · [持久研发主控](docs/workflows.md#持久研发主控) |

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

**要判断一项能力的贡献，先看同一任务拿掉它会怎样。** 返修作者已看过上一版及反馈。相邻版本比较能说明作品改了什么，单独验证一项能力还需要独立对照。

1. [先查已有轨迹](docs/experiments.md#从已有轨迹选择辅助)，看作者自行解决了什么。写下要改善的地方和一个不能损失的优点。例如检查侧面轮廓，同时保留正面神态。
2. 需要新对照时，分别准备基线和候选两个独立工单。固定输入、模型、推理强度和预算，只改变要验证的那一项。
3. 分开记录盲评偏好、工程复建结果、耗时和失败次数。没有改善、无法判断或出现退化，也值得提交。

[单对实验](docs/experiments.md#在制作之前锁定对照)用 `experiment plan` 登记两份新工单。`experiment compare` 独立盲评两份初稿，结果只写入实验目录。`experiment report` 汇总证据，`experiment record` 留下取舍理由。

[本机批次](docs/batch.md)只接收从原始输入起步、尚未派发的严格对照。`--jobs` 限制并行实验对数。遇到已识别的限流或缺证时停止领取新命令，在途任务可能继续。先查 `batch status`，核对用量和原工单后再继续。提交结果前请看[贡献指南](CONTRIBUTING.md)。

## 仓库结构

```text
strata/
├── strata                       # 命令行入口
├── configs/                     # 本机和项目的 TOML 示例
├── docs/                        # 方向、适配、看稿与进阶工作流
├── workflows/                   # 单次制作、分阶段交接和离线集成示例
├── CONTRIBUTING.md              # 贡献及实验要求
├── src/
│   ├── cli.py                   # 建项与命令分发
│   ├── run.py                   # 加载工作流依赖并启动调度
│   └── strata/
│       ├── core/                # init 写入项目的通用模板
│       ├── dispatch/            # CLI 进程、事件记录和盲审材料打包
│       ├── styles/              # 建单时可单独选择的作者风格指南
│       ├── tools/               # Blender、几何检测和图像比较工具
│       ├── files.py             # 文件清单与原子发布
│       ├── catalog.py           # 能力包与摘要
│       ├── codex.py             # Codex CLI 参数与运行时
│       ├── steps.py             # 离线脚本执行与独立检查
│       ├── workflow.py          # 流程声明、选择与执行记录
│       ├── still.py             # 静帧交付与审核约定
│       ├── still_workflow.py    # 静帧工单与跨阶段交接
│       ├── settings.py          # 配置解析与参数校验
│       ├── base.py              # 运行代码摘要和独立副本
│       ├── checkpoint.py        # 阶段保存、试渲、核验和恢复
│       ├── casefiles.py         # 工单输入和交付快照
│       ├── capabilities.py      # 作者材料和使用记录
│       ├── batch.py             # 本机实验批次、并发与停发
│       ├── experiment.py        # 静帧对照、用量与取舍记录
│       ├── provenance.py        # 脱敏复现声明与版本核验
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

先运行 `./strata status "$RUN"`。确认首试因外部中断退出、锁已释放、仍在原时限内且没有终稿，再按[恢复条件](docs/sessions.md)核对证据。恢复会调用模型，最多补发一次，原始事件和首试会话保留。从阶段起步的版本已保存起点，恢复时可以省略 `--checkpoint`。

- 普通作者首试有完整中断收据和会话摘要时，可在原 `draft` 或 `repair` 命令后加 `--resume-thread "$THREAD"`，显式选择已核验的线程。预登记对照的初稿禁用此方式。
- 需要新会话时，在原命令后加 `--recover-interrupted`。作者承接核验过的工作区，`review` 和 `experiment compare` 只向新会话提供原审核材料。

**哪些文件适合分享？**

请从 `snapshot/` 选择交付物，先检查素材许可、嵌入资源和文件元数据。凭据交给 Codex CLI 管理，切勿写入 TOML。工单包含本机路径、输入素材、提示词和原始 `*.events.jsonl`，请保留在本地。若模型没有回传标识，记录只能确认请求参数。为了复核历史记录，请保留原程序版本和运行路径。

## 开发与测试

项目、素材、工单、研发笔记和原始日志放在仓库外，单独备份。发布源码时先核对 `git ls-tree -r --name-only HEAD` 的文件清单，再用 `git archive --format=zip --prefix=strata/ -o ../strata.zip HEAD` 导出已检查的提交。忽略规则对已跟踪的文件无效。

下列测试均不调用在线模型。`all` 包含 Linux 隔离测试，真实 Blender 测试需单独运行，使用上面导出的 `BLENDER_BIN` 或 PATH 中的 Blender。

```bash
bash tests/run_tests.sh core       # 建项与覆盖保护
bash tests/run_tests.sh tools      # 几何和图像工具
bash tests/run_tests.sh dispatch   # 模拟派发、事件校验与盲审打包
bash tests/run_tests.sh pipeline   # 配置、模拟制作、审核、返修和作品资料库
bash tests/run_tests.sh isolation  # Linux 隔离与恢复，LayerFS 实测条件见适配记录
bash tests/run_tests.sh all        # 以上测试和真实隔离测试
bash tests/run_tests.sh tools --real
STRATA_TEST_LAYERFS="$(command -v layerfs)" bash tests/run_tests.sh pipeline
```

提交改动前请运行相关测试。报告问题时，请提供复现步骤、依赖版本和脱敏后的错误信息。

## 古风画纸风格致谢

[古风画纸风格](src/strata/styles/gufeng-paper/README.md)的视觉灵感来自 [@dycwjb5992363（X）](https://x.com/dycwjb5992363) · [@ycwdjb599-hub（GitHub）](https://github.com/ycwdjb599-hub) 的 [Anime Character Studio](https://github.com/ycwdjb599-hub/anime-character-studio)。Strata 团队独立整理风格指南并实现 Blender 流程。[查看风格来源与署名范围](src/strata/styles/gufeng-paper/CREDITS.md)。

## 许可证

Strata 采用 [MIT 许可证](LICENSE)，版权归 Strata Contributors 所有。

## 交流群

[加入 Strata Telegram 交流群](https://t.me/+Uww7nnNUJ-4yNmNl)，分享你做的工具、工作流和复验结果，也欢迎讨论使用中遇到的问题。
