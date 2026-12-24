"""主持端的本机静帧实验队列。每次领取只执行一条已有命令。"""
from contextlib import ExitStack, redirect_stdout
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from . import dispatch, experiment, isolation, jobs, trials
from .files import read, require, save, sha, staging


def configure(parser):
    sub = parser.add_subparsers(dest="action", required=True)
    for name, help_text in (("plan", "锁定新批次并预览双方初稿"), ("status", "只读查看派发进度"),
                            ("run", "执行或继续已核准批次，会消耗模型额度"),
                            ("skip", "人工隔离未完成的实验对，不再调度")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("root", type=Path)
        if name == "plan":
            p.add_argument("pairs", type=Path, nargs="+", help="已登记的严格对照目录")
            p.add_argument("--jobs", type=int, default=1, help="同时执行的实验对数量，默认 1")
            p.add_argument("--min-free-gib", type=int, default=0, help="每个工作卷的可用空间下限")
            p.add_argument("--space-path", type=Path, action="append", default=[],
                           help="额外检查可用空间的目录，例如 WSL 宿主卷挂载点，可重复")
        if name == "run":
            p.add_argument("--sha256", required=True, help="核准的 batch.json 摘要")
            p.add_argument("--max-stages", type=int, help="本次最多再领取几条命令")
        if name == "skip":
            p.add_argument("id", type=int, help="status 中的实验对序号")
            p.add_argument("--reason", required=True)


def _load(root, pair, digest):
    require(sha(pair / "plan.json") == digest, "实验对计划已变动")
    plan, runs, cases = trials.load(pair, live=True)
    require(plan["mode"] == "controlled" and not any(plan[s]["checkpoint"] for s in runs),
            "批次只接受未指定阶段快照的严格对照")
    case = cases["baseline"]
    cli = isolation.runtime(case["runtime"]["codex"])
    home = Path(os.getenv("CODEX_HOME", Path.home() / ".codex"))
    mounts = [*isolation.shared_roots(cli), case["blender"], home]
    isolation.separate_mounts([*mounts, pair, *runs.values()], [root])
    return runs, cases, mounts


def _mount(path):
    require(path.is_dir() and path.resolve() == path, f"空间检查目录缺失或变动 {path}")
    return str(next(p for p in (path, *path.parents) if p.is_mount()))


def _plan(root, args):
    from .pipeline import author

    require(args.jobs > 0 and args.min_free_gib >= 0, "并发须为正，空间下限不能为负")
    pairs = [p.expanduser().resolve() for p in args.pairs]
    require(len(set(pairs)) == len(pairs), "实验对重复")
    extra = [p.expanduser().resolve() for p in args.space_path]
    volumes = {str(p): _mount(p) for p in extra}
    entries = []
    mounts = set()
    gpu_locks = set()
    pending = []
    for i, pair in enumerate(pairs):
        digest = sha(pair / "plan.json")
        runs, cases, tools = _load(root, pair, digest)
        mounts.update(tools)
        gpu_locks.add(isolation.lock_path(cases["baseline"]["runtime"]).resolve())
        require(args.jobs == 1 or len(gpu_locks) == 1, "并发实验须共用同一 GPU 锁")
        entries.append(dict(pair=str(pair), runs=list(map(str, runs.values())), sha256=digest,
                            previews={}, first=trials.SIDES[i % 2]))
        pending.append((runs, cases))
    # 在写入任何私有预览之前，先排除跨对挂载重叠。
    isolation.separate_mounts(mounts, _private(entries))
    with staging(root) as temp:
        for i, (runs, cases) in enumerate(pending, 1):
            for side, run in runs.items():
                preview = temp / f"{i}-{side}.json"
                with preview.open("x") as stream, redirect_stdout(stream):
                    author(run, cases[side], "v0", dry_run=True)
                entries[i - 1]["previews"][side] = sha(preview)
        save(temp / "batch.json", dict(format=1, root=str(root), pairs=entries,
                                      jobs=args.jobs, min_free_gib=args.min_free_gib, space_paths=volumes))
    print(sha(root / "batch.json"))


def _private(entries):
    # 已跳过的工单仍是私有材料。按冻结路径交叉检查，无需重读其他工单或重跑环境探针。
    return [path for row in entries for path in (row["pair"], *row["runs"])]


def _stages(pair, runs, first):
    order = sorted(runs, key=lambda s: s != first)
    for side in order:
        run = runs[side]
        yield ["draft", str(run)], run / "v0/snapshot.json", [run / "v0", run / "work/v0"]
    for side in order:
        run = runs[side]
        yield ["review", str(run), "v0"], run / "v0/decision.json", [run / "v0/visual", run / "v0/engineering"]
    yield ["experiment", "compare", str(pair)], pair / "compare/result.json", [pair / "compare"]


def _quota(dirs):
    return jobs.quota_blocked([dirs[0] / "author"] if dirs[0].name == "v0" else dirs)


def _position(root, i, row):
    pair = Path(row["pair"])
    skip = root / f"{i}-skip.json"
    if skip.exists():
        require(read(skip)["sha256"] == row["sha256"], "跳过记录与实验对不符")
        return "skipped", None
    for side in trials.SIDES:
        require(sha(root / f"{i}-{side}.json") == row["previews"][side], "预览已变动")
    require(sha(pair / "plan.json") == row["sha256"], "实验对计划已变动")
    plan = read(pair / "plan.json")
    runs = {s: Path(plan[s]["run"]) for s in trials.SIDES}
    count = 0
    for k, (argv, result, dirs) in enumerate(_stages(pair, runs, row["first"]), 1):
        step = root / f"{i}-{k}"
        if not step.exists():
            require(not step.is_symlink() and not any(p.exists() or p.is_symlink() for p in dirs + [result]),
                    "检测到批次以外的派发，拒绝接手")
            continue
        require(k == count + 1 and not step.is_symlink()
                and read(step / "start.json")["argv"] == argv, "领取记录缺失或不符")
        end = step / "end.json"
        if end.exists():
            digest = read(end)["result"]
            require(not digest or digest == sha(result), "派发结果已变动")
        if not result.exists():
            # 不能对仍在写入的尝试做整对 report，但先前已交付的一侧仍可复核。
            _, _, cases = trials.load(pair)
            for side, run in runs.items():
                if (run / "v0/snapshot.json").exists():
                    experiment._verified_source(run, cases[side], plan[side], row["sha256"])
            if _quota(dirs):
                return "quota", count
            return ("failed" if end.exists() else "pending"), count
        if read(result).get("state") == "incomplete":
            experiment.report(pair)
            return "incomplete", count
        count = k
    if count:
        # 父进程被杀后，子进程可能已提交结果。续行前按原证据复核所有已领取的结果。
        experiment.report(pair)
    return ("done" if count == k else "ready"), count


def _positions(root, data):
    rows = []
    for i, entry in enumerate(data["pairs"], 1):
        try:
            state, count = _position(root, i, entry)
            rows.append(dict(id=i, state=state, stages=count))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            rows.append(dict(id=i, state="invalid", error=str(exc)))
    return rows


def _lock(stack, path):
    fd = stack.enter_context(path.open("rb")).fileno()
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError(f"批次或实验对仍在执行 {path}") from None
    return fd


def _start(root, data, i, count, locks, cancel, active):
    row = data["pairs"][i - 1]
    pair = Path(row["pair"])
    runs, _, mounts = _load(root, pair, row["sha256"])
    require(list(map(str, runs.values())) == row.get("runs"), "工单目录与批次不符")
    isolation.separate_mounts(mounts, _private(data["pairs"]))
    argv, result, dirs = list(_stages(pair, runs, row["first"]))[count]
    extra = data["space_paths"]
    for path, mount in extra.items():
        require(_mount(Path(path)) == mount, f"空间检查挂载点已变动 {path}")
    for path in (root, pair, *runs.values(), *map(Path, extra)):
        require(shutil.disk_usage(path).free > data["min_free_gib"] * 2**30, f"可用空间不足 {path}")
    require(not any(p.exists() or p.is_symlink() for p in dirs + [result]), "任务已分配，拒绝重发")
    if cancel.is_set():
        raise KeyboardInterrupt
    # 环境复核期间其他命令可能已失败，审核一个角色也可能先报限流。
    for proc, *_, pending in active.values():
        if proc.poll() is not None:
            return None  # 先回收并核对刚结束的任务，再继续出队。
        require(not _quota(pending), "其他命令限流，已停止领取")
    step = root / f"{i}-{count + 1}"
    with staging(step) as temp:
        save(temp / "start.json", dict(argv=argv, started=time.time()))
    # 先持久化领取。锁由本机调度子进程继承，真正的 CLI 与沙盒不会继承。
    for path in (step / "start.json", step, root):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    print(f"领取 {step.name} {argv[0]}", flush=True)
    with (step / "command.log").open("xb") as log:
        return _execute(argv, locks, log), step, result, count + 1, dirs


def _execute(argv, locks, log):
    return subprocess.Popen([sys.executable, isolation.REPO / "src/run.py", *argv],
                            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                            pass_fds=locks)


def _drain(root, data, rows, locks, limit):
    active = {}
    ready = {r["id"]: r["stages"] for r in rows if r["state"] == "ready"}
    require(len(ready) + sum(r["state"] in ("done", "skipped") for r in rows) == len(rows),
            "有未闭合或异常实验对，请查看 batch status")
    stopped = False
    with dispatch.interruptible() as cancel:
        try:
            while active or (ready and not stopped and limit != 0 and not cancel.is_set()):
                for i, (proc, step, result, number, _) in list(active.items()):
                    if proc.poll() is None:
                        continue
                    del active[i]
                    save(step / "end.json", dict(returncode=proc.returncode, finished=time.time(),
                                                 result=sha(result) if result.exists() else None))
                    if proc.returncode or not result.exists() or read(result).get("state") == "incomplete":
                        stopped = True
                    elif result.name == "result.json":
                        experiment.report(result.parent.parent)
                    else:
                        ready[i] = number
                if ready and len(active) < data["jobs"] and not stopped and limit != 0 and not cancel.is_set():
                    i = min(ready)
                    job = _start(root, data, i, ready[i], locks, cancel, active)
                    if job is None:
                        continue
                    active[i] = job
                    del ready[i]
                    if limit is not None:
                        limit -= 1
                elif active:
                    time.sleep(0.1)
        finally:
            for proc, *_ in active.values():
                proc.wait()
    require(not stopped, "实验暂停，请查看 batch status 和对应 command.log")


def run(args):
    root = args.root.expanduser().absolute()
    require(root.resolve() == root and not root.is_relative_to(isolation.REPO)
            and not any((p / name).exists() for p in root.parents
                        for name in ("case.json", "plan.json", "batch.json")), "请使用独立仓外批次目录")
    if args.action == "plan":
        return _plan(root, args)
    path = root / "batch.json"
    data = read(path)
    require(data["format"] == 1 and data["root"] == str(root), "批次版本或目录不符")
    if args.action == "status":
        return print(json.dumps(_positions(root, data), indent=2, ensure_ascii=False))
    with ExitStack() as stack:
        locks = [_lock(stack, path)]
        if args.action == "skip":
            require(1 <= args.id <= len(data["pairs"]) and args.reason.strip(), "序号或理由无效")
            state = _positions(root, data)[args.id - 1]["state"]
            require(state in ("pending", "failed", "quota", "incomplete", "invalid"), "只允许隔离未闭合或异常实验对")
            save(root / f"{args.id}-skip.json", dict(reason=args.reason, state=state, time=time.time(),
                                                     sha256=data["pairs"][args.id - 1]["sha256"]))
            return
        require(args.sha256 == sha(path), "批次摘要不符")
        require(args.max_stages is None or args.max_stages > 0, "领取上限必须为正数")
        for i, row in enumerate(data["pairs"], 1):
            if not (root / f"{i}-skip.json").exists():
                locks.append(_lock(stack, Path(row["pair"]) / "plan.json"))
        _drain(root, data, _positions(root, data), locks, args.max_stages)
