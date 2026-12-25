"""主持端实验命令。只有 compare 可以发起新的模型调用。"""
from contextlib import ExitStack, redirect_stdout
import json
from pathlib import Path
import sys
import time

from . import capabilities, provenance, settings, trials
from .casefiles import VERSIONS, load_case, read, require, save, sha

POLICIES = {"keep": "保留", "optional": "按需使用", "retest": "待复验", "retire": "退役"}


def configure(parser):
    sub = parser.add_subparsers(dest="action", required=True)
    for key, help_text in [
        ("check", "只读预检两个新工单"),
        ("plan", "登记严格对照，绑定两份新工单的初稿"),
        ("observe", "回看两份已有工单，不认定为单变量实验"),
        ("compare", "向独立会话派发一次跨工单匿名比较，已有结论则复验"),
        ("report", "复核两份初稿、盲评和取舍记录"),
        ("record", "追加一条维护者的适用范围和取舍"),
        ("provenance", "导出不含本地路径的环境、模型与 Harness 复现声明"),
        ("verify-provenance", "核对复现声明相对当前能力包、模型与 Harness 是否已过期"),
        ("usage", "核算单份工单的派发与工具使用"),
    ]:
        p = sub.add_parser(key, help=help_text)
        if key == "usage":
            p.add_argument("run", type=Path)
            p.add_argument("version", choices=VERSIONS)
            p.add_argument("--role", default="author", choices=["author", "visual", "engineering", "compare"])
        elif key == "verify-provenance":
            p.add_argument("file", type=Path, help="由 provenance --json 导出的 JSON 复现声明")
            p.add_argument("--pack", type=Path, action="append", help="核对当前能力包，可重复指定不同包")
            p.add_argument("--model", help="核对当前模型 ID")
            p.add_argument("--effort", choices=settings.EFFORTS, help="核对当前推理强度")
            p.add_argument("--blender", help="核对当前 Blender 可执行文件")
            p.add_argument("--codex", help="核对当前 Codex CLI 命令名或路径")
            history = p.add_mutually_exclusive_group()
            history.add_argument("--layerfs", type=Path, action=capabilities.SinglePath,
                                 help="核对当前 LayerFS 可执行文件")
            history.add_argument("--no-layerfs", action="store_true", help="按关闭 LayerFS 核对")
            p.add_argument("--no-host", action="store_true", help="跳过宿主核验，仅作局部检查")
            p.add_argument("--json", action="store_true", help="输出结构化核验结果")
            p.add_argument("--strict", action="store_true", help="核心变化或核验不完整时返回失败")
        elif key != "check":
            p.add_argument("root", type=Path, help="仓外独立实验目录")
        if key in ("check", "plan", "observe"):
            p.add_argument("baseline", type=Path)
            p.add_argument("candidate", type=Path)
        if key in ("check", "plan"):
            p.add_argument("--variable", required=True, action=capabilities.SinglePath,
                           help="repeat、pack:名称 或 file:名称/包内相对路径")
            p.add_argument("--checkpoints", nargs=2, type=Path, action=capabilities.SinglePath,
                           metavar=("LEFT", "RIGHT"), help="绑定各自工单且源码和交接相同的阶段快照")
        if key == "compare":
            p.add_argument("--recover-interrupted", action="store_true", help="确认首轮比较中断后用新线程补审")
        if key in ("usage", "report", "record", "provenance"):
            p.add_argument("--rates", nargs=3, type=float, metavar=("INPUT", "CACHED", "OUTPUT"),
                           help="每百万未缓存输入、缓存输入、输出的同币种单价")
        if key in ("report", "provenance"):
            p.add_argument("--json", action="store_true", help="输出结构化 JSON")
        if key == "provenance":
            p.add_argument("--out", type=Path, action=capabilities.SinglePath,
                           help="将脱敏声明写入新文件（不覆盖已有文件）")
        if key == "record":
            p.add_argument("--decision", choices=POLICIES, required=True)
            for name in ("scope", "reason", "limitations"):
                p.add_argument("--" + name, required=True)
            p.add_argument("--preference", choices=(*trials.SIDES, "tie", "unknown"), default="unknown",
                           help="人工选稿，与模型评审分开")


