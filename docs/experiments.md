# 验证一项能力

要决定下次是否继续加载一份工具包，先查已有执行记录。能用本地测试确认的脚本行为，直接用本地测试。需要检验模型会不会使用它、用了以后能否保留原稿优点时，再开两份独立工单。

`./strata experiment` 目前比较两份 Blender 静帧工单的 **v0 初稿**。其中只有 `compare` 会派发模型。常规 `draft` 和 `review` 仍会分别启动制作和审核。所有目录都留在仓外，原始事件、会话、映射和实验报告只供本机核对。

## 先看已有记录

```bash
./strata experiment usage "$RUN" v0
./strata experiment usage "$RUN" v1 --role engineering
./strata experiment observe "$WORK/retrospective" "$OLD" "$NEW"
./strata experiment report "$WORK/retrospective"
```

`usage` 核对一次角色任务的所有尝试，默认看作者，也能按 `visual`、`engineering`、`compare` 查看同一工单中已有的审核。每次尝试都要能复核收据，包括服务故障和重试。`observe` 给两份已派发的初稿建立独立的回顾目录，不给原工单补写记录。报告列出不同的输入、起点和任务。旧工单缺失的原文摘要保持未知。不同目标的作品可以回顾，不能配成盲评。

### 从已有轨迹选择辅助

