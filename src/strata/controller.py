"""工作流外层的持久研发主控。每轮独立记录，同一目录只续接自己的主线程。"""
import fcntl
from pathlib import Path
import re
import time
from uuid import UUID

from . import dispatch, isolation, settings
from .casefiles import read, require
from .jobs import utc

INSTRUCTIONS = """You are the persistent research lead. Use subagents for independent work that can proceed in parallel. Give each a distinct scope, then check and integrate the results yourself. Keep tightly coupled work local.
Use prior findings in /work, check existing evidence before requesting new dispatches, keep proposed controlled experiments strictly single-variable (noting any expected reproducibility tolerance), and record decisions and unresolved questions in /work/HANDOFF.md. Honor pauses and stop at the deadline. Use the separate isolated workflow for blind reviews. Never treat a subagent as a blind reviewer."""


def configure(parser):
    parser.add_argument("directory", type=Path, help="仓外主控目录，工作材料放在 work/ 下")
    parser.add_argument("--task", required=True, type=Path, help="本轮任务文本")
    parser.add_argument("--model", required=True, help="本机可用的 Codex 模型")
    parser.add_argument("--effort", choices=settings.EFFORTS, default="high")
    parser.add_argument("--minutes", type=int, default=20, help="本轮总时限，默认 20 分钟")
    parser.add_argument("--blender", default="blender", help="Blender 可执行文件")
    parser.add_argument("--resume", action="store_true", help="只续接这个主控目录的主线程")
    parser.add_argument("--dry-run", action="store_true", help="只显示角色、命令和提示，不派发")


def options(model, effort, thread=None):
    # --subagents is a fresh-thread flag. Resume inherits the original choice.
    args = ["/opt/cli/bin/codex", "exec", "--json", "--ignore-user-config",
            "--skip-git-repo-check", "--disable", "plugins", "--disable", "memories",
            "-s", "danger-full-access", "-m", model, "-c", f'model_reasoning_effort="{effort}"']
    return [*args, *(["resume", thread] if thread else ["--subagents"]), "-"]


def previous(root):
    turns = root / "turns"
    require(turns.is_dir() and not turns.is_symlink(), "没有可续接的主控记录")
    entries = sorted(turns.iterdir())
    require(entries and all(p.name == f"{i:06d}" for i, p in enumerate(entries, 1)),
            "主控轮次缺失或不连续")
    thread = None
    for entry in entries:
        receipt = dispatch.verify(entry)
        request = read(entry / "request.json")
        flags = options(request["model"], request["effort"], thread)
        argv = request["argv"]
        sandbox = argv.index(str(isolation.ROOT / "sandbox.sh"))
        require(argv[-len(flags):] == flags
                and argv[sandbox+1:sandbox+3] == [str(root / "work"), "controller"],
                "只能续接由主控入口创建的线程")
        current = str(UUID(receipt["thread_id"]))
        require(thread is None or current == thread, "主控线程不一致")
        thread = current
    require(any((root / "session/sessions").rglob(f"*{thread}*.jsonl")), "找不到对应的主控会话文件")
    return thread, len(entries) + 1


def run(args):
    root = args.directory.resolve()
    require(not root.is_relative_to(isolation.REPO)
            and not any((p / "case.json").is_file() for p in (root, *root.parents)),
            "请使用仓库和制作工单以外的独立主控目录")
    require(args.minutes > 0, "主控时限需要正数分钟")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", args.model)
            and not args.model.startswith("sk-"), "模型标识无效")
    task = args.task.read_text().strip()
    require(task, "主控任务不能为空")
    deadline = time.time() + args.minutes * 60
    prompt = f"{INSTRUCTIONS}\nDeadline: {utc(deadline)}\n\n{task}\n"
    if args.dry_run:
        thread = previous(root)[0] if args.resume else None
        print(*options(args.model, args.effort, thread))
        print(prompt)
        return

    blender = isolation.binary(args.blender)
    require(blender.name == "blender" and blender.is_file(), "请指定 Linux Blender 可执行文件")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".controller.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        work = root / "work"
        require(not work.is_symlink(), "主控工作目录不可为链接")
        if args.resume:
            thread, number = previous(root)
        else:
            thread, number = None, 1
            require(not (root / "turns").exists(), "主控已存在，请明确指定 --resume")
            work.mkdir(mode=0o700, exist_ok=True)
            (root / "session").mkdir(mode=0o700)
        probe = isolation.probe(work, "controller", blender.parent, login=False)
        flags = options(args.model, args.effort, thread)
        cmd = isolation.command(work, "controller", blender.parent, flags,
                                expected_marker=probe["marker"])
        evidence = root / "turns" / f"{number:06d}"
        result = dispatch.run(cmd, cwd=Path("/"), prompt=prompt, evidence=evidence,
                              model=args.model, effort=args.effort, timeout=deadline - time.time())
        require(result["ok"], f"主控未正常完成，请检查 {evidence / 'status.json'}")
        require(thread is None or result["thread_id"] == thread, "续接返回了其他线程")
        require(any((root / "session/sessions").rglob(f"*{UUID(result['thread_id'])}*.jsonl")),
                "主控未留下可续接的会话文件")
        require(probe["marker"] in (evidence / "stderr.log").read_text(errors="replace").splitlines(),
                "主控工作材料与预检不一致")
        print(f"主控 {result['thread_id']} 完成，记录见 {evidence}")
