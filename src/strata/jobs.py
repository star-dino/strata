"""一次派发的时限、重入和现场核查。"""
import fcntl
import time
from datetime import datetime, timezone
from pathlib import Path

from . import dispatch
from . import isolation
from .casefiles import manifest, read, require, save, sha

ROLES = ("author", "visual", "engineering", "compare")


def limit(role, case):
    require(role in ROLES, "未知派发角色")
    return case["runtime"]["author_seconds" if role == "author" else "review_seconds"]


def new_job(folder, role, case):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "clock.json"
    if not path.exists():
        save(path, {"role": role, "started": time.time(), "limit": limit(role, case), "retain_session": True})
    return deadline_for(folder, role, case)


def deadline_for(folder, role, case):
    """查询已有时钟，不创建或重置派发窗口。"""
    record = read(folder / "clock.json")
    require(record["role"] == role and record["limit"] == limit(role, case)
            and 0 < record["started"] <= time.time(), "时限记录异常")
    return record["started"] + record["limit"]


def utc(deadline):
    return datetime.fromtimestamp(deadline, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def options(role, case):
    schema = [] if role == "author" else ["--output-schema", "/opt/report.json"]
    config = case["runtime"]
    effort = config["effort"]
    return [*isolation.CODEX, "-m", config["model"], "-c", f'model_reasoning_effort="{effort}"', *schema, "-"]


def interrupted_review(folder, case, *, record=False):
    """只在明确确认外部中断后记录旁证。保留断流现场，不补造进程退出码。"""
    attempt = folder / "1"
    status = read(attempt / "status.json")
    require(folder.name in ("visual", "compare", "engineering") and status["state"] == "running"
            and status["ok"] is False and status["exit_code"] is None
            and status.get("start_ticks") and dispatch.active(attempt) is False,
            "不能确认首审进程已退出")
    files = manifest(attempt)
    require(set(files) == {"status.json", "request.json", "prompt.txt", "stderr.log", "run.events.jsonl"},
            "首审存在终态文件或缺少原始证据")
    request = read(attempt / "request.json")
    require(files["prompt.txt"] == request["prompt_sha256"], "原审工单已变动")
    stream = attempt / "run.events.jsonl"
    info, answer = dispatch.read_events(stream, model=case["runtime"]["model"], open_turn=True)
    counts = info["event_counts"]
    require(not answer and not info["errors"] and set(counts) <= {
        "thread.started", "turn.started", "item.started", "item.completed", "item.updated"
    }, "非单纯中断，禁止补审")
    deadline = deadline_for(folder, folder.name, case)
    start = datetime.fromisoformat(request["started_at"]).timestamp()
    require(deadline - limit(folder.name, case) <= start < deadline, "派发时间异常")
    path = folder / "interruption.json"
    if record:
        require(not (folder / "2").exists() and time.time() < deadline, "无补审窗口")
        with isolation.lock_path(case["runtime"]).open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            save(path, {"state": "interrupted", "child_exit_code": None, "checked_at": time.time(),
                        "gpu_lock_released": True, "thread_id": info["thread_id"], "files": files})
    evidence = read(path)
    require(evidence["state"] == "interrupted" and evidence["child_exit_code"] is None
            and start <= evidence["checked_at"] < deadline and evidence["checked_at"] <= time.time()
            and evidence["files"] == files and evidence["gpu_lock_released"] is True
            and evidence["thread_id"] == info["thread_id"], "首审中断证据不一致")
    return {"ok": False, "state": "interrupted", "errors": ["外层中断，子进程退出码未知"],
            "thread_id": info["thread_id"], "transient": True, "started_at": request["started_at"],
            "checked_at": evidence["checked_at"]}


def check_attempt(folder, attempt, role, case):
    if attempt.name == "1" and (folder / "interruption.json").exists():
        receipt = interrupted_review(folder, case)
    else:
        receipt = dispatch.verify(attempt)
    request = read(attempt / "request.json")
    argv = request["argv"]
    flags = options(role, case)
    clock = read(folder / "clock.json")
    require(clock["role"] == role == folder.name, "派发角色不符")
    mounts = [a for a in argv if a.startswith("STRATA_SESSION=")]
    if not clock.get("retain_session") and not mounts:
        # 只兼容旧的临时会话收据。新派发始终使用独立持久目录。
        flags.insert(flags.index("--skip-git-repo-check"), "--ephemeral")
    else:
        require(len(mounts) == 1, "缺少本次独立会话挂载")
        mount = Path(mounts[0].partition("=")[2])
        expected_session = folder / f"session-{attempt.name}/sessions"
        if role in ("visual", "compare"):
            require(mount.parent == Path("/tmp") and mount.name.startswith("strata-"), "盲审会话未匿名")
        else:
            require(mount == expected_session, "会话挂载路径不符")
        if receipt["thread_id"]:
            isolation.session_file(expected_session, receipt["thread_id"])
    work = folder.parent.parent / "work" / folder.parent.name if role == "author" else folder / "package"
    prefix = [*isolation.NAMESPACE, "bash", str(isolation.ROOT / "sandbox.sh"), str(work), role]
    # 角色后固定为 Blender、CLI、Python、包、uv 和登录文件六个挂载参数。
    end = len(argv) - len(flags) - 6
    require(request["model"] == case["runtime"]["model"] and request["effort"] == case["runtime"]["effort"]
            and argv[-len(flags):] == flags and argv[end-len(prefix):end] == prefix
            and request["cwd"] == "/", "派发参数、角色或挂载路径不符")
    observed = read(folder / f"probe-{attempt.name}.json")
    require(observed["marker"] in (attempt / "stderr.log").read_text(errors="replace").splitlines(),
            "实派发文件与预检不一致")
    start = datetime.fromisoformat(receipt["started_at"]).timestamp()
    require(clock["limit"] == limit(role, case) and clock["started"] <= start
            and start + request["timeout"] <= clock["started"] + limit(role, case) + 0.25, "不在本轮时限内")
    return receipt


def result(folder, role, case):
    first = folder / "1"
    receipt = check_attempt(folder, first, role, case)
    attempt = first
    if (folder / "2").exists():
        require(receipt["transient"], "缺少临时故障依据")
        prior = receipt
        attempt = folder / "2"
        receipt = check_attempt(folder, attempt, role, case)
        require(not prior["thread_id"] or prior["thread_id"] != receipt["thread_id"], "重试复用了首轮会话")
        require(sha(first / "prompt.txt") == sha(attempt / "prompt.txt"), "重试工单已变动")
        if prior["state"] == "interrupted":
            require(prior["checked_at"] <= datetime.fromisoformat(receipt["started_at"]).timestamp()
                    and read(folder / "probe-1.json")["marker"] == read(folder / "probe-2.json")["marker"],
                    "补审先于中断确认或没有沿用原包")
    require(receipt["ok"], f"{role} 未完成，见 {attempt}，{receipt['errors']}")
    return receipt, attempt


def launch(folder, role, work, case, prompt, deadline, cancel=None):
    """相同目录只复核，不重新消费。临时故障最多在同一截止时间前再试一次。"""
    blender = Path(case["blender"])
    require(not (folder / "2").exists() or (folder / "1").exists(), "尝试记录断号，拒绝重发")
    for number in ("1", "2"):
        attempt = folder / number
        if not attempt.exists():
            record = folder / f"probe-{number}.json"
            require(not record.exists(), "已有派发准备记录但缺少收据，拒绝重发")
            require(0 < deadline - time.time() <= limit(role, case), f"{role} 已到时限或时钟异常")
            require(sha(blender / "blender") == case["blender_sha256"], "Blender 可执行文件已变动")
            probe = isolation.probe(work, role, blender, case["runtime"])
            with isolation.session_directory(folder / f"session-{number}", role) as session:
                argv = isolation.command(work, role, blender, options(role, case), case["runtime"], session=session)
                remaining = deadline - time.time()
                require(0 < remaining <= limit(role, case), "实派发超出指定时限")
                save(record, probe)
                print(f"{role} 第 {number} 次，截止 {utc(deadline)}，证据 {attempt}", flush=True)
                dispatch.run(argv, cwd=Path("/"), prompt=prompt, evidence=attempt, timeout=remaining, cancel=cancel,
                             model=case["runtime"]["model"], effort=case["runtime"]["effort"],
                             lock_path=isolation.lock_path(case["runtime"]))
        receipt = check_attempt(folder, attempt, role, case)
        require((attempt / "prompt.txt").read_text() == prompt, "该版已有其他任务，拒绝重复派发")
        if receipt["ok"] or not receipt["transient"] or (cancel and cancel.is_set()):
            break
    return result(folder, role, case)
