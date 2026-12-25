# 保存和复核一套流程

`./strata workflow` 管理本地方案和执行记录。一个人可以先在单次制作里尝试新做法。需要换作者、人工选稿或独立检查时，再显式划出阶段。每次只启动点名的阶段。普通单张静帧和独立脚本可继续直接用 `draft` 和 [`step`](steps.md)。

| 要做的事 | 操作 |
| --- | --- |
| 保存一次成功组合供下次选用 | 从已核对的静帧流程执行 `workflow save` |
| 比较多阶段与单阶段的交接和成本 | `workflow compare` 并列两份本机账本，保留混杂与未知项 |
| 判断某个包的独立贡献 | 使用[单变量实验](experiments.md)和盲审 |
| 判断作品是否采纳 | 单独保留[看稿和采纳记录](creative-review.md) |

## 分两次制作

使用[白模交接方案](../workflows/clay-handoff.toml)。先按[快速开始](../README.md#快速开始)在仓外分别准备两张新工单。白模工单的需求应说清造型和交付目标，设色工单可在 `prepare` 时选 `--style gufeng-paper` 与适合的工具包。每张工单都有自己的参考、任务、时限和能力清单。方案的用途说明留在宿主，不会替用户编写需求。

以下示例中，`$WORK` 是仓外工作目录，`$SHAPE` 和 `$FINISH` 是已准备的独立工单目录。只有去掉 `--dry-run` 的 `workflow draft` 会调用模型。

```bash
BOOK="$WORK/books/first"
./strata workflow start "$BOOK" workflows/clay-handoff.toml
./strata workflow draft "$BOOK" shape "$SHAPE" --dry-run
./strata workflow draft "$BOOK" shape "$SHAPE"
./strata workflow report "$BOOK"
```

先核对预览中的审核目标、作者文件、模型与基座。交付后打开 `$SHAPE/v0/snapshot/render.png`，按任务需要运行 `./strata review "$SHAPE" v0`。看稿人确认后，把报告中该阶段的 `artifact` 放入 `$ARTIFACT`，把真实选稿理由放入 `$REASON`。可用 `--seconds` 记录实际人工耗时，未测量时省略。决定仅作用于选中的交付，不写入作者提示、盲审或正式裁决。

```bash
./strata workflow decide "$BOOK" shape "$ARTIFACT" --choice use --reason "$REASON"
./strata workflow draft "$BOOK" finish "$FINISH" --dry-run
./strata workflow draft "$BOOK" finish "$FINISH"
./strata workflow report "$BOOK" --codex "$CODEX_BIN"
./strata workflow save "$BOOK" > "$WORK/selected.toml"
```

- 未决定、选了 `stop`、摘要不一致或来源变化时，后继阶段不能使用该交付。决定只写一次。需要另选稿件时建立新账本。
- 只从已核验的快照复制 `src/` 与单独封存的 `HANDOFF.md`。通过接收方工单创建源码检查点，核对实际发放的文件。预览和实发的检查点创建时间不同，应比较 `author_files` 和 `author_marker`。随手改动的工作副本不会传下去。
- 目前静帧阶段对应一张新工单的初稿。返修、正式审核和重建沿用原命令，费用单独核算。对照试验仍遵守原来的锁定与放行条件。

## 在单次制作中尝试同样的顺序

[单阶段方案](../workflows/clay-first.toml)绑定一份[英文指南](../workflows/clay-first/README.md)。先阅读指南，再打包。保持示例中的名称、用途和文件内容，三者均参与摘要计算。

```bash
PACK="$WORK/packs/mandatory-clay-first"
KEY=$(./strata capability pack workflows/clay-first "$PACK" \
  --kind guide --name mandatory-clay-first --file README.md \
  --purpose '同一会话先完成并检查白模，再对同一模型设色')
```

创建新工单时附加 `--capability "$PACK" "$KEY"`，其余画纸风格和任务材料另选。将准备好的目录记为 `$ONE`。

```bash
SINGLE="$WORK/books/second"
./strata workflow start "$SINGLE" workflows/clay-first.toml
./strata workflow draft "$SINGLE" create "$ONE" --dry-run
./strata workflow draft "$SINGLE" create "$ONE"
./strata workflow compare "$BOOK" "$SINGLE" --codex "$CODEX_BIN"
./strata workflow list "$WORK/books" --model "$MODEL" --pack gufeng-paper
```

发放过指南只能证明作者收到材料。是否按顺序制作、哪些修正留到终稿，仍需核对原始事件、源码、阶段产物和最终交付。单个高质量样本可以保存，是否推荐或设为默认需要另有证据。

## 复用方案与回查旧工单

`[[stage]]` 声明阶段名称、类型、上游依赖和人工选择点。`[[binding]]` 仅按阶段绑定包名和摘要。只能引用前面声明的同类阶段，每个静帧阶段至多接收一份上游。混合类型的自动转换尚未实现。

`save` 输出可供下次 `start` 使用的 TOML。它按实际发放的所有能力包设置 `exact_packs = true`，再次使用时多包、少包、改版都会拒绝。手写方案默认只核对列出的必选包。TOML 不含运行目录、线程、选稿理由或作品，也不替代原始账本。模型、预算和输入仍在工单里核对。

历史导入需要明确指定 `--retrospective`。这类账本不能派发或事后补人工批准。只能收录同一执行目录一次。若旧派发来自不同路径的冻结版，在 `add` 时传入 `--archive 原冻结副本目录`。核对支持的完整运行清单及当时派发路径，不执行副本代码。已用 `9bcfd12` 的冻结入口和模拟作者工单验证早期静帧清单。若文件缺失、摘要或派发路径不符，保留原件并回到对应版本核查，不要补入新版模块。

```bash
OLD="$WORK/books/previous"
./strata workflow start "$OLD" workflows/clay-handoff.toml --retrospective
./strata workflow add "$OLD" shape "$OLD_SHAPE"
./strata workflow add "$OLD" finish "$OLD_FINISH"
./strata workflow report "$OLD"
```

旧工单的来源按实收内容重建，报告标为 `reconstructed_by_content_hash`。这不能证明当时发生过人工批准。缺失的耗时和用量保留 `null`、已知小计和未知数量。两次制作的间隔可能包含等待、看稿和交接，不能全算作人工。账本的 `delivered` 表示声明的交付都已核对，质量、偏好、因果和迁移性需单独验证。

## 多个脚本工作包

[集成方案](../workflows/integration.toml)将两份报告分别交给下游。准备三个符合[独立脚本约定](steps.md)的目录。下游只读 `inputs/cost/cost.json` 和 `inputs/trace/trace.json`。例如，独立的 `check.py` 可以要求两表的工单集合与版本逐项相同，防止生成报告时取交集漏行。

```bash
L="$WORK/books/report"
./strata workflow start "$L" workflows/integration.toml
./strata workflow step "$L" cost "$WORK/cost" "$WORK/job-a" --layerfs "$LAYERFS" --file data.json --output cost.json
./strata workflow step "$L" trace "$WORK/trace" "$WORK/job-b" --layerfs "$LAYERFS" --file data.json --output trace.json
./strata workflow step "$L" report "$WORK/report" "$WORK/job-c" --layerfs "$LAYERFS" --output report.md
./strata workflow report "$L"
```

账本提供上游位置和摘要，不能另传 `--from-envelope`。脚本执行失败或独立检查失败都没有可用交付。修正后为失败阶段指定全新运行目录，旧尝试保留。要更换已经交付的上游，另开账本。跨里程碑的依赖更新和归档策略仍由项目方决定。

## 作者中断后怎样继续

将 `L` 设为原静帧账本目录，`RUN` 设为待收录阶段的工单。先用 `./strata workflow report "$L"` 查看阶段，再用 `./strata status "$RUN"` 核对原工单。首次派发留下完整的 `interrupted` 收据时，阶段保持 `pending`。不要重新发起 `workflow draft`。

- 要继续同一工单，按[会话恢复条件](sessions.md)选择 `./strata draft "$RUN" --resume-thread "$THREAD"` 或 `./strata draft "$RUN" --recover-interrupted`。这一步会调用模型。核对结果后用 `./strata workflow collect "$L"` 收录。
- 确定放弃或已过时限时，用 `./strata workflow collect "$L" --close-interrupted` 将已核验的中断记为无交付。保留原件，后续使用新工单。缺少收据时不能用此选项补造证据。

## 复核范围

- 每次修改前复核旧事件链与来源。运行前登记起点，结束后记录收据。中断只有起点时显示 `pending`。若原执行随后已有可核验结果，运行 `workflow collect 账本目录` 收录，命令不会发起重试。缺证的执行保持未闭合。
- `report --head 摘要` 可与另存的最新账本摘要核对。请把摘要另存到可信位置。账本和所有来源都在宿主本地，无法靠本地哈希证明整套记录从未被替换。原始路径、会话和账本禁止进入盲审材料。
- 每步分别比较当前完整基座。脚本还核对当时加载的执行文件。指定可信的本机 `--codex` 时，逐次比较版本和构建摘要，缺项显示 `unknown`。请求模型和执行端报告的模型分开保存。核对匹配的字段不能证明远端模型快照一致。
- `wall_seconds` 覆盖已记账尝试的最早启动到最后结束。`execution_seconds` 累加执行时间。脚本不产生模型用量。人工投入仅统计明确登记的决定，对未记录的工作不做估算。
