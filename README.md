# Strata

**简体中文** · [English](README.en.md)

**Strata 是一个本地 AI 工作流基座，用于组织任务执行、独立审核和结果复现。**

你定义目标和交付要求，Strata 通过 Codex CLI 把制作与审核交给不同的会话。每一版都保留输入、交付物和检查记录。返修后，你可以对照前后两版，看到哪些问题解决了、哪些细节值得保留。

**首个可用工作流是 Blender 角色静帧制作。** 你提供参考图和画面需求，可指定底模或从零建模，交付物包括一张静帧、可编辑的 Blender 场景和重建脚本。每个工单支持一版初稿和最多两轮返修。仓库不附带角色素材。

当前版本处于实验阶段。命令行提示和审核报告使用中文。

[静帧工作流](#静帧工作流) · [快速开始](#快速开始) · [查看结果](#查看结果) · [作品资料库](#作品资料库) · [配置](#配置) · [扩展方向](#扩展方向) · [仓库结构](#仓库结构) · [常见问题](#常见问题) · [开发与测试](#开发与测试) · [MIT 许可](LICENSE)

## 静帧工作流

| 阶段 | Strata 做什么 | 你可以检查什么 |
| --- | --- | --- |
| 准备 | 复制需求、底模与参考图，记录尺寸、模型、工具路径和文件校验值 | 本次运行使用的输入和设置 |
| 制作 | 作者会话在独立工作目录中编写 Blender 脚本并渲染 | 成图 `render.png`、场景 `scene.blend` 和构建入口 `src/build.py` |
| 视觉盲审 | 审核员只根据画面需求、匿名成图和参考图判断，不接触源码与制作日志 | 构图、造型、遮挡等问题和值得保留的细节 |
| 工程审核 | 检查几何，将原场景复渲，再用底模和源码从零重建、渲染 | 两次渲染相对交付图的像素差异，以及场景是否可编辑、可重建 |
| 返修 | 新会话根据反馈修改场景。除视觉和工程审核外，Strata 还会将相邻两版随机标为 A、B，交给独立会话比较 | 哪些细节改善了，哪些细节在修改中丢失了 |

例如，调整刘海可能让眼睛更清晰，也可能削弱发丝的层次。返修后的对比报告会记录两个方向的得失。审核完成后，Strata 才把 A、B 标签对应回实际版本。

## 快速开始

### 1. 检查环境

克隆仓库或解压源码后，在仓库根目录打开 Bash。直接使用 `./strata`，无需全局安装。只想先了解命令和建项流程，可以先安装 [uv](https://docs.astral.sh/uv/) 并运行以下两条命令。

```bash
./strata --help
bash tests/run_tests.sh core
```

如果已将 `strata` 链接到 PATH，可在任意目录运行 `strata root`。它会解析软链接，输出实际使用的源码根目录。与仓库中的 `./strata root` 对照，即可确认两种入口是否使用同一份代码。

完整制作流程还需要以下环境。

| 依赖 | 要求 |
| --- | --- |
| 操作系统 | Linux x86_64，具备 root 权限，可创建私有挂载、PID 和网络命名空间。需要 Bash 以及 `unshare`、`setpriv`、`flock` 等工具 |
| Python | 3.11 或更高版本。uv 按脚本声明准备 Python、Pillow 和 NumPy，首次运行可能需要联网 |
| [Blender](https://download.blender.org/release/Blender4.5/) | Linux 原生解压版，保留完整安装目录。工具测试使用 4.5.9 |
| [Codex CLI](https://github.com/openai/codex) | 已登录的账号和可用的模型标识。隔离测试使用 0.179.0，需兼容的 Linux x64 运行时布局 |

> [!WARNING]
> 请在可信的专用环境中运行。Strata 用私有挂载控制各角色能看到的文件。在线 Codex 会话以 `danger-full-access` 运行，可以联网，也可以读取只读挂载的 `auth.json`。请只使用可信的代码、底模和获准提供给模型服务的素材。

Blender 及其转发器、Codex 和 Python 都要使用独立、可信的安装目录。相应角色会看到整个挂载目录。请勿在其中存放项目、工单、参考图或其他私有文件。建单时检查 Blender 所在目录与项目输入的关系，实派前还会核对工作副本和登录文件与挂载目录是否重叠。检查无法识别工具目录中另存的资料。

将下面的 Blender 路径改为本机的可执行文件路径。设备检查会列出 Cycles 可用设备。当前 GPU 挂载针对 WSL，使用 CUDA 前请先确认设备可见。

```bash
export BLENDER_BIN=/opt/blender/blender
bash src/strata/tools/blender.sh doctor
codex --version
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
./strata prepare "$PROJECT" "$RUN" --blender "$BLENDER_BIN" --model your-model-id
./strata status "$RUN"
```

`prepare` 会保存本次输入和有效配置。从零建模时，移除项目配置中的 base 项，在 prepare 命令追加 --from-scratch。制作和工程重建都不会收到底模。可用 --delivery 文件路径 冻结仅给作者的附加交付说明。附图由项目方另存、另审，不属于单图快照。修改项目设置后，使用新的工单目录（如 `$WORK/run-002`）再次运行 `prepare`。已有工单继续使用准备时的设置。

若工程审需要核对指定画面，可在 `prepare` 时追加一次 `--engineering-ref 9`。数字是按路径排序并跳过隐藏项后从 1 开始的参考图编号。请在派发前核对 `case.json` 中对应的来源和授权。仅在重建和测差完成后把这一张图的匿名 PNG 副本加入工程审核包。重编码去掉元数据，画面中可见的文字仍会保留。报告标记证据充分时需列出该图，问题应指向受影响的交付文件。默认不附图，独立复现也不附图。

### 4. 制作并审核初稿

**从这里开始会消耗模型额度。** `draft` 启动作者会话，`review` 为初稿分别启动视觉和工程审核。等待每条命令成功完成后再执行下一条。

```bash
./strata draft "$RUN"
./strata review "$RUN" v0
./strata status "$RUN"
cat "$RUN/v0/result.md"
```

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
    ├── author/                 # 制作记录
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

如果初稿的结论是 `revise`，运行以下命令。第二轮返修将 `--from v0` 改为 `--from v1`，审核目标改为 `v2`。

```bash
./strata repair "$RUN" --from v0
./strata review "$RUN" v1
cat "$RUN/v1/result.md"
```

返修版额外生成 `compare/`。可在 `decision.json` 的 `losses` 中查看两版各自损失的细节。已通过的版本若要继续修改，需在 `repair` 命令后追加 `--change "$WORK/change.md"`，文件中只写新的画面要求。

### 独立复现

要验证某一版能否从源码重建，可指定一个位于仓库和工单之外的新目录。此操作会运行 Blender，不调用在线模型。

```bash
./strata reproduce "$RUN" v0 "$WORK/reproduction-v0"
cat "$WORK/reproduction-v0/package/comparison.json"
```

在 `package/` 中，`proof.png` 来自原场景复渲，`rebuilt.png` 来自源码重建。两者都与交付图比较。请结合图像判断像素差异是否影响作品。

### 阶段快照

已用 `--pinned-base` 建单时，试渲沿用工单里的底模副本。恢复目录含原始参考和工具，只供本地制作。工程审专用图、副本外的资料库和人评不会随阶段导出。继续同一工单时保留原工单目录，`--parent` 记录来源，不替你恢复源码。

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

### 按名接续指定底模

没有标准裁决的历史场景也可单独登记起点。名称应包含版本。先从已核准的选择记录取出 SHA-256，并将其赋给 EXPECTED。不要用待验文件自己算出的值代替选择记录。

```bash
./strata library pin "$LIB" "晨光初稿" "$PROJECT/assets/base.glb" --sha256 "$EXPECTED"
./strata library locate "$LIB" "晨光初稿"
./strata prepare "$PROJECT" "$WORK/run-002" --model your-model-id --pinned-base "$LIB" "晨光初稿"
```

登记只存路径和摘要，不复制资产，不参与审核、人评或 find。取回需要原件仍可访问。prepare 会核对原件和冻结后的副本。如果命令行或项目已有底模，生效的底模也必须和登记版逐字节一致。名称、登记路径和选择记录只供调度端查看。该功能依赖可信本地索引，无法防止有人同时改动索引和原件。已有工单复核仍使用自己的冻结副本。

## 配置

同一设置按 **命令行参数 → 项目配置 → 本机配置 → 程序默认值** 的顺序取值。两份 TOML 均可省略。TOML 相对路径从配置文件所在目录解析，命令行相对路径从当前工作目录解析。

| 范围 | 文件或入口 | 可配置内容 |
| --- | --- | --- |
| 本机 | [machine.example.toml](configs/machine.example.toml) | Blender、Codex 路径，GPU 共享锁，默认模型与推理强度 |
| 项目 | [project.example.toml](configs/project.example.toml) | 需求、底模、参考目录、尺寸、时间预算、模型与推理强度 |
| 本次运行 | `./strata prepare --help` | 覆盖上述选项，或通过 `--machine` 指定另一份本机配置 |

本机配置默认位于 `${XDG_CONFIG_HOME:-$HOME/.config}/strata/machine.toml`，项目配置位于 `$PROJECT/project.toml`。模型标识需要显式设置。推理强度默认为 `high`，作者每轮限时 1–60 分钟，每个审核角色限时 1–20 分钟，默认取上限。

宿主可执行文件和共享锁只能通过本机配置或命令行指定。手动运行 [Blender 工具](src/strata/tools/README.md) 时，若修改过共享锁，请将环境变量 `STRATA_GPU_LOCK` 设为同一路径。

## 扩展方向

`./strata init` 只创建通用的项目模板。后续命令目前按 Blender 静帧设计，要求提供参考图并明确是否使用底模，并检查 `scene.blend`、`render.png` 和 `src/build.py`。下面列出的是可以探索的方向，切换任务类型还需要修改代码。

不同领域都可以把执行与审核分开，保存每版证据，并在独立环境中复现结果。接入新任务时，首先要明确交付物和验证方法。

| 方向 | 可能的交付物 | 独立验证示例 |
| --- | --- | --- |
| 3D 建模 | 可编辑模型、材质和导出文件 | 将导出文件重新导入空场景，核对比例、法线和材质引用 |
| 动画与视频 | 动画场景或剪辑工程、成片 | 检查帧率、时长和动作连续性，重新渲染指定片段 |
| 游戏 | 项目源码、可运行版本和输入回放 | 从源码构建，回放同一组操作，核对关键状态与胜负条件 |
| 后端服务 | 服务源码、接口约定和数据库迁移脚本 | 在临时数据库上执行迁移，调用 API，核对响应和写入结果 |

## 仓库结构

```text
strata/
├── strata                       # 命令行入口
├── configs/                     # 本机和项目的 TOML 示例
├── src/
│   ├── cli.py                   # 建项与命令分发
│   ├── run.py                   # 加载工作流依赖并启动调度
│   └── strata/
│       ├── core/                # init 写入项目的通用模板
│       ├── dispatch/            # CLI 进程、事件记录和盲审材料打包
│       ├── tools/               # Blender、几何检测和图像比较工具
│       ├── settings.py          # 配置解析与参数校验
│       ├── casefiles.py         # 工单输入和交付快照
│       ├── checkpoint.py        # 试渲、阶段快照与恢复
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

先运行 `./strata status "$RUN"`。如果调度器仍持锁或进程还活着，请等待。仅当确认外部故障终止了首次审核、相关进程已退出且仍在原时限内，才使用 `./strata review "$RUN" v0 --recover-interrupted` 尝试补审一次。请按实际版本替换 `v0`。

**哪些文件适合分享？**

请从 `snapshot/` 选择交付物，先检查素材许可、嵌入资源和文件元数据。凭据交给 Codex CLI 管理，切勿写入 TOML。工单包含本机路径、输入素材、提示词和原始 `*.events.jsonl`，请保留在本地。若模型没有回传标识，记录只能确认请求参数。为了复核历史记录，请保留原程序版本和运行路径。

## 开发与测试

本地研发笔记可放在仓库根目录的 `private/`，由 Git 忽略，需单独备份。项目、素材和工单仍放在仓库外。发布源码时先核对 `git ls-tree -r --name-only HEAD` 的文件清单，再用 `git archive --format=zip --prefix=strata/ -o ../strata.zip HEAD` 导出已检查的提交。忽略规则对已跟踪的文件无效。

下列测试均不调用在线模型。`all` 包含 Linux 隔离测试，真实 Blender 测试需单独运行。

```bash
bash tests/run_tests.sh core       # 建项与覆盖保护
bash tests/run_tests.sh tools      # 几何和图像工具
bash tests/run_tests.sh dispatch   # 模拟派发、事件校验与盲审打包
bash tests/run_tests.sh pipeline   # 配置、模拟制作、审核、返修和作品资料库
bash tests/run_tests.sh all        # 以上测试和真实隔离测试
BLENDER_BIN=/opt/blender/blender bash tests/run_tests.sh tools --real
```

提交改动前请运行相关测试。报告问题时，请提供复现步骤、依赖版本和脱敏后的错误信息。

## 许可证

Strata 采用 [MIT 许可证](LICENSE)，版权归 Strata Contributors 所有。
