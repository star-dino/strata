"""仅在显式选择静帧流程时加载图像及本机隔离依赖。"""
from contextlib import contextmanager
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import time

from . import base
from . import briefs
from . import capabilities
from . import checkpoint
from . import controller
from . import dispatch
from . import batch
from . import experiment
from . import isolation
from . import jobs
from . import layerfs
from . import library
from . import settings
from . import trials
from .isolation import REPO, session_file
from .casefiles import author_files, engineering_copies, load_case, prepare, snapshot, visual_text
from .files import copy_files, manifest, read, require, save, sha, staging
from .still import COMMANDS, DEFAULT_CHANNEL_DELTA, HANDOFF, RENDER, REVIEWERS, STYLES, VERSIONS


@contextmanager
def exclusive(run):
    with (run / ".dispatch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有调度运行中，请用 status 检查现场") from None
        yield


def _repair_task(run, case, index, change, author_note):
    from .reviews import verify_decision, feedback
    previous = run / VERSIONS[index - 1]
    decision = verify_decision(previous, case)
    require(decision["state"] in ("accepted", "revise"), "上版证据不全")
    require(decision["state"] == "revise" or change, "上版已通过，请明确提供需求变更")
    prior_tasks = [read(run / v / "task.json") for v in VERSIONS[:index]]
    changes = prior_tasks[-1]["changes"].copy()
    task = {"changes": changes, "handoff": feedback(decision, bool(change))}
    if author_note is not None:
        require(author_note.is_file() and not author_note.is_symlink() and author_note.stat().st_nlink == 1,
                "请提供独立的作者反馈文件")
        text = author_note.read_text(encoding="utf-8-sig").strip()
        require(text and "\0" not in text, "作者反馈须为非空 UTF-8 文本")
        task["author_note"] = text
    if change:
        # --change 会送审。已知的作者专属文件不能改名后直接充当画面需求。
        private = set(capabilities.author_files(case).values())
        private.update(case[k] for k in ("review_camera_sha256", "delivery_sha256") if k in case)
        for prior in VERSIONS[:index]:
            note = read(run / prior / "snapshot.json").get("handoff")
            if note:
                private.add(note)
        seed_note = run / VERSIONS[0] / "seed" / HANDOFF
        if seed_note.exists():
            private.add(sha(seed_note))
        changes.append(visual_text(change, case["runtime"]["model"], exclude=private))
    public = {s.removeprefix("\ufeff").strip() for s in (case["goal"], *changes)}
    require(all(t.get("author_note") not in public for t in [*prior_tasks, task]),
            "作者反馈不能用作公开视觉需求")
    return task, author_files(previous)


def _draft_task(run, case, stage):
    folder = run / VERSIONS[0]
    seed = folder / "seed"
    path = folder / "task.json"
    stored = read(path).get("checkpoint") if path.exists() else None
    if stored:
        digest, inherited = checkpoint.draft_files(run, case, seed, frozen=stored)
        if stage is not None:
            require(sha(stage / "input.json") == stored, "版本已分配给其他阶段快照")
    elif stage is not None:
        require(not folder.exists(), "初稿已分配，不能更换起点")
        digest, inherited = checkpoint.draft_files(run, case, stage)
    else:
        require(not seed.exists() and not seed.is_symlink(), "存在未登记的初稿起点")
        return {"changes": [], "handoff": ""}, {}
    return {"changes": [], "checkpoint": digest,
            "handoff": "Continue from the supplied draft source in src/. Rebuild and verify the result."}, inherited


def _preview(run, case, version, previous, task, files):
    require(sha(Path(case["blender"]) / "blender") == case["blender_sha256"], "Blender 已变动")
    print(json.dumps({
        "dry_run": True, "version": version, "case": sha(run / "case.json"),
        "base_sha256": base.identity(), "prepared_base_sha256": case.get("base_sha256"),
        "from": previous.name if previous else None, "checkpoint": task.get("checkpoint"),
        "model": case["runtime"]["model"], "effort": case["runtime"]["effort"],
        "layerfs": "layerfs" in case["runtime"],
        "brief_sha256": case.get("brief_sha256"), "delivery_sha256": case.get("delivery_sha256"),
        **({"author_note_sha256": hashlib.sha256(task["author_note"].encode()).hexdigest()}
           if "author_note" in task else {}),
        "author_files": files, "author_marker": "STRATA_ISOLATED " + isolation.digest_files(files),
        "review_goal": briefs.goal(case, task["changes"]),
        "review_views": case.get("review_views", []),
        "engineering_refs": [r["file"] for r in engineering_copies(case).values()],
    }, ensure_ascii=False, indent=2))


