"""宿主本地流程账本。计划声明依赖，调用方显式选择下一步。"""
from contextlib import nullcontext
import fcntl
import json
import math
from pathlib import Path
import re
import time
import tomllib

from . import base, catalog, steps
from .files import read, require, save, sha, staging

ID = re.compile(r"[a-z][a-z0-9_-]{0,62}")
TOKEN_FIELDS = ("uncached_input_tokens", "cached_input_tokens", "output_tokens")


def configure(parser):
    sub = parser.add_subparsers(dest="action", required=True)
    for name, help_text in (
        ("start", "从 TOML 建立仓外账本"), ("step", "隔离运行指定脚本阶段"),
        ("draft", "按上游交接派发静帧初稿"), ("add", "回查既有执行"),
        ("collect", "复核并收录中断后已有的执行结果，不重发"),
        ("decide", "为指定交付记录人工决定"), ("report", "复核来源并汇总"),
        ("compare", "观察性并列两份流程"), ("save", "从静帧交付导出锁定能力组合的 TOML"),
        ("list", "按名称、模型或能力包查找本地流程")):
        cmd = sub.add_parser(name, help=help_text, allow_abbrev=False)
        cmd.add_argument("ledger", type=Path, help="账本目录" if name != "list" else "多个账本的父目录")
        if name in ("step", "draft", "add", "decide"):
            cmd.add_argument("stage")
        if name in ("report", "compare", "list"):
            cmd.add_argument("--codex", help="核对指定本机 Codex CLI 版本与构建")
        if name == "start":
            cmd.add_argument("plan", type=Path)
            cmd.add_argument("--retrospective", action="store_true", help="只读导入历史，不允许新派发")
        elif name == "step":
            steps.configure(cmd, standalone=False)
        elif name in ("draft", "add"):
            cmd.add_argument("run", type=Path)
            if name == "draft":
                cmd.add_argument("--dry-run", action="store_true")
            else:
                cmd.add_argument("--archive", type=Path, help="历史静帧派发所用的原冻结副本")
        elif name == "collect":
            cmd.add_argument("--close-interrupted", action="store_true",
                             help="明确放弃恢复，将可核验的静帧作者首次中断记为无交付")
        elif name == "decide":
            cmd.add_argument("artifact", help="report 中的交付摘要")
            cmd.add_argument("--choice", choices=("use", "stop"), required=True)
            cmd.add_argument("--reason", required=True, help="仅宿主可见")
            cmd.add_argument("--seconds", type=float)
        elif name == "report":
            cmd.add_argument("--head", help="另存的最新账本摘要，防止回退")
        elif name == "compare":
            cmd.add_argument("other", type=Path)
        elif name == "list":
            cmd.add_argument("--name")
            cmd.add_argument("--model")
            cmd.add_argument("--pack")


def _ledgers(args):
    if args.action == "list":
        require(args.ledger.is_dir(), "需要账本父目录")
        return [p.parent for p in sorted(args.ledger.glob("*/plan.json"))]
    if args.action == "compare":
        return [args.ledger, args.other]
    return [args.ledger]


def needs_still(args):
    if getattr(args, "codex", None):
        return True
    return args.action != "start" and any(
        s["kind"] == "still" for root in _ledgers(args) for s in read(root / "plan.json")["plan"]["stage"])


def validate(plan):
    require(set(plan) <= {"name", "purpose", "stage", "binding", "exact_packs"} and ID.fullmatch(plan["name"])
            and type(plan.get("exact_packs", False)) is bool
            and isinstance(plan["purpose"], str) and plan["purpose"].strip()
            and isinstance(plan["stage"], list) and plan["stage"], "需要名称、用途和阶段")
    stages = {}
    for spec in plan["stage"]:
        name, kind = spec["id"], spec["kind"]
        require(set(spec) <= {"id", "kind", "requires", "decision"} and ID.fullmatch(name)
                and name not in stages and kind in ("script", "still")
                and type(spec.get("decision", False)) is bool, "无效或重复的阶段")
        parents = spec.get("requires", [])
        require(isinstance(parents, list) and len(set(parents)) == len(parents)
                and all(p in stages and stages[p]["kind"] == kind for p in parents)
                and (kind != "still" or len(parents) <= 1), "只能引用已声明的同类上游，静帧只接一份交付")
        stages[name] = spec
    pins = {name: {} for name in stages}
    require(isinstance(plan.get("binding", []), list), "需要 binding 数组")
    for item in plan.get("binding", []):
        name, pack = item["stage"], item["pack"]
        require(set(item) == {"stage", "pack", "sha256"} and name in stages
                and stages[name]["kind"] == "still" and re.fullmatch("[a-z][a-z0-9-]{0,62}", pack)
                and pack not in pins[name] and re.fullmatch("[0-9a-f]{64}", item["sha256"]),
                "能力绑定需要静帧阶段、唯一包名和完整摘要")
        pins[name][pack] = item["sha256"]
    return stages, {name: (entries, plan.get("exact_packs", False)) for name, entries in pins.items()}


