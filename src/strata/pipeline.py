"""仅在显式选择静帧流程时加载图像及本机隔离依赖。"""
from contextlib import contextmanager
import argparse
import fcntl
from pathlib import Path
import time

from . import briefs
from . import checkpoint
from . import dispatch
from . import jobs
from . import library
from . import settings
from .isolation import REPO
from .casefiles import (VERSIONS, copy_files, load_case, manifest, prepare, read, require,
                       save, sha, snapshot, staging, visual_text)


@contextmanager
def exclusive(run):
    with (run / ".dispatch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有调度运行中，请用 status 检查现场") from None
        yield


def author(run, case, version, change=None):
    folder = run / version
    index = VERSIONS.index(version)
    changes = []
    handoff = ""
    previous = None
    if index:
        from .reviews import verify_decision, feedback
        previous = run / VERSIONS[index - 1]
        decision = verify_decision(previous, case)
        require(decision["state"] in ("accepted", "revise"), "上版证据不全")
        require(decision["state"] == "revise" or change, "上版已通过，请明确提供需求变更")
        changes = read(previous / "task.json")["changes"].copy()
        if change:
            changes.append(visual_text(change, case["runtime"]["model"]))
        handoff = feedback(decision, bool(change))
    folder.mkdir(exist_ok=True)
    task = {"changes": changes, "handoff": handoff}
    if not (folder / "task.json").exists():
        save(folder / "task.json", task)
    require(read(folder / "task.json") == task, "版本已分配给不同需求")
    work = run / "work" / version
    job = folder / "author"
    if not (job / "1").exists():
        require(not any((folder / name).exists() for name in
                        ("snapshot", "snapshot.json", "decision.json", "visual", "engineering", "compare")),
                "已有下游记录但作者收据缺失，暂停派发")
    if not work.exists() and not (job / "1").exists():
        with staging(work) as temp:
            copy_files(run / "input", temp, case["inputs"])
            if previous:
                copy_files(previous / "snapshot", temp, read(previous / "snapshot.json")["files"])
    if not (job / "1").exists():
        expected = dict(case["inputs"])
        if previous:
            expected.update(read(previous / "snapshot.json")["files"])
        require(manifest(work) == expected, "作者起始文件超出清单或缺失")
    deadline = jobs.new_job(job, "author", case)
    prompt = briefs.create(case, changes, handoff, jobs.utc(deadline))
    receipt, _ = jobs.launch(job, "author", work, case, prompt, deadline)
    info = snapshot(folder, work, case["size"], receipt)
    print(f"{version} 快照已核验，{receipt['model_evidence']}，{len(info['files'])} 个交付文件")
    print(folder / "snapshot/render.png")


def dispatch_busy(run):
    """只探测现有调度锁。终端退出不能证明派发也已停止。"""
    path = run / ".dispatch.lock"
    if path.exists():
        with path.open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    return False


def show(run, case):
    print(f"证据目录 {run}")
    if dispatch_busy(run):
        print("调度器仍持有锁，请等待原任务，不要重新派发。")
    for version in VERSIONS:
        folder = run / version
        if not folder.exists():
            continue
        print(version)
        for role in jobs.ROLES:
            job = folder / role
            if (job / "clock.json").is_file() and not (job / "1").exists():
                deadline = jobs.deadline_for(job, role, case)
                print(f"  {role} 已开始计时，尚无模型派发记录，截止 {jobs.utc(deadline)}")
            for n in ("1", "2"):
                path = job / n
                if path.exists():
                    current = read(path / "status.json")
                    if n == "1" and (path.parent / "interruption.json").exists():
                        jobs.check_attempt(path.parent, path, role, case)
                        print(f"  {role}/{n} 外层中断，无有效结论")
                    elif current["state"] in ("starting", "running"):
                        state = {True: "进程存活", False: "原进程已退出", None: "进程状态未知"}[dispatch.active(path)]
                        deadline = jobs.deadline_for(job, role, case)
                        print(f"  {role}/{n} {current['state']} {state}，截止 {jobs.utc(deadline)}")
                    else:
                        result = dispatch.verify(path)
                        print(f"  {role}/{n} {result['state']} {result['model_evidence']} {result['thread_id']}")
        if (folder / "decision.json").is_file():
            from .reviews import summary, verify_decision
            decision = verify_decision(folder, case)
            require((folder / "result.md").read_text() == summary(decision), "汇总文本缺失或变动")
            print(f"  {decision['state']}，详见 {folder / 'result.md'}")
        else:
            if (folder / "snapshot.json").exists():
                from .reviews import verify_snapshot
                verify_snapshot(folder, case)
                print(f"  已核对全尺寸快照 {folder / 'snapshot/render.png'}")
            print("  尚未验收")