def author(run, case, version, change=None, *, recover=False, stage=None, dry_run=False, author_note=None,
           resume_thread=None):
    recover = recover or resume_thread is not None
    folder = run / version
    job = folder / "author"
    work = run / "work" / version
    seed = folder / "seed"
    index = VERSIONS.index(version)
    require(not stage or not index, "仅初稿可以指定阶段快照")
    require(author_note is None or index, "仅返修可以指定作者反馈")
    require(not folder.is_symlink() and not job.is_symlink(), "作者工单路径不能为链接")
    if dry_run:
        require(not recover and not dispatch_busy(run), "预览仅适用于没有正在派发任务的新版本")
        require(not folder.exists(), "版本已分配，请用 status 核对记录")
        require(not work.exists() and not work.is_symlink(), "作者工作区已存在")
    previous = run / VERSIONS[index - 1] if index else None
    if previous:
        task, inherited = _repair_task(run, case, index, change, author_note)
    else:
        task, inherited = _draft_task(run, case, stage)
        trials.guard(run, case, task)
    extra = capabilities.author_files(case)
    expected = {**case["inputs"], **extra, **inherited}
    if dry_run:
        return _preview(run, case, version, previous, task, expected)
    if recover:
        jobs.check_unsubmitted(folder, case, first_only=True)
    if stage is not None and not folder.exists():
        with staging(folder) as temp:
            copy_files(stage / "input", temp / "seed", inherited)
            copy_files(stage, temp / "seed", ["input.json"])
            checkpoint.draft_files(run, case, temp / "seed", frozen=task["checkpoint"])
            save(temp / "task.json", task)
    folder.mkdir(exist_ok=True)
    if not (folder / "task.json").exists():
        save(folder / "task.json", task)
    require(read(folder / "task.json") == task, "版本已分配给不同需求")
    if not (job / "1").exists():
        require(not any((folder / name).exists() for name in
                        ("snapshot", "snapshot.json", "handoff", "decision.json", *REVIEWERS,
                         "inspection-views", "result.md")),
                "已有下游记录但作者收据缺失，暂停派发")
    if not work.exists() and not (job / "1").exists():
        with staging(work) as temp:
            copy_files(run / "input", temp, case["inputs"])
            if extra:
                copy_files(run / "author-input", temp, extra)
            if previous:
                copy_files(previous / "snapshot", temp, inherited.keys() - {HANDOFF})
                if HANDOFF in inherited:
                    copy_files(previous / "handoff", temp, [HANDOFF])
            elif inherited:
                copy_files(seed, temp, inherited)
            require(manifest(temp) == expected, "作者交接复制失败")
    if not (job / "1").exists():
        require(manifest(work) == expected, "作者起始文件超出清单或缺失")
    clock = jobs.deadline_for if (job / "1").exists() else jobs.new_job
    deadline = clock(job, "author", case)
    prompt = briefs.author_prompt(case, task, jobs.utc(deadline))
    if recover:
        jobs.recover_author(job, case, work, prompt, expected, resume_thread)
    receipt, _ = jobs.launch(job, "author", work, case, prompt, deadline, expected=expected,
                             resume_thread=resume_thread)
    if "checkpoint" in task:
        checkpoint.draft_files(run, case, seed, frozen=task["checkpoint"])
    info = snapshot(folder, work, case["size"], receipt, checkpoint=task.get("checkpoint"))
    print(f"{version} 快照已核验，{receipt['model_evidence']}，{len(info['files'])} 个交付文件")
    print(folder / "snapshot" / RENDER)
    if "handoff" in info:
        print(f"已封存作者交接 {folder / 'handoff' / HANDOFF}")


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
    print("LayerFS 作者历史", "已开启" if "layerfs" in case["runtime"] else "已关闭")
    current = base.identity()
    print("当前基座", current)
    if case.get("base_sha256") != current:
        print("建项基座与当前不同或未记录", case.get("base_sha256", "未知"))
    if dispatch_busy(run):
        print("调度器仍持有锁，请等待原任务，不要重新派发。")
    for version in VERSIONS:
        folder = run / version
        if not folder.exists():
            continue
        print(version)
        for role in jobs.ROLES:
            job = folder / role
            if (job / "clock.json").is_file():
                original = read(job / "clock.json").get("base_sha256")
                if original and original != current:
                    print(f"  {role} 启动计时时基座不同 {original}")
            if (job / "clock.json").is_file() and not (job / "1").exists():
                deadline = jobs.deadline_for(job, role, case)
                print(f"  {role} 已开始计时，尚无模型派发记录，截止 {jobs.utc(deadline)}")
            for n in ("1", "2"):
                path = job / n
                history = job / f"history-{n}"
                if role == "author" and history.is_dir():
                    count = len(list((history / "steps").glob("*.json")))
                    state = "已封存" if (history / "index.json").is_file() else "未封存"
                    print(f"  LayerFS {state}，含起点共 {count} 条记录，{history}")
                if path.exists():
                    status = read(path / "status.json")
                    if n == "1" and (path.parent / "interruption.json").exists():
                        jobs.check_attempt(path.parent, path, role, case)
                        print(f"  {role}/{n} 中断，无有效结论")
                    elif status["state"] in ("starting", "running"):
                        state = {True: "进程存活", False: "原进程已退出", None: "进程状态未知"}[dispatch.active(path)]
                        deadline = jobs.deadline_for(job, role, case)
                        print(f"  {role}/{n} {status['state']} {state}，截止 {jobs.utc(deadline)}")
                    else:
                        result = dispatch.verify(path)
                        print(f"  {role}/{n} {result['state']} {result['model_evidence']} {result['thread_id']}")
                        home = job / f"session-{n}"
                        if result["thread_id"] and (home.exists() or read(job / "clock.json").get("retain_session")):
                            session_file(home / "sessions", result["thread_id"], digest=result.get("session_sha256"))
                            print(f"    会话目录 {home / 'sessions'}")
        if (folder / "decision.json").is_file():
            from .reviews import summary, verify_decision
            decision = verify_decision(folder, case)
            require((folder / "result.md").read_text() == summary(decision), "汇总文本缺失或变动")
            print(f"  {decision['state']}，详见 {folder / 'result.md'}")
        else:
            if (folder / "snapshot.json").exists():
                from .reviews import verify_snapshot
                verify_snapshot(folder, case)
                print(f"  已核对全尺寸快照 {folder / 'snapshot' / RENDER}")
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
    capabilities.configure(commands.add_parser("capability", help="制作能力包和发放核对"))
    batch.configure(commands.add_parser("batch", help="管理本机对照实验批次"))
    experiment.configure(commands.add_parser("experiment", help="单变量预检与跨工单比较"))
    controller.configure(commands.add_parser("controller", help="启动或续接研发主控"))
    layerfs.configure(commands.add_parser("history", help="实验性作者历史"))
    code = commands.add_parser("base", help="查看或冻结当前基座")
    code.add_argument("--freeze", type=Path, help="将代码、测试、示例配置和文档复制到仓外新目录")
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
    new.add_argument("--capability", nargs=2, action="append", metavar=("PACK", "SHA256"),
                     help="只给作者的能力包与核准摘要，可重复")
    new.add_argument("--style", choices=STYLES, action=capabilities.SinglePath,
                     help="只给作者的风格指南，默认不选。gufeng-paper 为古风动画风格（画纸风格）")
    new.add_argument("--review-camera", nargs=2, action="append", metavar=("SCRIPT", "SHA256"),
                     help="从正式场景离线生成审核附图的独立机位脚本及核准摘要")
    new.add_argument("--review-view", action="append", metavar="NAME",
                     help="随匿名主图发放的附图名，例如 left45，可重复")
    new.add_argument("--delivery", type=Path, help="仅给作者的附加交付说明")
    new.add_argument("--engineering-ref", type=int, action="append", metavar="N",
                     help="另给工程审指定参考图，冻结编号从 1 开始，可重复指定不同编号")
    new.add_argument("--size", metavar="宽x高")
    new.add_argument("--max-channel-delta", type=int, help=f"复渲和重建允许的最大单通道差，0 至 255，默认 {DEFAULT_CHANNEL_DELTA}")
    new.add_argument("--codex", help="Codex CLI 的命令名或路径")
    history = new.add_mutually_exclusive_group()
    history.add_argument("--layerfs", type=Path, help="指定 LayerFS 可执行文件，默认使用本机配置或 PATH")
    history.add_argument("--no-layerfs", action="store_true", help="本工单关闭默认启用的 LayerFS 作者历史")
    new.add_argument("--model", help="账号可用的模型标识")
    new.add_argument("--effort", choices=settings.EFFORTS)
    new.add_argument("--author-minutes", type=int)
    new.add_argument("--review-minutes", type=int)
    for key in ("draft", "review", "repair", "status", "reproduce"):
        command = commands.add_parser(key, help=COMMANDS[key])
        command.add_argument("run", type=Path)
        if key in ("review", "reproduce"):
            command.add_argument("version", choices=VERSIONS)
        if key in ("draft", "repair", "review"):
            recovery = command.add_mutually_exclusive_group()
            recovery.add_argument("--recover-interrupted", action="store_true",
                                  help="确认外部临时故障终止了首次调度，在原时限内恢复一次")
            if key != "review":
                recovery.add_argument("--resume-thread", metavar="UUID",
                                      help="仅续接中断收据中指定的作者线程，沿用原时限")
        if key == "reproduce":
            command.add_argument("destination", type=Path, help="独立的全新输出目录")
        if key in ("draft", "repair"):
            command.add_argument("--dry-run", action="store_true", help="只核对新版本的起点和材料，不计时、不派发")
        if key == "draft":
            command.add_argument("--checkpoint", type=Path, action=capabilities.SinglePath,
                                 help="从同一工单的阶段源码与可选交接开始")
        if key == "repair":
            command.add_argument("--from", dest="base_version", required=True, choices=VERSIONS[:-1])
            command.add_argument("--change", type=Path, help="给作者及审核员的公开画面需求变更")
            command.add_argument("--author-note", type=Path, action=capabilities.SinglePath,
                                 help="仅给本轮返修作者的看稿反馈，不改变审核目标")
    args = parser.parse_args()
    if args.cmd == "batch":
        return batch.run(args)
    if args.cmd == "experiment":
        return experiment.run(args)
    if args.cmd == "capability":
        return capabilities.run(args)
    if args.cmd == "history":
        return layerfs.run(args)
    if args.cmd == "controller":
        return controller.run(args)
    if args.cmd == "base":
        print(base.freeze(args.freeze) if args.freeze else base.identity())
        return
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
        require(not args.engineering_ref or len(set(args.engineering_ref)) == len(args.engineering_ref),
                "同一编号只能指定一次 --engineering-ref")
        require(not args.review_camera or len(args.review_camera) == 1, "只能指定一次 --review-camera")
        prepare(args.project, args.run, *settings.resolve(args, pinned=pinned),
                delivery=args.delivery, pinned=pinned, packs=args.capability, style=args.style,
                review_camera=args.review_camera[0] if args.review_camera else None, review_views=args.review_view,
                engineering_ref=args.engineering_ref)
        return
    run = args.run.resolve()
    case = load_case(run)
    if args.cmd == "status":
        return show(run, case)
    if args.cmd == "reproduce":
        return reproduce(run / args.version, case, args.destination.absolute())
    if args.cmd in ("draft", "repair"):
        draft = args.cmd == "draft"
        version = VERSIONS[0] if draft else VERSIONS[VERSIONS.index(args.base_version) + 1]
        options = {"stage": args.checkpoint} if draft else {"change": args.change, "author_note": args.author_note}
        options["resume_thread"] = args.resume_thread
        if args.dry_run:
            return author(run, case, version, recover=args.recover_interrupted, dry_run=True, **options)
        with exclusive(run):
            return author(run, case, version, recover=args.recover_interrupted, **options)
    with exclusive(run):
        from .reviews import review, roles, verify_snapshot
        if args.recover_interrupted:
            version = run / args.version
            verify_snapshot(version, case)
            for role in roles(version):
                folder = version / role
                status = folder / "1/status.json"
                if (status.exists() and read(status)["state"] in ("running", "interrupted")
                        and not (folder / "interruption.json").exists()):
                    jobs.interrupted_review(folder, case, record=True)
        review(run / args.version, case)
