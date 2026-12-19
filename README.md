# Strata

Strata 是一个实验性的 Blender 角色静帧工作流。给定底模、参考图和画面需求，作者通过 Codex CLI 制作可编辑的 3D 场景。视觉审核员独立看图，工程审核员检查场景、复渲结果和源码重建结果。返修时另开会话，对新旧图做随机 A/B 盲审。

当前范围是单张静帧，支持初稿和最多两轮返修。仓库只提供程序、通用模板、配置示例和测试，素材由使用者提供。

## 运行条件

- 使用 Bash、uv 和 Python 3.11 以上版本。uv 会按脚本声明准备 Pillow 和 NumPy，首次运行可能需要下载依赖。
- 完整派发依赖 Linux x86_64、root 权限、可创建私有挂载和 PID 命名空间的环境，以及 util-linux 的 `unshare`、`setpriv`、`flock` 等工具。普通受限容器可能无法运行。
- 使用 Linux 原生 Blender 解包目录。工具测试使用 Blender 4.5.9。先运行设备检查，再决定是否启用 Cycles CUDA。当前 GPU 设备挂载针对 WSL，其他环境请先验证 CPU 路径。
- 需要兼容的 Codex CLI、已登录的账号和可用的模型标识。隔离脚本按 Linux x64 的 `bin/codex` 和 `codex-path/rg` 布局定位运行时，支持相应的 npm 安装布局。本地隔离测试使用 CLI 0.179.0。

**只在可信的专用环境中运行。** 派发使用私有文件系统视图，CLI 在其中以 `danger-full-access` 运行。在线会话能联网，也能读取只读挂载的 `auth.json`。隔离主要用于控制各角色看到的材料，不能防御恶意脚本或输入。请确认素材可提供给模型服务，再使用会消耗账号额度的 `draft`、`review` 和 `repair`。

## 准备第一张静帧

从仓库根目录执行。项目、工单和复现输出分别使用仓库外的独立目录。

```bash
./strata --help
D="$(mktemp -d)"
echo "$D"
P="$D/project"
R="$D/run"
./strata init "$P"
cp configs/project.example.toml "$P/project.toml"
mkdir "$P/ref" "$P/assets"
```

`init` 创建新目录并写入 `AGENTS.md` 和 `TOOLS.md`。保留这两份模板的原始内容。上例使用临时目录，长期项目请将 `D` 设为自己的持久目录。

1. 在 `$P/brief.md` 写画面目标，避免作者身份、模型名、宿主路径和历史审核意见。
2. 把已转正的静帧参考图放入 `$P/ref/`。支持 JPEG 和不超过 8 位的 PNG。
3. 把独立的 GLB 底模放到 `$P/assets/base.glb`。也可以在项目配置里指定二进制 FBX。
4. 检查项目配置里的输出尺寸。将下面两个示例值换成本机路径和账号可用的模型标识。已在配置文件中指定时可省略对应参数。

```bash
export BLENDER_BIN=/opt/blender/blender
bash src/strata/tools/blender.sh doctor
./strata prepare "$P" "$R" --blender "$BLENDER_BIN" --model your-model-id
./strata status "$R"
```

`prepare` 复制输入，记录路径、校验值、角色模板和有效配置。它不会调用模型。启动新任务时使用新的工单目录。

## 制作与复核

```bash
./strata draft "$R"
./strata review "$R" v0
./strata status "$R"
```

查看 `$R/v0/result.md` 或机器可读的 `decision.json`。当前版本有 P0 或 P1 问题且证据完整时，结论为 `revise`，执行以下两步。下一轮将版本号顺延到 `v1` 和 `v2`。

```bash
./strata repair "$R" --from v0
./strata review "$R" v1
```

`accepted` 表示通过。通过后如有新需求，返修时追加 `--change 需求文件`。`incomplete` 表示证据不足，请先用 `status` 核对记录。只有确认首审调度器因外部故障退出且原时限尚未结束时，才使用 `review "$R" v0 --recover-interrupted` 尝试补审一次。

交付快照位于 `$R/v0/snapshot/`，包含 `render.png`、`scene.blend` 和 `src/` 下的 Python 与 JSON 文件。作者放在 `$R/work/v0/studies/` 的研究脚本仅留在本地。用以下命令独立复渲并从源码重建，无需派发模型。结果在 `$D/reproduction/package/comparison.json`。

```bash
./strata reproduce "$R" v0 "$D/reproduction"
```

## 配置与隐私

优先级从高到低为 `prepare` 命令行参数、项目配置、本机配置、程序默认值。TOML 内的相对路径以该文件所在目录为准。命令行相对路径以当前目录为准。

| 范围 | 位置 | 用途 |
| --- | --- | --- |
| 仓库 | `src/strata/` | 通用角色模板、交付格式、隔离和复核逻辑 |
| 本机 | [machine.example.toml](configs/machine.example.toml) | Blender、Codex、共享锁和默认模型 |
| 项目 | [project.example.toml](configs/project.example.toml) | 素材、尺寸、时间预算、模型和推理强度 |
| 单次工单 | `prepare --help` | 覆盖本次设置，结果写入工单的 `case.json` |

本机配置默认读取 `${XDG_CONFIG_HOME:-$HOME/.config}/strata/machine.toml`，也可指定 `--machine 路径`。项目配置为 `$P/project.toml`。两份配置均可省略。项目无法指定宿主可执行文件和共享锁。模型需显式提供，推理强度默认 `high`。作者每轮限时 1–60 分钟，审核每角色 1–20 分钟，默认取上限。直接调用 Blender 包装脚本时可设置 `STRATA_GPU_LOCK`，与本机配置的锁保持一致。

凭据由 Codex CLI 管理，切勿写入 TOML。调度器默认保存原始 `*.events.jsonl`。工单还含宿主路径、参考图、提示词和工具输出。模型声明缺失时，收据只能确认请求参数，不能证明后端实际使用的模型。请将整个工单留在本地，分享作品前另行检查文件内容与元数据。保留建单时的程序版本和运行路径，避免移动工单后影响收据复核。

## 开发与测试

根目录的 `./strata` 是命令入口，Python 实现在 `src/`。Blender 脚本接口见 [工具说明](src/strata/tools/README.md)。下面的测试均不派发在线模型。

```bash
bash tests/run_tests.sh core          # 建项与覆盖保护
bash tests/run_tests.sh tools         # 几何和图像测试
bash tests/run_tests.sh dispatch      # 模拟事件与审包
bash tests/run_tests.sh pipeline      # 模拟工作流和配置
bash tests/run_tests.sh all           # 以上测试及真实 Linux 隔离测试，需安装 CLI
BLENDER_BIN=/opt/blender/blender bash tests/run_tests.sh tools --real
```

## 许可

[MIT](LICENSE) · Strata Contributors