def _start(args):
    plan = tomllib.loads(args.plan.read_text(encoding="utf-8"))
    validate(plan)
    root = args.ledger.resolve()
    require(not root.is_relative_to(base.REPO) and not any((p / name).exists()
            for p in root.parents for name in ("case.json", "request.json", "plan.json")), "请使用独立仓外目录")
    with staging(root) as temp:
        save(temp / "plan.json", dict(format=1, plan=plan, retrospective=args.retrospective))
        (temp / "events").mkdir()
        (temp / "plan.sha256").write_text(sha(temp / "plan.json"))
    return dict(head=sha(root / "plan.json"), name=plan["name"], retrospective=args.retrospective)


def _receipt(spec, source, parents, pins, *, failed=False):
    run = Path(source["run"])
    upstream = {k: v["receipt"] for k, v in parents.items()}
    if spec["kind"] == "script":
        result = steps.receipt(run, {k: v["artifact"] for k, v in upstream.items()})
        if result["artifact"] or result["input_files"]:
            require(result["input_files"] == {k: v["files"] for k, v in upstream.items()},
                    "脚本实收文件与上游不符")
        return result
    from . import still_workflow
    archive = Path(source["archive"]) if source.get("archive") else None
    return still_workflow.receipt(run, next(iter(upstream.values()), None), pins, archive, failed=failed)


class Ledger:
    """每次从计划和追加事件重建，重新核对引用的本地证据。"""
    def __init__(self, folder):
        self.root = folder.resolve()
        path = self.root / "plan.json"
        self.head = sha(path)
        require(self.head == (self.root / "plan.sha256").read_text(), "计划已变动")
        data = read(path)
        require(data["format"] == 1 and type(data["retrospective"]) is bool, "流程格式不符")
        self.plan, self.retro = data["plan"], data["retrospective"]
        self.stages, self.pins = validate(self.plan)
        self.rows, self.done, self.choices = [], {}, {}
        self.pending = None
        self.count = 0
        directory = self.root / "events"
        require(directory.is_dir() and not directory.is_symlink(), "账本目录异常")
        for file in sorted(directory.iterdir()):
            event = read(file)
            digest = catalog._digest(event)
            require(file.name == self._name(digest) and event["previous"] == self.head, "事件缺失或摘要不符")
            self._apply(event)
            self.head = digest
            self.count += 1

    def _name(self, digest):
        return f"{self.count + 1:06d}-{digest}.json"

    def append(self, action, **values):
        event = dict(action=action, previous=self.head, host_ns=time.time_ns(), **values)
        digest = catalog._digest(event)
        self._apply(event, replay=False)
        save(self.root / "events" / self._name(digest), event)
        self.head = digest
        self.count += 1

    def parents(self, name):
        require(name in self.stages and name not in self.done, "未知或已交付的阶段")
        upstream = self.stages[name].get("requires", [])
        for key in upstream:
            require(key in self.done, f"缺少上游交付 {key}")
            if self.stages[key].get("decision") and not self.retro:
                require(self.choices.get(key, {}).get("choice") == "use", f"需要人工选定上游交付 {key}")
        return {k: self.done[k] for k in upstream}

    def _apply(self, event, *, replay=True):
        action = event["action"]
        if action == "decision":
            stage = event["stage"]
            require(not self.retro and self.pending is None and stage in self.done and stage not in self.choices
                    and self.stages[stage].get("decision") and event["choice"] in ("use", "stop")
                    and event["reason"].strip() and event["artifact"] == self.done[stage]["receipt"]["artifact"],
                    "决定与待选交付不符")
            seconds = event["seconds"]
            require(seconds is None or math.isfinite(seconds) and seconds >= 0, "人工耗时无效")
            self.choices[stage] = event
            return
        source = event["source"]
        stage = source["stage"]
        parents = self.parents(stage)
        require(all(row["run"] != source["run"] for row in self.rows), "同次执行不能重复入账")
        if action == "started":
            require(not self.retro and self.pending is None, "有未闭合的执行")
            self.pending = source
            return
        require(action == "recorded" and (self.retro or self.pending == source), "没有对应的执行起点")
        receipt = event["receipt"]
        if replay:
            actual = _receipt(self.stages[stage], source, parents, self.pins[stage],
                              failed=event.get("failed", False) and not self.retro)
            require(receipt == actual, "来源与入账时不符")
        row = dict(source, receipt=receipt)
        self.rows.append(row)
        if receipt["artifact"]:
            self.done[stage] = row
        self.pending = None

    def _lock(self, source):
        if self.stages[source["stage"]]["kind"] == "script":
            return nullcontext()
        from . import still_workflow
        return still_workflow.exclusive(Path(source["run"]))

    def record(self, source, *, failed=False, close_interrupted=False):
        stage = source["stage"]
        spec = self.stages[stage]
        require(not close_interrupted or spec["kind"] == "still", "仅静帧作者支持封存首次中断")
        receipt = _receipt(spec, source, self.parents(stage), self.pins[stage], failed=failed)
        if spec["kind"] == "still" and not self.retro:
            from . import still_workflow
            still_workflow.check_closure(Path(source["run"]), receipt, close_interrupted)
        self.append("recorded", source=source, receipt=receipt, failed=failed or close_interrupted)
        return dict(head=self.head, artifact=receipt["artifact"], stage=stage)

    def execute(self, args):
        if args.action == "decide":
            self.append("decision", stage=args.stage, artifact=args.artifact, choice=args.choice,
                        reason=args.reason, seconds=args.seconds)
            return dict(head=self.head, choice=args.choice)
        if args.action == "collect":
            require(self.pending is not None, "没有待收录的执行")
            with self._lock(self.pending):
                return self.record(self.pending, close_interrupted=args.close_interrupted)
        require(self.pending is None and self.retro == (args.action == "add"), "请核对账本模式和未闭合执行")
        name = args.stage
        parents = self.parents(name)
        kind = self.stages[name]["kind"]
        run = args.run.resolve()
        require(not run.is_relative_to(self.root) and not self.root.is_relative_to(run)
                and not run.is_relative_to(base.REPO), "运行与账本须在仓外独立目录")
        source = dict(stage=name, run=str(run))
        if self.retro:
            if args.archive:
                require(kind == "still", "仅静帧支持冻结副本")
                source["archive"] = str(args.archive.resolve())
            return self.record(source)
        require((kind, args.action) in (("still", "draft"), ("script", "step")), "阶段类型不符")
        if kind == "script":
            require(not run.exists() and not args.run.is_symlink()
                    and not run.is_relative_to(args.source.resolve()), "使用新目录，交接由账本提供")
            require(not any((parent / "case.json").is_file() or (parent / "request.json").is_file()
                            for parent in run.parents), "不能在已有工单或执行目录内运行")
            args.run = run
            run.parent.mkdir(parents=True, exist_ok=True)
            args.from_envelope = [(k, v["run"], v["receipt"]["artifact"]) for k, v in parents.items()]
        else:
            from . import still_workflow
            previous = next(iter(parents.values()), None)
            if args.dry_run:
                return still_workflow.draft(run, previous, self.pins[name], True)
        # 先取得工单锁再登记起点。入账期间也不能让原工单追加尝试。
        with self._lock(source):
            if kind == "still":
                still_workflow.preflight(run, self.pins[name])
            self.append("started", source=source)
            try:
                if kind == "script":
                    steps.run(args)
                else:
                    still_workflow.draft(run, previous, self.pins[name], False)
            except BaseException as error:
                try:
                    self.record(source, failed=True)
                except (ValueError, KeyError, TypeError, OSError) as incomplete:
                    error.add_note(f"执行未闭合，保留起点供 collect 复核。{incomplete}")
                raise
            return self.record(source)


