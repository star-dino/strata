"""只读取 Codex 官方公开事件中的会话、用量、模型声明和终稿。"""

import argparse
import json
import re
from collections import Counter
from pathlib import Path


def check_request(argv: list[str], model: str, effort: str) -> None:
    """只解析 codex exec 本身，排除 unshare 和挂载脚本的同名参数。"""
    starts = [
        i + 2 for i, arg in enumerate(argv[:-1])
        if Path(arg).name in {"codex", "codex.js"} and argv[i + 1] == "exec"
    ]
    if len(starts) != 1:
        raise ValueError("期望一个 codex exec 命令")
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("-m", "--model", action="append")
    parser.add_argument("-c", "--config", action="append", default=[])
    try:
        opts, _ = parser.parse_known_args(argv[starts[0]:])
    except argparse.ArgumentError as exc:
        raise ValueError(str(exc)) from exc
    overrides = [s.partition("=") for s in opts.config]
    keys = [k.strip().strip("\"'") for k, _, _ in overrides]
    efforts = [v.strip().strip("\"'") for k, _, v in overrides
               if k.strip().strip("\"'") == "model_reasoning_effort"]
    if not opts.json or opts.model != [model] or "model" in keys or efforts != [effort]:
        raise ValueError("需要 --json 且模型与推理强度必须符合本次请求")


def _declarations(event: dict, item: dict):
    # 不在工具参数、命令输出或助手文本中猜测模型。
    records = [event, event.get("thread"), event.get("turn"), event.get("response")]
    if item.get("type") in ("agent_message", "error"):
        records.append(item)
    if event["type"] in ("model.rerouted", "model/rerouted"):
        records.append(event.get("params"))
    for record in records:
        if isinstance(record, dict):
            for key in ("model", "model_slug", "model_name", "effective_model",
                        "actual_model", "to_model", "toModel"):
                value = record.get(key)
                if isinstance(value, str) and value.strip():
                    yield value.strip()
    if item.get("type") == "error":
        # codex-rs 0.179.0 将 ModelRerouted 写成非致命的 error item。
        match = re.match(r"model rerouted:\s*\S+\s*->\s*(\S+)", str(item.get("message", "")))
        if match:
            yield match[1]


def read_events(path: Path, *, model, open_turn=False) -> tuple[dict, str]:
    """逐行复核一次单轮派发。返回公开字段摘要和最后一条非进度消息。"""
    counts = Counter()
    models = set()
    problems = []
    failures = []
    thread_id = ""
    answer = ""
    usage = {}
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            try:
                event = json.loads(line)
                kind = event["type"]
                item = event.get("item", {})
                if not isinstance(kind, str) or not isinstance(item, dict):
                    raise ValueError
            except (ValueError, TypeError, KeyError, RecursionError):
                if len(problems) < 8:
                    problems.append(f"第 {number} 行不是有效的官方事件")
                continue
            counts[kind] += 1
            models.update(_declarations(event, item))
            if open_turn and item.get("type") == "error":
                problems.append("中断前已有错误事件")
            if kind == "thread.started":
                thread_id = event.get("thread_id")
            elif kind == "turn.started":
                if not thread_id:
                    problems.append("缺少先行的 thread.started")
            elif kind == "item.completed" and item.get("type") == "agent_message":
                if item.get("phase") in ("final_answer", None):
                    text = item.get("text")
                    answer = text if isinstance(text, str) else ""
                    if not counts["turn.started"] or counts["turn.completed"]:
                        problems.append("终稿不在本次轮次内")
            elif kind == "turn.completed":
                usage = event.get("usage", {})
                if not isinstance(usage, dict):
                    problems.append("无效的用量记录")
                if not answer.strip():
                    problems.append("结束时缺少终稿")
            elif kind in ("turn.failed", "error"):
                err = event.get("error", event)
                message = err.get("message", kind) if isinstance(err, dict) else str(err)
                failures.append(str(message)[:1000])
    if not isinstance(thread_id, str) or not thread_id.strip():
        problems.append("缺少会话编号")
    expected = ("thread.started", "turn.started") if open_turn else ("thread.started", "turn.started", "turn.completed")
    for kind in expected:
        if counts[kind] != 1:
            problems.append(f"{kind} 次数异常（{counts[kind]}）")
    model_evidence = "声明一致" if models else "仅确认请求参数"
    if models - {model}:
        model_evidence = "声明不符"
        problems.append(f"模型声明与 {model} 不符")
    return {
        "thread_id": thread_id, "usage": usage, "event_counts": dict(counts),
        "models": sorted(models), "model_evidence": model_evidence,
        "errors": problems + failures, "service_errors": failures,
    }, answer
