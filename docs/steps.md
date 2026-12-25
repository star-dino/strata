# 离线脚本交接试验

在独立的 Linux 隔离环境中运行 Python 标准库脚本。需要 root、uv 和 LayerFS。执行和检查均关闭网络，不挂载登录、Codex、图像依赖、GPU 或其他工单。使用自己核准的代码与输入。此入口尚未接入模型任务和盲审。

工作目录放在仓外。提供 run.py、check.py 两个脚本。run.py 在工作副本写入声明的输出，check.py 在另一份副本验证输入与输出，以零退出表示通过。检查脚本不向前一步提供。两者均不可修改冻结输入。每次运行使用全新目录。

```bash
key=$(./strata step "$WORK/first" "$WORK/run-a" --layerfs "$LAYERFS" \
    --file data.txt --output result.json)
./strata step "$WORK/second" "$WORK/run-b" --layerfs "$LAYERFS" \
    --from-envelope first "$WORK/run-a" "$key" --output summary.json
```

第二步从 inputs/first/result.json 读取。各输入位置由调用方命名，可以多次传入。试验仅支持显式选择的单层 py、txt、md、json 文件。保留首次发放的摘要作为接续依据。通过后，标准输出给出 envelope.json 的摘要。接续前核对该摘要、产物、冻结输入、事件、日志和 LayerFS 记录。检查失败不发包。已存在的运行目录不会覆盖。

step.events.jsonl 记录本机进程的边界和退出状态，标准输出及错误分别保存。只有脚本开始前和结束后两个 LayerFS 状态，无法复原进程内部每次写入。若只有启动事件，表示该次尝试尚未闭合。运行目录只供本地核对。此原型不负责调度、批准人工变更或恢复被中断的应用。

request.json 同时记录完整运行版本、脚本执行所用文件及二进制摘要。文件列表为本次试验范围，尚未验证跨环境兼容性。用命令 `STRATA_TEST_LAYERFS="$LAYERFS" bash tests/run_tests.sh isolation` 检查实际挂载和交接。