def _check_builds(root, plan, runs):
    """只查已派发的本地证据，回查旧计划不要求当前机器仍安装原构建。"""
    def verify(job, expected_base):
        if not (job / "1").exists():
            return
        clock = read(job / "clock.json")
        require(clock.get("base_sha256") == expected_base, "派发基座与实验计划不符")
        for number in ("1", "2"):
            if (job / number).exists():
                probe = read(job / f"probe-{number}.json")
                # 老探针只记录了挂载信息。
                if "harness_sha256" in probe:
                    require(probe["harness_sha256"] == plan["codex_sha256"], "Codex 构建与实验计划不符")

    for side, run in runs.items():
        for role in ("author", "visual", "engineering"):
            verify(run / "v0" / role, plan[side]["base_sha256"])
    verify(root / "compare", plan["baseline"]["base_sha256"])


def _verified_source(run, case, entry, digest):
    from . import reviews
    version = run / "v0"
    job = version / "author"
    clock = read(job / "clock.json")
    task = read(version / "task.json")
    if entry:
        trials.verify_task(entry, case, task)
        require(clock.get("experiment_sha256") == digest and clock["base_sha256"] == case["base_sha256"]
                and clock.get("retain_session") is True,
                "实际派发与登记计划不符")
    result = {"checkpoint": task.get("checkpoint"), "dispatch_base_sha256": clock.get("base_sha256"),
              "snapshot": None, "review": None}
    if (version / "snapshot.json").exists() or (version / "snapshot").exists():
        require((version / "snapshot.json").is_file() and (version / "snapshot").is_dir(), "交付快照不完整")
        if not (version / "decision.json").exists():
            reviews.verify_snapshot(version, case)
        result.update(snapshot=sha(version / "snapshot.json"), render=sha(version / "snapshot/render.png"))
    if (version / "decision.json").exists():
        require(result["snapshot"], "已有审核但缺少快照")
        decision = reviews.verify_decision(version, case)
        result["review"] = {k: decision[k] for k in ("state", "issues", "reproduction", "keep", "gaps")}
        result["review"]["sha256"] = sha(version / "decision.json")
    result["retain_session"] = clock.get("retain_session")
    return result


def _attempts(data, key):
    item = data.get(key, {})
    usage = item.get("usage", item) or {}
    return [{k: v for k, v in row.items() if k != "estimated_cost"} for row in usage.get("attempts", [])]


def _records(root, current):
    rows = []
    for path in sorted(root.glob("record-*.json")):
        row = read(path)
        require(path.name == f"record-{row['created_ns']}-{capabilities._digest(row)}.json"
                and row["evidence"]["plan_sha256"] == current["plan_sha256"], "取舍记录已变动")
        # 可在登记后追加审核或新尝试，但不能丢失登记时已有的依据。单价可以另算。
        evidence = row["evidence"]
        for side in trials.SIDES:
            for key in ("snapshot", "review"):
                if evidence[side][key]:
                    require(current[side][key] == evidence[side][key], "取舍所依据的交付或审核已变化")
        if (evidence["comparison"] or {}).get("report"):
            require(current["comparison"] == evidence["comparison"], "取舍所依据的盲评已变化")
        for key in (*trials.SIDES, "comparison_usage"):
            old = _attempts(evidence, key)
            require(_attempts(current, key)[:len(old)] == old, "取舍所依据的派发已变化")
        rows.append(row)
    return rows