def _sum(values):
    known = [n for n in values if n is not None]
    missing = len(values) - len(known)
    return dict(total=sum(known) if not missing and known else None,
                known_subtotal=sum(known) if known else None, unknown=missing)


def _freshness(env, current):
    if not env:
        return {"base": "unknown"}
    checks = {"base": "unknown" if not env.get("base_sha256") else
              "match" if current == env["base_sha256"] else "changed"}
    files = env.get("step_files")
    if files:
        require(files.keys() <= set(base.RUNTIME), "步骤代码超出清单")
        checks["step_files"] = "match" if base.checksums(base.REPO, files) == files else "changed"
    return checks


def report(ledger, harness=None):
    current = base.identity()
    rows, attempts, model = [], [], []
    for row in ledger.rows:
        name, receipt = row["stage"], row["receipt"]
        spec = ledger.stages[name]
        env = receipt["environment"]
        checks = _freshness(env, current)
        if harness and spec["kind"] == "still":
            checks["harness"] = [
                {key: "unknown" if value is None or attempt.get(key) is None else
                 "match" if attempt[key] == value else "changed" for key, value in harness.items()}
                for attempt in receipt["attempts"]]
        attempts.extend(receipt["attempts"])
        if spec["kind"] == "still":
            model.extend(receipt["attempts"])
        edge = None
        if spec.get("requires") and receipt["artifact"]:
            edge = ("reconstructed_by_content_hash" if ledger.retro and spec["kind"] == "still"
                    else "checked_handoff")
        rows.append(dict(stage=name, kind=spec["kind"], artifact=receipt["artifact"],
                         requires=spec.get("requires", []), handoff=edge,
                         upstream={k: ledger.done[k]["receipt"]["artifact"] for k in spec.get("requires", [])},
                         environment={k: v for k, v in (env or {}).items() if k != "step_files"},
                         checks=checks, attempts=receipt["attempts"], packs=receipt.get("packs", {}),
                         **{k: receipt[k] for k in ("case_sha256", "brief_sha256", "delivery_sha256", "checkpoint")
                            if k in receipt}))
    starts = [r["started_at"] for r in attempts]
    ends = [r["finished_at"] for r in attempts]
    span = max(ends) - min(starts) if starts and None not in starts + ends else None
    decisions = {s: ledger.choices.get(s, {}).get("choice", "unknown") for s in ledger.done
                 if ledger.stages[s].get("decision")}
    human = [ledger.choices.get(s, {}).get("seconds") for s in decisions]
    cost = dict(wall_seconds=span, execution_seconds=_sum([r["elapsed_seconds"] for r in attempts]),
                recorded_human_decisions=len(ledger.choices), human_seconds=_sum(human),
                model_attempts=len(model), **{k: _sum([r[k] for r in model]) for k in TOKEN_FIELDS})
    pending = ledger.pending["stage"] if ledger.pending else None
    state = "open" if pending or len(ledger.done) != len(ledger.stages) else "delivered"
    if not ledger.retro and "unknown" in decisions.values():
        state = "awaiting_decision"
    if "stop" in decisions.values():
        state = "stopped"
    if pending:
        cost["wall_seconds"] = None
        for key in ("execution_seconds", *TOKEN_FIELDS):
            if key == "execution_seconds" or ledger.stages[pending]["kind"] == "still":
                cost[key].update(total=None, unknown=cost[key]["unknown"] + 1)
    return dict(name=ledger.plan["name"], purpose=ledger.plan["purpose"], head=ledger.head,
                plan_sha256=catalog._digest(ledger.plan), retrospective=ledger.retro, state=state,
                pending=pending, attribution="observational", decisions=decisions, rows=rows,
                attempts=len(attempts), failed_attempts=sum(not r["ok"] for r in attempts),
                failed_deliveries=sum(r["artifact"] is None for r in rows), cost=cost)