挑一个影响选稿或工程验收的具体问题，在主持端回查实际输入、作者的 `run.events.jsonl`、[逐步文件历史](workflows.md#layerfs-作者历史)和交付物。若作者自写了工具，查清它测了什么、读数之后改了哪里、复测结果怎样、改动最后保留还是撤回。缺少中间稿时把对应环节记为未知。复盘材料不交给盲审。

例如，作者自写脚本查出眼球局部内凹，改完网格后复测通过。这说明作者在本次任务中能自行发现并修正问题。若多次制作都要花时间重写同一检查，可以验证预置脚本能否节省时间。若作者拿到读数后仍未修正，先查读数能否定位到具体部位。两种情况要验证的问题不同。

精简提示或规则时，可分两轮判断，优先复用已有证据。

1. **找出真正缺少的步骤。** 对照最少辅助与原有完整规则下的过程。即使步骤不同，只要作者自行达到了同一目标，就把对应规则列为删减候选。记下仍未解决的问题和基线已有的优点。
2. **检查收益和损失。** 只针对剩余问题选取[合适的辅助](direction.md#一句提示一份数据还是一个工具)。核对目标是否改善，作者是否省掉了原有的关键检查，其他角度的表现是否退化。另计人工标注、编写工具和返工的时间。若有退化，先考虑调整输入、工具或拆分步骤。多条候选放在同一个包里验证时，只能评价整包。

例如，固定正面七点、参考图、测量脚本、基础需求和交付说明，只在候选侧的标注文件加入绑定原图的侧面下颌线。看侧面转折是否改善，也看正面神态与斜侧轮廓是否保留。一次局部返修的偏好只适用于那次返修。若要判断这条线对从零制作的作用，需按下节另做独立初稿对照。

## 在制作之前锁定对照

以下示例沿用[快速开始](../README.md#快速开始)的 Bash 环境、项目和本机配置。两份新工单使用同一底模和参考图。候选组单独选用内置画纸指南。将 `your-model-id` 换为可用的模型名，按实际安装设置工具路径。示例启用 LayerFS。

```bash
LEFT="$WORK/plain"
RIGHT="$WORK/paper"
PAIR="$WORK/check-paper"
MODEL=your-model-id
LAYERFS=$(command -v layerfs)
COMMON=(--model "$MODEL" --effort high --codex "$CODEX_BIN" --blender "$BLENDER_BIN" --layerfs "$LAYERFS")
./strata prepare "$PROJECT" "$LEFT" "${COMMON[@]}"
./strata prepare "$PROJECT" "$RIGHT" "${COMMON[@]}" --style gufeng-paper
./strata experiment check "$LEFT" "$RIGHT" --variable pack:gufeng-paper
./strata experiment plan "$PAIR" "$LEFT" "$RIGHT" --variable pack:gufeng-paper
./strata draft "$LEFT" --dry-run
./strata draft "$RIGHT" --dry-run
./strata experiment report "$PAIR"
```

`check` 只读。`plan` 再做一次核验，将计划写入新目录，在两份工单中分别登记指针和封签。只给未分配的初稿登记一次。可以跳过单独的 `check`。预览后仍需显式派发。若要换方案，请保留旧工单，另建新单。

| 唯一变量 | 使用场景 | 允许的变化 |
| --- | --- | --- |
| `repeat` | 看相同输入下独立制作的波动 | 两边配置和输入完全相同 |
| `pack:ink` | 评估一个包的整体效果 | 加入或撤去名为 ink 的包，或在相同位置替换它的版本。包名、类型和绑定在版本替换时保持一致 |
| `file:ink/measure.py` | 只测一份脚本或一份标注数据 | 两边选取同名包，只有指定的包内文件可变，其他文件、包用途和入口不变 |

风格指南也按包名选取。验证一句提示可把它放入单独的作者指南，保持需求和交付原文不动。比较整个包时，包内可能同时换了脚本和说明，结论只适用于整包。比较单个文件时也需要人工查看文件差异，确认只改了预定的内容。坐标、标注和造型工具分包存放，避免一起更换。

**两组接手同一份源码时**，用同一目录的源码和交接分别给两单做 `checkpoint save`。在上述 `check` 和 `plan` 两条命令中都加上 `--checkpoints "$STAGE_L" "$STAGE_R"`，并在预览和正式 `draft` 时分别加 `--checkpoint "$STAGE_L"` 或 `--checkpoint "$STAGE_R"`。两份快照各自绑定工单，提供给作者的源码和交接必须逐字节相同。

- 建单后，主持端的 `requirements/` 保存原始需求及可选交付说明。换行或末尾空白的变化也会导致严格核验失败。两者的原件、登记和封签均不挂入作者工作区。
- 预案核对运行基座、Blender、隔离环境内实际使用的 Codex 可执行文件、模型与推理强度、时限、分辨率、LayerFS 配置、底模、参考图、标注包、审核机位、重建容差及任务模板。作者任务摘要只将生成的截止时间替换为占位符。选包引起的入口文案由程序重新计算。
- 初稿预览、首次派发和自动重试都复核登记。冻结输入、计划、原文、指定起点或实际运行构建不符会停止。历史校验依赖原路径，请保留原工单和建单时的代码。计划摘要用于检查文件一致性，不提供第三方签名或远程模型版本证明。
- 同一模型每次也可能有差异。相同参考图、底模或同一份阶段源码意味着共享起点。两份独立续作不能证明从零定形时也会出现同一效果。

## 制作并匿名比较

```bash
./strata draft "$LEFT"
./strata draft "$RIGHT"
./strata experiment compare "$PAIR"
./strata experiment report "$PAIR" --json
```

`compare` 也接受 `observe` 生成的目录。两边都要有完整的初稿快照，公开目标、参考图和顺序、尺寸、审核模板与机位、审核模型、推理强度、CLI 配置和时限必须相符。已核验的附图可以复用。尚未生成的审核视角会按冻结脚本在实验目录中补渲。

审核员只收到相同的公开画面目标、重新编码并随机标记的 A/B 图片、参考图和指定附图。作者的源码、日志、用量、人评和映射不随图发放。报告核验后，主持端将损失项对应回 `baseline` 或 `candidate`。状态 `complete` 表示报告完整，`incomplete` 表示有缺证。报告中的检查名单来自审核员自报，看图事件数不能证明逐张读过。

同一目录再次运行 `compare` 会复验已有结果。一次可识别的暂态故障可在原时限内重试。跨工单比较不写入任一工单的裁决。需要工程验收时，另行执行两边的 `./strata review "$LEFT" v0` 和 `./strata review "$RIGHT" v0`，报告将核对已有的常规裁决及其复渲、重建差异。

**中断后的处理**　先核对[首试收据、会话与时限](sessions.md)。预登记的初稿不能用 `--resume-thread`。确认可以恢复后，原 `draft`、`review` 或 `experiment compare` 命令可加 `--recover-interrupted` 补发到新会话。正式审核、比较和重试都要保持原登记条件。报告复核已派发各角色的基座与已有执行端摘要，旧探针缺失的字段不能补证。

## 多对实验如何连续执行

上面的手动派发和[本机批次](batch.md#核对与放行)二选一。若准备连续运行多对，请在 `experiment plan` 后、第一次 `draft` 实派前转入批次。带阶段快照、事后回顾或已开始的实验继续单独操作。

1. `batch plan` 生成双方预览和计划摘要。检查唯一变量、预算、可用空间和共享 GPU 锁。先用一对估计峰值。
2. 核准后 `batch run` 依次完成每对的两次制作、两次常规审核和一次比较。`--jobs` 管并行对数，`--max-stages` 管本次领取的命令数。一次命令可能包括多次模型调用。
3. 中断或限流后先查 `batch status` 和原工单。按[停发与恢复](batch.md#停发与恢复)核对已领取的命令及在途结果。原摘要可用于继续同一批次，不能让已领取但没有结果的命令自动重发。
4. 每对分别看 `experiment report`、登记取舍并核对复现声明。`done` 只说明收齐了可复核的结果，仍要看裁决、返修要求和盲评中的损失。

## 阅读用量与结果

```bash
./strata experiment report "$PAIR"
./strata experiment report "$PAIR" --json --rates "$INPUT" "$CACHED" "$OUTPUT"
```

`--rates` 使用同一币种的每百万未缓存输入、缓存输入和输出单价，也可用于 `usage` 与 `record`。输入总数已含缓存，输出总数已含推理输出。估算按三项计费，缺价或缺用量显示未知。实际费用以服务商账单为准。

`candidate_minus_baseline` 只计算两位作者的差值。每边的耗时是各次派发耗时之和。独立盲评用量单列。常规审核另用 `usage` 查询。失败尝试没有用量时，受影响的合计也保持未知。命令与工具事件分列，避免将同一动作重复相加。

`command_mentions` 是命令中出现包路径的官方事件行号。`direct_calls` 只列能识别的直接脚本执行及退出码。复制、改写、复合命令和间接导入需要结合源码或 `capability report --study` 的收据核实。发放、提及、成功执行和作品改善是四种不同的证据。

## 留下取舍依据

以下为填写示例，请按实际结果修改。未收到人的选稿意见时省略 `--preference`。

```bash
./strata experiment record "$PAIR" --decision retest \
  --scope '本次模型和画纸风格头稿' \
  --reason '需要再看一次同配置复作的波动' \
  --limitations '目前只有一对初稿，未核验其他角色'
```

`--decision` 可以选 `keep`、`optional`、`retest` 或 `retire`。`--preference` 可填 `baseline`、`candidate`、`tie` 或 `unknown`。每条记录追加到实验目录，绑定计划、当时的作者用量、交付和已有审核。后续可以增加证据。已有依据缺失或变动时，复核会报错。维护者意见不会改变审核结果、自动启用工具或删除旧包。

## 导出与核验复现标记（环境 + 模型 + Harness）

`plan.json` 与 `record-*.json` 包含本机路径，只留在本机核对。要把一次实验结论附在能力包、文档或 PR 中供他人复现，可导出**脱敏复现声明**：

```bash
./strata experiment provenance "$PAIR"
./strata experiment provenance "$PAIR" --json --out "$WORK/provenance.json"
```

声明省略工单目录、线程 ID 和需求原文，记录四类信息与校验指纹。
- **环境**：OS / 架构、Python、GPU 与驱动、Blender 版本及二进制摘要、分辨率与 `max_channel_delta`。
- **模型**：配置的模型 ID / 推理强度，以及事件流实际回报的 `model_evidence`。
- **Harness**：Strata `git commit` 与 `base_sha256`、Codex CLI 版本 / 摘要 / 隔离参数、LayerFS 开关与版本摘要、时限及原文摘要。
- **测试对象与结论**：被测能力包（工具 / 提示词 / Skill）的摘要及变更文件前后哈希、常规审核与重建差、用量差、盲评摘要及最新取舍。

### 复用结论前核对版本

使用当前准备采用的工具、模型、推理强度和能力包核对旧声明。核验只读取本地记录并探测指定的可信程序，不派发模型。上例的内置指南只有源文件，需先在仓外新目录按原名称、用途和文件清单打包。已有完整能力包时直接使用它的目录。

```bash
PACK_DIR="$WORK/verify-paper"
./strata capability pack src/strata/styles/gufeng-paper "$PACK_DIR" \
  --name gufeng-paper --kind guide --purpose '古风动画风格（画纸风格）' --file README.md
./strata experiment verify-provenance "$WORK/provenance.json" \
  --pack "$PACK_DIR" --model "$MODEL" --effort high \
  --codex "$CODEX_BIN" --blender "$BLENDER_BIN" --layerfs "$LAYERFS" --strict
```

若未启用作者历史，把 `--layerfs "$LAYERFS"` 换为 `--no-layerfs`。多个包逐个传入 `--pack`，不含能力包时省略。受控替换核对候选版，撤去某包时核对原基线版。`--json` 可查看两侧的检查结果。命令只核对版本条件，不能代替重新制作、盲审或查账。

| 状态 | 含义与处理 |
| --- | --- |
| `verified` | 所需项目已核对且匹配。可选版本文字或 GPU 信息仍可能未知 |
| `env_changed` | 主机环境变化，例如 Python 或 GPU 不同。单独评估差异对复现的影响 |
| `incomplete` | 旧记录缺少依据、当前工具或包未查全，或用 `--no-host` 跳过主机。查看 `unverified` 补查，无法补回的历史证据保持未知。事后回顾若没有记录执行端摘要，即使提供当前路径也无法补证 |
| `stale` | 基座、模型、推理强度、工具或能力包等关键项已变化。按新条件复验 |

`--strict` 遇到 `incomplete` 或 `stale` 返回失败。若变化和缺证并存，先报告 `stale`，再查缺项。原先只传包、模型和推理强度的脚本需要补上工具和历史选项。

**声明的边界**　包用途和取舍说明可能包含私有路径。新导出保留包摘要、取舍类别、偏好与记录摘要，原文在本机查看。只保留格式可识别的工具版本，无法识别时以未知表示。事件中的工具名按 `view_image` 和其他工具汇总，本机用量记录保留明细。派发时钟未记录会话策略时，新声明保留未知。版本和模型名称、包内相对文件名仍需在分享前人工检查。旧声明可能含取舍原文，不能直接转发。

**同图提示**　`report --json` 的 `identical_views` 列出本轮与对应 B 图尺寸和 RGBA 像素完全相同的 A 图。复现声明仅列出数量。像素相同可以核对图像内容，无法仅凭图像判明来源。按当次私有映射保留版本关系，不把同图偏好当作画面改进证据。

复核时，两张工单的作者、常规审核和跨单比较都要使用独立线程。常规审核在写入裁决前中断时，已有的尝试仍计入核对。迟于比较才执行的常规审核也会在下次核算时检查。

[异机恢复](storage.md)说明私有证据的备份与校验边界。

## 离线复验

```bash
bash tests/run_tests.sh core
bash tests/run_tests.sh pipeline
STRATA_TEST_LAYERFS="$(command -v layerfs)" bash tests/run_tests.sh isolation
```

最后一组需要 Linux 隔离权限和完整的 LayerFS 安装。它以离线 CLI 替身检查两个作者工作区、独立历史、匿名比较和重复核验，不登录模型服务。