def report(root, rates=None, *, loaded=None):
    from . import cross_review, jobs, usage

    plan, runs, cases = loaded or trials.load(root)
    digest = sha(root / "plan.json")
    result = {"plan": plan, "plan_sha256": digest, "comparison": None}
    controlled = plan["mode"] == "controlled"
    if controlled:
        _check_builds(root, plan, runs)
    threads = []
    for side, run in runs.items():
        case = cases[side]
        if controlled and not (run / "v0").exists():
            result[side] = dict(snapshot=None, review=None, usage=None)
            continue
        item = result[side] = _verified_source(run, case, plan[side] if controlled else None, digest)
        job = run / "v0/author"
        item["usage"] = usage.collect(job, "author", case, rates)
        threads.extend(jobs.thread_ids(job))
        threads.extend(cross_review.reviewer_threads(run / "v0", case))
    left, right = [(result[s]["usage"] or {}).get("totals", {}) for s in trials.SIDES]
    result["candidate_minus_baseline"] = {
        k: None if left.get(k) is None or right.get(k) is None else right[k] - left[k]
        for k in ("elapsed_seconds", "total_tokens", "uncached_input_tokens", "cached_input_tokens",
                  "output_tokens", "estimated_cost", "commands")
    }
    job = root / "compare"
    if (job / "result.json").exists():
        result["comparison"], result["identical_views"] = cross_review.verified_images(root, *runs.values())
    elif job.exists() or job.is_symlink():
        result["comparison"] = {"state": "unfinished"}
    if (job / "1").exists():
        result["comparison_usage"] = usage.collect(job, "compare", cases["baseline"], rates)
        threads.extend(jobs.thread_ids(job))
    require(len(set(threads)) == len(threads), "两工单及比较必须使用独立会话")
    result["records"] = _records(root, result)
    return result


def record(root, args, data):
    require(all(data[s]["usage"] for s in trials.SIDES), "两边均有派发记录后才可登记取舍")
    fields = {key: getattr(args, key).strip() for key in ("scope", "reason", "limitations")}
    require(all(fields.values()), "需要说明适用范围、理由和局限")
    now = time.time_ns()
    row = dict(created_ns=now, decision=args.decision, preference=args.preference, **fields,
               evidence={k: v for k, v in data.items() if k not in ("records", "plan")})
    path = root / f"record-{now}-{capabilities._digest(row)}.json"
    save(path, row)
    print(f"已记录维护者取舍，原裁决和能力包未改变。{path}")


def _cost_summary(totals):
    def number(key):
        value = totals[key]
        return "未知" if value is None else f"{value:,.6f}".rstrip("0").rstrip(".")
    return (f"耗时 {number('elapsed_seconds')} 秒，命令 {number('commands')} 次，"
            f"看图 {totals['tools'].get('view_image', 0)} 次，"
            f"未缓存输入 {number('uncached_input_tokens')}，缓存输入 {number('cached_input_tokens')}，"
            f"输出 {number('output_tokens')}，总 token {number('total_tokens')}，估算费用 {number('estimated_cost')}")


def summary(data):
    plan = data["plan"]
    controlled = plan["mode"] == "controlled"
    print("事前登记对照" if controlled else "事后回顾，无法归因", plan["variable"] or "")
    print("另有差异", "、".join(plan["differing_fields"]) or "无")
    if plan.get("unverified"):
        print("旧工单缺少", "、".join(plan["unverified"]))
    print("作者材料变化", "、".join(plan["changed_files"]) or "无")
    for side in trials.SIDES:
        item = data[side]
        print(f"\n{side}　{plan[side]['run']}")
        if not item["usage"]:
            print("尚未派发")
            continue
        total = item["usage"]["totals"]
        print("交付" if item["snapshot"] else "无快照", "常规审核", (item["review"] or {}).get("state", "无裁决"))
        print(_cost_summary(total))
        for attempt in item["usage"]["attempts"]:
            print(f"第 {attempt['attempt']} 次　{attempt['state']}　{attempt['model_evidence'] or '模型未确认'}")
            for pack in attempt["capabilities"]:
                print(f"第 {attempt['attempt']} 次　{pack['name']}　命令提及 {len(pack['command_mentions'])} 次，"
                      f"识别到直接调用 {len(pack['direct_calls'])} 次")
    delta = data["candidate_minus_baseline"]
    print("\n候选减基线（仅作者）", "　".join(
        f"{name}={format(n, '+.10g') if n is not None else '未知'}" for name, n in delta.items()))
    comparison = data["comparison"]
    print("跨工单盲评", comparison["state"] if comparison else "未进行")
    for name in data.get("identical_views", []):
        print("该角度两版像素相同，不能据此区分版本", name, "B" + name[1:])
    if "comparison_usage" in data:
        print(_cost_summary(data["comparison_usage"]["totals"]))
    if comparison and "report" in comparison:
        print(comparison["labels"], comparison["report"]["summary"])
        for keep in comparison["report"]["keep"]:
            print("保留", keep)
        for loss in comparison["findings"]:
            print(loss["version"], loss["severity"], loss["detail"])
        for gap in comparison["report"]["gaps"]:
            print("缺证", gap)
    for note in data["records"]:
        print(POLICIES[note["decision"]], note["scope"], note["reason"], note["limitations"],
              "人工选稿", note["preference"])