def _query(args):
    harness = None
    if getattr(args, "codex", None):
        from . import isolation, provenance
        binary = isolation.runtime(args.codex) / "bin/codex"
        harness = dict(harness_version=provenance.binary_version(binary), harness_sha256=sha(binary))
    roots = _ledgers(args)
    reports = [report(Ledger(p), harness) for p in roots]
    if args.action == "report":
        require(not args.head or args.head == reports[0]["head"], "账本末尾与指定摘要不同")
        return reports[0]
    if args.action == "compare":
        return dict(comparison="observational", left=reports[0], right=reports[1])
    results = []
    for root, data in zip(roots, reports, strict=True):
        if args.name and args.name != data["name"]:
            continue
        if (args.model or args.pack) and not any(
                (not args.model or args.model == row["environment"].get("model_requested"))
                and (not args.pack or args.pack in row["packs"]) for row in data["rows"]):
            continue
        stages = [dict(stage=row["stage"], model=row["environment"].get("model_requested"),
                       packs=row["packs"], checks=row["checks"], delivered=row["artifact"] is not None)
                  for row in data["rows"]]
        results.append(dict(directory=root.name, stages=stages, **{k: v for k, v in data.items() if k != "rows"}))
    return results


def _recipe(ledger):
    """对实际交付过的静帧阶段固定已发放包。仅导出计划，原始证据留在宿主。"""
    require(len(ledger.done) == len(ledger.stages) and all(s["kind"] == "still"
            for s in ledger.stages.values()), "需要各阶段均有交付的静帧流程")
    bindings = [dict(stage=stage, pack=pack, sha256=digest)
                for stage in ledger.stages
                for pack, digest in sorted(ledger.done[stage]["receipt"]["packs"].items())]
    recipe = dict(ledger.plan, binding=bindings, exact_packs=True)
    validate(recipe)
    lines = []
    def emit(fields):
        for key, value in fields.items():
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    emit({k: recipe[k] for k in ("name", "purpose", "exact_packs")})
    for section in ("stage", "binding"):
        for entry in recipe[section]:
            lines.extend(["", f"[[{section}]]"])
            emit(entry)
    text = "\n".join(lines)
    require(tomllib.loads(text) == {k: v for k, v in recipe.items() if v}, "方案不能无损写回 TOML")
    return text


def run(args):
    if args.action == "save":
        print(_recipe(Ledger(args.ledger)))
        return
    if args.action == "start":
        result = _start(args)
    elif args.action in ("report", "compare", "list"):
        result = _query(args)
    else:
        with (args.ledger / "plan.json").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = Ledger(args.ledger).execute(args)
    if result is not None:
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