def reproduce(version, case, destination):
    from .inspection import build_package
    from .reviews import verify_snapshot
    verify_snapshot(version, case)
    require(not destination.resolve().is_relative_to(REPO)
            and not destination.resolve().is_relative_to(version.parent), "复现目录须在源码和原证据目录外")
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    with dispatch.interruptible() as cancel:
        build_package(version, case, time.time() + jobs.limit("engineering", case), cancel, destination=destination)
    print(f"原件复渲与源码重建完成，差异见 {destination / 'package/comparison.json'}")


def main():
    parser = argparse.ArgumentParser(prog="strata")
    commands = parser.add_subparsers(dest="cmd", required=True)
    checkpoint.configure(commands.add_parser("checkpoint", help="阶段试渲与恢复"))
    library.configure(commands.add_parser("library", help="本地作品资料库，不派发"))
    new = commands.add_parser("prepare", help="冻结单张静帧工单与素材，不派发")
    new.add_argument("--from-scratch", action="store_true", help="仅凭参考图从零构建，不能同时配置底模")
    new.add_argument("project", type=Path)
    new.add_argument("run", type=Path)
    for name in ("brief", "ref", "base", "blender", "machine", "gpu-lock"):
        new.add_argument("--" + name, type=Path)
    new.add_argument("--pinned-base", nargs=2, action="append", metavar=("LIB", "NAME"),
                     help="用资料库中已登记的起点，若另给底模则要求摘要一致")
    new.add_argument("--delivery", type=Path, help="仅给作者的附加交付说明")
    new.add_argument("--engineering-ref", type=int, action="append", metavar="N",
                     help="另给工程审一张参考图，按冻结编号从 1 开始，只能选一次")
    new.add_argument("--size", metavar="宽x高")
    new.add_argument("--codex", help="Codex CLI 的命令名或路径")
    new.add_argument("--model", help="账号可用的模型标识")
    new.add_argument("--effort", choices=settings.EFFORTS)
    new.add_argument("--author-minutes", type=int)
    new.add_argument("--review-minutes", type=int)
    for key in ("draft", "review", "repair", "status", "reproduce"):
        command = commands.add_parser(key)
        command.add_argument("run", type=Path)
        if key in ("review", "reproduce"):
            command.add_argument("version", choices=VERSIONS)
        if key == "review":
            command.add_argument("--recover-interrupted", action="store_true",
                                 help="确认外部临时故障终止了首审调度器，在原时限内补审一次")
        if key == "reproduce":
            command.add_argument("destination", type=Path, help="独立的全新输出目录")
        if key == "repair":
            command.add_argument("--from", dest="base_version", required=True, choices=VERSIONS[:-1])
            command.add_argument("--change", type=Path, help="明确的需求变更文本")
    args = parser.parse_args()
    if args.cmd == "checkpoint":
        return checkpoint.run(args)
    if args.cmd == "library":
        return library.run(args)
    if args.cmd == "prepare":
        pinned = None
        if args.pinned_base:
            require(not args.from_scratch, "--from-scratch 与 --pinned-base 冲突")
            require(len(args.pinned_base) == 1, "只能指定一次 --pinned-base")
            root, name = args.pinned_base[0]
            pinned = library.locate(Path(root).expanduser().resolve(), name)
        require(not args.engineering_ref or len(args.engineering_ref) == 1, "只能指定一次 --engineering-ref")
        prepare(args.project, args.run, *settings.resolve(args, pinned=pinned),
                delivery=args.delivery, pinned=pinned,
                engineering_ref=args.engineering_ref[0] if args.engineering_ref else None)
        return
    run = args.run.resolve()
    case = load_case(run)
    if args.cmd == "status":
        return show(run, case)
    if args.cmd == "reproduce":
        return reproduce(run / args.version, case, args.destination.absolute())
    with exclusive(run):
        if args.cmd == "draft":
            author(run, case, "v0")
        elif args.cmd == "repair":
            author(run, case, VERSIONS[VERSIONS.index(args.base_version) + 1], args.change)
        else:
            from .reviews import review, roles, verify_snapshot
            if args.recover_interrupted:
                version = run / args.version
                verify_snapshot(version, case)
                for role in roles(version):
                    folder = version / role
                    status = folder / "1/status.json"
                    if status.exists() and read(status)["state"] == "running" and not (folder / "interruption.json").exists():
                        jobs.interrupted_review(folder, case, record=True)
            review(run / args.version, case)