def run(args):
    from . import cross_review, usage
    from .pipeline import exclusive, dispatch_busy

    rates = getattr(args, "rates", None)
    if rates is not None:
        rates = usage.validate_rates(dict(zip(("input", "cached_input", "output"), rates)))
    if args.action == "usage":
        run = args.run.resolve()
        require(not dispatch_busy(run), "派发中，请稍后核算")
        result = usage.collect(run / args.version / args.role, args.role, load_case(run), rates)
    elif args.action == "verify-provenance":
        card = read(args.file)
        result = provenance.verify(
            card, pack=args.pack, model=args.model, effort=args.effort,
            blender=args.blender, codex=args.codex, layerfs_bin=args.layerfs,
            no_layerfs=args.no_layerfs, check_host=not args.no_host,
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            print(provenance.verify_summary(result), end="")
        if args.strict and result["status"] == "stale":
            raise ValueError("复现声明已过期，请按当前能力包、模型或 Harness 重新复验")
        if args.strict and result["status"] == "incomplete":
            raise ValueError("复现声明存在未核验项，请补充参数或重新复验")
        return
    elif args.action in ("check", "plan", "observe"):
        root = None if args.action == "check" else args.root.expanduser().resolve()
        variable = getattr(args, "variable", None)
        require(args.action == "observe" or variable, "必须明确指定唯一变量")
        result = trials.prepare(root, args.baseline.resolve(), args.candidate.resolve(), variable,
                                getattr(args, "checkpoints", None) or (None, None))
    else:
        root = args.root.expanduser().resolve()
        require((root / "plan.json").is_file() and not (root / ".dispatch.lock").is_symlink(),
                "缺少实验计划或锁文件异常")
        with ExitStack() as locks:
            if args.action in ("record", "compare"):
                locks.enter_context(exclusive(root))
            else:
                require(not dispatch_busy(root), "比较派发中，请稍后核算")
            live = args.action == "compare" and not (root / "compare/result.json").exists()
            loaded = trials.load(root, live=live)
            plan, runs, cases = loaded
            for path in runs.values():
                require(not dispatch_busy(path), "工单派发中，请稍后核算")
            if args.action == "compare":
                if args.recover_interrupted:
                    from . import jobs
                    job = root / "compare"
                    require(live and (job / "1/status.json").is_file() and not (job / "2").exists(),
                            "无跨单盲审恢复机会")
                    jobs.interrupted_review(job, cases["baseline"], record=not (job / "interruption.json").exists())
                if live and any(root.glob("record-*.json")):
                    report(root, loaded=loaded)
                elif plan["mode"] == "controlled":
                    _check_builds(root, plan, runs)
                    for side, path in runs.items():
                        _verified_source(path, cases[side], plan[side], sha(root / "plan.json"))
                with redirect_stdout(sys.stderr):
                    result = cross_review.compare(root, *runs.values())
            else:
                result = report(root, rates, loaded=loaded)
                if args.action == "record":
                    return record(root, args, result)
                if args.action == "provenance":
                    card = provenance.build(result, cases, runs)
                    text = (json.dumps(card, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
                            if args.json else provenance.markdown(card))
                    if args.out is not None:
                        dest = args.out.absolute()
                        require(not dest.exists() and not dest.is_symlink(), f"目标已存在，未覆盖 {dest}")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with dest.open("x", encoding="utf-8") as stream:
                            stream.write(text)
                        print(f"已导出脱敏复现声明 {dest}")
                        return
                    print(text, end="")
                    return
                if not args.json:
                    return summary(result)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
