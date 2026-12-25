# 静帧进阶操作

这些示例沿用[快速开始](../README.md#快速开始)里的 `$PROJECT`、`$RUN`、`$WORK`、`$BLENDER_BIN` 和 `$CODEX_BIN`。按需选择一节，使用新的目标目录。预览不会调用模型。正式派发和审核会使用模型额度。

[流程账本](workflow-ledger.md) · [离线脚本](steps.md) · [阶段快照](#阶段快照) · [作品资料库](#作品资料库) · [画纸风格](#选择画纸风格) · [作者材料](#按需给作者增加材料) · [审核角度](#让视觉审核看到其他角度) · [作者历史](#layerfs-作者历史) · [研发主控](#持久研发主控)

## 如何选择恢复方式

| 目的 | 入口 | 会保留什么 |
| --- | --- | --- |
| 在剩余时间内完成中断的尝试 | 先查 `status`，再核对[私有会话与恢复条件](sessions.md) | 原工单和截止时间。只有符合条件的作者可指定原线程，审核使用新会话 |
| 换一个思路继续编辑 | [阶段快照](#阶段快照)和 `draft --checkpoint` | 核准的源码及可选交接，另起作者会话 |
| 找回某一步，尝试另一条分支 | [LayerFS 作者历史](#layerfs-作者历史) | 已记录的工作文件。派生分支与正式交付、审核记录分开 |
| 验证已交付的版本 | [独立复现](../README.md#独立复现)或[异机恢复](storage.md#如何验收) | 在新目录检查归档、取回的内容或重建结果 |

若工单已经登记进[流程账本](workflow-ledger.md)，恢复后先核对原步骤的入账情况。多对预登记的实验用[批次状态](batch.md#停发与恢复)核查领取情况，避免重复派发。

## 接手制作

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

每轮 A、B 随机分配。匿名原图可以改名，截图或重新压缩的文件无法通过核对。若所记版本不符或两张主图无法区分，命令会停止写入。详见[匿名图如何对回版本](creative-review.md#匿名图如何对回版本)。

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

风格参考来自 [Anime Character Studio](https://github.com/ycwdjb599-hub/anime-character-studio) 的 [@dycwjb5992363](https://x.com/dycwjb5992363) · [@ycwdjb599-hub](https://github.com/ycwdjb599-hub)。[署名范围](../src/strata/styles/gufeng-paper/CREDITS.md)

**古风动画风格（画纸风格）**适合以线条和淡彩表现人物的委托。古装题材本身不会触发它。画纸感来自衣褶的明暗分组、发丝的用线、皮肤上薄而透的色层，换成素色背景也应看得出来。

在 `prepare` 时加 `--style gufeng-paper`。以下示例沿用快速开始的变量，从参考图起稿，请先移除项目配置中的 `base`。要沿用底模，保留配置并去掉 `--from-scratch`。

```bash
PAPER="$WORK/run-paper"
./strata prepare "$PROJECT" "$PAPER" --blender "$BLENDER_BIN" --codex "$CODEX_BIN" --model your-model-id \
  --from-scratch --style gufeng-paper
./strata draft "$PAPER" --dry-run
```

在 `author_files` 中核对 `tools/capabilities/gufeng-paper/README.md`。初稿和返修作者都收到建单时冻结的[同一份指南](../src/strata/styles/gufeng-paper/README.md)。它独立于完整的 `anime-character-studio` 技能，不需要旧工程。可同时选择其他名称的 `--capability`。省略 `--style` 时不发放风格指南。

指南只给作者。若风格也要纳入盲审，请在画面需求中写明能看见的效果，例如「古风动画风格（画纸风格），脸上是轻薄的暖色，眼睑和发束的线条有轻重，转到斜侧面仍能读清眉眼和脸缘」。审核员只看到公开目标和获准的画面材料。指南与作者记录都不进入工程重建。

**看稿时**，如果脸像上釉的陶瓷，可以用同机位检查额鼻连续亮带、眼窝灰影和腮红边界。再看斜侧面，确认减弱明暗后鼻尖、脸颊和下颌还有体积。用旧源码重建能核对工程，检验风格能否从零重现要另开无底模、无旧源码的工单看成图。

### 按需给作者增加材料

可以用 `--capability` 给作者添加能力包。按入口文件和用途选择工具（`tool`）、指南（`guide`）或 Skill（`skill`）。三种包都按需加载。内置的古风画纸通过 `--style gufeng-paper` 选择，按指南发放。先在仓库、项目参考目录和工单外准备一个可信来源，逐项核准文件内容、用途及发放权。下面的例子给下一份工单加一张用光提示卡。

```bash
mkdir -p "$WORK/lighting"
printf '%s\n' 'Check the cheek highlight against the background.' > "$WORK/lighting/README.md"
PACK="$WORK/catalog/lighting"
DIGEST="$(./strata capability pack "$WORK/lighting" "$PACK" \
  --name lighting --kind guide --purpose '棚拍人像的高光检查' --file README.md)"
./strata capability list "$WORK/catalog"
NEXT="$WORK/run-light"
./strata prepare "$PROJECT" "$NEXT" --blender "$BLENDER_BIN" --codex "$CODEX_BIN" --model your-model-id \
  --capability "$PACK" "$DIGEST"
./strata capability list "$WORK/catalog" --for-run "$NEXT"
```

- `tool` 和 `guide` 以 `README.md` 为入口，放入作者的 `tools/capabilities/名称/`。说明包只收 Markdown 和 PNG、JPEG。工具和 `skill` 可另含 Python、JSON、YAML。Skill 包用 `SKILL.md`，放入 `.agents/skills/名称/`。逐个重复 `--file` 列出依赖，不递归带入旁支文件。打包程序不执行这些代码。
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

### LayerFS 作者历史

`prepare` 默认查找 PATH 中的 `layerfs`。本机配置 `[tools].layerfs` 可指定安装路径，命令行 `--layerfs /绝对路径/bin/layerfs` 优先。找不到程序时建单会报错，显式传入 `--no-layerfs` 可关闭本工单的历史记录。旧工单沿用原配置。直接调用其他脚本派发作者时，需单独接入记录和挂载流程。

早期测试使用 Linux x86_64、LayerFS 2.0.0 和 Codex CLI 0.179.0。新批次与隔离检查的[实测构建和范围](compatibility.md#现有记录)单独记录。需要完整发行目录（含 `bundle/linux-x86_64/layerfs-daemon`）、可用的 FUSE 3、`ip` 和原有隔离权限。Strata 记录两个二进制的摘要。请保留对应版本供恢复使用。

每次作者派发有独立的仓外目录和常驻挂载。作者在原生工作区创作，提示词不变。基座用前置钩子串行安排命令和补丁，收到官方完成事件后核对内容，向挂载传输有变化的文件。异步命令等实际完成才记账。命令失败留下的改动也记录。起点始终由后端确认。之后即使文件时间相同也会核对完整内容摘要，内容未变时复用上一步的提交号，保留事件和步骤，不重复请求提交。列表的统计写到标准错误，工具总数还包括不触发快照的工具。其余工具在索引中关联最近完成的版本。它不记录同一命令内部的每次写入。请避免让脱离命令的后台任务继续写文件。

历史包括工作区中的 Python、JSON、Markdown、TXT、Blend、PNG、JPG、JPEG 和 EXR 文件，跳过隐藏文件、缓存及顶层 `tools/`、`ref/`、`assets/`。冻结输入仍在 `$RUN/input`。每次派发的 `prompt.txt`、`request.json`、`run.events.jsonl` 和收据由 Strata 独立保留。历史索引把工具、事件行、版本与这些证据关联。

新派发的 `process.json` 另存 `stdout_arrivals`。每次读取标准输出记录累计字节数 `end_byte` 和派发起的单调时钟纳秒数 `elapsed_ns`。按原始字节逐行累计长度，取首个覆盖该行末尾的块。同一块内多行可以同刻收到。宿主接收时间无法推断模型内部的分段计算耗时。缺少记录的旧派发和未封口的中断保留未知。

原生交付、交接和盲审包沿用原清单。独立备份仍需保留。

```bash
RUN_HISTORY="$WORK/run-history"
./strata prepare "$PROJECT" "$RUN_HISTORY" --blender "$BLENDER_BIN" --codex "$CODEX_BIN" --model your-model-id
./strata draft "$RUN_HISTORY"
H="$RUN_HISTORY/v0/author/history-1"
./strata history list "$H"
./strata history list "$H" --changes-only   # 跳过起点及未变步骤，保留原步骤号
# 核查归档时在独立副本上操作，保留所有者和权限。这里选第一次作者尝试
COPY=$(mktemp -d "$WORK/check.XXXXXXXX")
cp -a "$H" "$COPY/history"
./strata history verify "$COPY/history" --attempt "$RUN_HISTORY/v0/author/1"
# 第 0 步是起点。按列表选择含目标文件的步骤，恢复到全新目录
./strata history restore "$COPY/history" "$WORK/part" --step 5 --path src/build.py
./strata history fork "$H" 5 profile
./strata history restore "$H" "$WORK/profile" --branch profile
# 修改完整副本后，使用上条命令返回的完整 commit 值
./strata history save "$H" profile "$WORK/profile" --expected "$COMMIT"
# 同样创建并修改另一个分支 cheeks 后，合并到新分支
./strata history merge "$H" profile cheeks combined
./strata history restore "$H" "$WORK/combined" --branch combined
```

用 `status` 查看记录数和封存状态。派发期间独占历史，结束后再操作。分支命令仅供宿主使用，不会自动改变正式版。工作副本缺少旧文件时，`save` 默认停止，仅在明确要删除时加 `--allow-delete`。分支已前移时请重新恢复。遇到合并冲突，保留两份输入单独处理。

每次写入用 LayerFS 的 `workspace commit --expected` 核实分支头，避免并发修改被自动合入。提交失败、缺少完成事件或发现并发写入时停止放行，保留原生工作区和已取得的证据。未封存历史仅供列出和恢复已写入的步骤。已封存交付的复渲和盲审只核对 Strata 的索引与步骤摘要，无需挂载 LayerFS 存储。

**验证存储能否恢复。** `history verify` 先核对作者封存索引，再按不同提交逐版导出并核验全部文件摘要。共享提交的步骤必须有相同清单，末次提交须与作者分支头一致。`files` 按提交累计文件数，`index_sha256` 可与原交付收据比对。增加 `--attempt` 会复算指定尝试的收据并核对官方事件与步骤的对应关系。省略时 `attempt_verified` 为假。旧收据如与现行执行端不兼容，用当时的冻结入口复核。此检查不验证后建分支、完整会话、素材依赖或独立重建。

打开存储可能改写日志和临时状态。仅使用可信的历史与安装，归档检查在静止副本上进行，另为最大单版解包预留空间。跨机恢复时可给 `verify` 和 `restore` 传 `--layerfs /绝对路径/bin/layerfs`，仅替换路径，仍需匹配原 CLI 和 daemon 摘要。隔离进程以 UID 65534 运行，需要在挂载内能遍历 `bundle/` 并执行两个二进制。已封存历史按步骤恢复单个 `--path` 时，直接请 LayerFS 导出该文件，只核对该路径的内容。整版核对使用 `verify`。恢复结果须写到全新目录。

## 持久研发主控

用 `./strata controller` 启动独立研发会话。主控默认不挂载 Blender、图像依赖或 GPU 锁。需要这些资源时显式传入 `--blender "$BLENDER_BIN"`。主控可把可并行的任务分给子代理，自行核对结果，紧密相关的工作仍由主控处理。子代理共享研究上下文，其意见不能充当正式盲审。静帧作者、视觉盲审、版本比较和工程审核继续使用禁止分派的隔离会话。

在满足[运行条件](../README.md#版本与适配)后，指定仓外专用目录、任务文件和模型。示例中的 `$LAB` 为该目录，`$MODEL` 为已登录账号可用的模型名。

```bash
./strata controller "$LAB" --task plan.md --model "$MODEL" --dry-run
./strata controller "$LAB" --task plan.md --model "$MODEL"
./strata controller "$LAB" --task next.md --model "$MODEL" --resume-thread "$THREAD"
```

第三条命令中的 `THREAD` 取自该主控首轮私有收据的 `thread_id`。先核对历轮记录和会话。`--resume` 仍可用于只续接该目录已核验的主线程，两种选项互斥。独立作者和盲审遵循各自的[恢复条件](sessions.md)。

预览只打印命令和提示。实际调用每次执行一轮，默认时限为 20 分钟，可用 `--minutes` 调整。主控能读取 `$LAB/work/` 中的材料，可在该目录留下交接。只放获准共享的材料。各轮指令、原始 `run.events.jsonl` 和用量保存在 `$LAB/turns/`。专属会话保存在 `$LAB/session/`，续接前核对主线程及历轮证据。请保留原目录，勿将会话目录或原始日志放入盲审包。
