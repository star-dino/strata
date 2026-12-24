"""在主持端只读复核各次派发。用量来自官方单轮收据，工具计数来自同次公开完成事件。"""
from collections import Counter
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import shlex

from . import capabilities
from .files import read, require


def validate_rates(rates):
    """每百万 token 的三种单价均由调用者指定，币种相同。"""
    if rates is not None:
        require(isinstance(rates, dict) and set(rates) == {"input", "cached_input", "output"}
                and all(type(v) in (int, float) and 0 <= v < math.inf for v in rates.values()),
                "需要未缓存输入、缓存输入和输出三项非负有限单价")
    return rates


def _tokens(receipt, rates):
    usage = receipt.get("usage")
    if not isinstance(usage, dict) or receipt.get("event_counts", {}).get("turn.completed") != 1:
        usage = {}
    result = {key: usage.get(key) for key in ("input_tokens", "cached_input_tokens", "output_tokens")}
    require(all(v is None or type(v) is int and v >= 0 for v in result.values()), "官方用量字段无效")
    inputs = result["input_tokens"]
    cached = result["cached_input_tokens"]
    outputs = result["output_tokens"]
    if inputs is not None and cached is not None:
        require(cached <= inputs, "缓存输入超过总输入")
    uncached = None if None in (inputs, cached) else inputs - cached
    total = None if None in (inputs, outputs) else inputs + outputs
    cost = None
    if rates is not None and None not in (uncached, outputs):
        # 缓存输入已包含在输入内，推理输出也不重复计价。
        counts = {"input": uncached, "cached_input": cached, "output": outputs}
        cost = float(sum(n * Decimal(str(rates[k])) for k, n in counts.items()) / 1_000_000)
        require(math.isfinite(cost), "估算费用超出可记录范围")
    return dict(result, uncached_input_tokens=uncached, total_tokens=total, estimated_cost=cost)


def _script(command):
    """仅识别单条显式脚本命令。读文件、复合命令、复制后再使用和间接导入均不推断。"""
    try:
        args = shlex.split(command)
        if len(args) == 3 and Path(args[0]).name in ("bash", "sh") and args[1] in ("-c", "-lc"):
            command = args[2]
            args = shlex.split(command)
    except ValueError:
        return None
    if not args or re.search(r"[;&|<>$`\n]", command):
        return None
    if args[:2] == ["uv", "run"]:
        args = args[2:]
        if args[:1] == ["--no-project"]:
            args = args[1:]
    if args and re.fullmatch(r"python(?:3(?:\.\d+)?)?", Path(args[0]).name):
        args = args[1:]
    else:
        if args and Path(args[0]).name == "bash":
            args = args[1:]
        if args[:2] != ["tools/blender.sh", "run"]:
            return None
        args = args[2:]
    if args:
        return args[0].removeprefix("/work/").removeprefix("./")


def _activity(stream, digest, packs):
    rows, scripts = {}, {}
    for pack in packs:
        prefix = capabilities.prefix(pack)
        rows[prefix] = dict(name=pack["name"], kind=pack["kind"], sha256=capabilities._digest(pack),
                            command_mentions=[], direct_calls=[])
        for key in pack["files"]:
            if key.endswith(".py"):
                scripts[prefix + key] = rows[prefix]

    tools = Counter()
    commands = successful = unparsed = 0
    in_turn = False
    check = hashlib.sha256()
    with stream.open("rb") as source:
        for line, raw in enumerate(source, 1):
            check.update(raw)
            try:
                event = json.loads(raw)
                if event["type"] in ("turn.started", "turn.completed", "turn.failed"):
                    in_turn = event["type"] == "turn.started"
                if event["type"] != "item.completed":
                    continue
                if not in_turn:
                    unparsed += 1
                    continue
                item = event["item"]
                kind = item["type"]
            except (ValueError, KeyError, TypeError, RecursionError):
                # 断流的末行可能不完整。保留失败尝试的其余可读事件。
                unparsed += 1
                continue
            if kind in ("tool_call", "mcp_tool_call"):
                name = item.get("tool")
                tools[name if isinstance(name, str) and re.fullmatch(r"[\w.-]{1,80}", name) else "other"] += 1
            elif kind == "command_execution":
                commands += 1
                code = item.get("exit_code")
                code = code if type(code) is int else None
                successful += code == 0
                command = item.get("command")
                if not rows or not isinstance(command, str):
                    continue
                mentioned = [row for prefix, row in rows.items() if prefix in command]
                for row in mentioned:
                    row["command_mentions"].append(line)
                if mentioned and (direct := scripts.get(_script(command))):
                    direct["direct_calls"].append(dict(line=line, exit_code=code))
    require(check.hexdigest() == digest, "统计期间事件流发生变动")
    return dict(tools=dict(tools), commands=commands, successful_commands=successful,
                unparsed_lines=unparsed, capabilities=list(rows.values()))


def _attempt(folder, receipt, packs, rates):
    elapsed = receipt.get("elapsed_seconds")
    require(elapsed is None or type(elapsed) in (int, float) and 0 <= elapsed < math.inf, "派发耗时无效")
    hashes = receipt.get("sha256")
    if hashes is None:  # 主持进程中断的首试，未取得进程终态，不以检查时间代替耗时。
        hashes = read(folder.parent / "interruption.json")["files"]
    digest = hashes["run.events.jsonl"]
    return dict(attempt=folder.name, state=receipt["state"], ok=receipt["ok"],
                model_evidence=receipt.get("model_evidence"), events_sha256=digest, elapsed_seconds=elapsed,
                **_tokens(receipt, rates), **_activity(folder / "run.events.jsonl", digest, packs))


def collect(folder, role, case, rates=None, *, archive=None):
    """检查完整重试链。总耗时为尝试耗时之和，未观测到的用量不按零结算。"""
    from . import jobs, reviews
    validate_rates(rates)
    require(folder.is_dir() and not folder.is_symlink()
            and {p.name for p in folder.iterdir() if p.name.isdigit()} in ({"1"}, {"1", "2"})
            and not (folder / "2").is_symlink()
            and ((folder / "2").is_dir() or not (folder / "probe-2.json").exists()), "派发尝试目录异常")
    receipt, last = jobs.checked_attempts(folder, role, case, archive=archive)
    packs = []
    if role == "author":
        reviews.verify_author_inputs(folder.parent, case, last)
        packs = case.get("capabilities", [])
    attempts = []
    if last.name == "2":
        first = folder / "1"
        attempts.append(_attempt(first, jobs.check_attempt(folder, first, role, case, archive=archive), packs, rates))
    attempts.append(_attempt(last, receipt, packs, rates))
    totals = {}
    for key in ("elapsed_seconds", "input_tokens", "cached_input_tokens", "uncached_input_tokens",
                "output_tokens", "total_tokens", "estimated_cost", "commands", "successful_commands",
                "unparsed_lines"):
        values = [row[key] for row in attempts]
        totals[key] = None if None in values else sum(values)
    tools = Counter()
    for row in attempts:
        tools.update(row["tools"])
    totals["tools"] = dict(tools)
    return dict(role=role, rates=rates, attempts=attempts, totals=totals)
