# 版本与适配记录

同一项能力有两个独立的问题。**能否运行**取决于软件环境和接口。**是否值得启用**取决于模型、任务和对照结果。前者可以通过一次工具测试缩小范围，后者需要独立的基线。

## 现有记录

| 组件 | 测试条件 | 已核对 | 尚未核对 |
| --- | --- | --- | --- |
| Blender 4.5.9 LTS | Strata `fc86ab2`，Linux x86_64，`tools --real` | 几何检查、构建、渲染和输出保护通过 | 其他版本、第三方插件和具体作品的重建情况 |
| Codex CLI 0.180.0 | Strata `fc86ab2`，Linux x86_64，`isolation` | 9 项离线隔离测试通过，含匿名盲审挂载与模拟会话留存 | 在线模型派发、实际会话续接、具体模型效果 |
| Codex CLI 0.179.0 | [早期说明](https://github.com/star-dino/strata/blob/f51ff10b99bbd964551bccde65e364f2eb120030/README.md)记录的隔离测试版本 | 历史测试环境 | 未按新会话留存实现重测 |
| Antigravity CLI（AGY） | 计划接入 | 暂无适配结果 | 执行端接口与端到端验证 |

欢迎复验新版本、旧版本和不同安装方式。表中每一行只说明这次检查。没有记录的组合标为未知。即使两个版本都跑通，也不能据此推断中间所有版本都可用。

## 怎样换版本

**作者历史**　新工单默认启用 LayerFS。请按[作者历史说明](workflows.md#layerfs-作者历史)安装，或在无需逐步历史的工单上显式指定 `--no-layerfs`。比较版本时，两组沿用同一种历史设置。

**一次试用**　按[快速开始](../README.md#快速开始)准备项目。为所选安装指定可执行文件，创建新的工单。若只想换 Blender，保留原来的 Codex CLI、模型、推理强度和其余输入。

```bash
./strata prepare "$PROJECT" "$WORK/run-blender-b" \
  --blender /path/to/another/blender --codex "$CODEX_BIN" --model your-model-id
```

**经常切换**　复制 [machine.example.toml](../configs/machine.example.toml)，为每套安装各保存一份本机配置。工具可写 PATH 中的命令名或可执行文件路径。使用路径时，保留独立的安装目录。示例中的路径请按本机替换。

```toml
[tools]
blender = "/path/to/another/blender"
codex = "codex"
```

```bash
./strata prepare "$PROJECT" "$WORK/run-profile-b" \
  --machine /path/to/alternate.toml --model your-model-id
```

`--machine` 选择整份本机配置。要比较版本，请确保另一份文件保留相同的共享锁和其他设置。命令行会覆盖同名配置。工具路径不能由项目 TOML 指定。

`prepare` 只建单。它会记录 Blender 可执行文件的摘要和 Codex 路径，不能证明这套组合已完成在线任务。保留旧安装和原工单，另记两个程序的版本输出。相同路径下的 Codex 可能已升级。

## 怎样复验和报告

| 要验证什么 | 在仓库根目录运行 | 结果边界 |
| --- | --- | --- |
| 建项 | `bash tests/run_tests.sh core` | 不依赖 Blender 或在线模型 |
| Blender 工具 | `BLENDER_BIN=/path/to/blender bash tests/run_tests.sh tools --real` | 在测试场景中调用该安装，不派发模型 |
| Codex 隔离 | `codex --version` 和 `bash tests/run_tests.sh isolation` | 测试使用 PATH 中的 Codex，不读取工单的 `--machine` 配置 |
| 实际交付 | [制作、审核](../README.md#快速开始)与[独立复现](../README.md#独立复现) | 制作和审核消耗模型额度，独立复现只运行本地工具 |

提交一条适配记录时，可直接使用以下格式。只填与本次验证有关的项，失败结果也有价值。

- Strata 提交、系统与架构、组件名称及准确版本
- 安装方式、复验命令、预期、实际结果与未覆盖范围
- 涉及模型时，注明执行端、模型、推理强度，区分请求值与实际回传值
- 涉及效果时，补充任务、能力版本、唯一变量、对照结果、代价与退化，见[贡献指南](../CONTRIBUTING.md)

例如，验证人工标注时，可以记录「在指定执行端和模型下，仅增加一条手绘侧面轮廓，比较侧脸并复查正面神态」。如果只验证了标注工具能读取文件，就把模型效果留为未知。换执行端或模型后应新增记录。

## 接入其他执行端

执行端（harness）负责启动模型、传递任务、记录事件并管理会话。当前派发代码使用 Codex CLI 的参数、运行时布局、官方事件格式及会话文件。`--codex` 只能选择不同的 Codex 安装。当前没有 `--harness` 参数。

AGY 是下一个计划适配的执行端。接入时应分别核对非交互派发、官方事件留存、独立会话与指定线程续接、结构化审核结果、中断和重试、盲审隔离。某项能力无法验证时，公开标明限制。各执行端使用自己的配置语义，不默认把同名推理档视为同等算力。
