"""一次派发的时限、重入和现场核查。"""
import fcntl
import re
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from . import base
from . import capabilities
from . import codex
from . import dispatch
from . import isolation
from . import layerfs
from .dispatch import utc
from .files import manifest, read, require, save, sha

ROLES = ("author", "visual", "engineering", "compare")


def limit(role, case):
    require(role in ROLES, "未知派发角色")
    return case["runtime"]["author_seconds" if role == "author" else "review_seconds"]


def new_job(folder, role, case):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "clock.json"
    if not path.exists():
        record = {"role": role, "started": time.time(), "limit": limit(role, case),
                  "base_sha256": base.identity(), "retain_session": True}
        if role == "author" and folder.parent.name == "v0":
            from .trials import LINK
            link = folder.parent.parent / LINK
            if link.exists() or link.is_symlink():
                record["experiment_sha256"] = read(link)["sha256"]
        if role == "compare" and (folder.parent / "plan.json").is_file():
            record["experiment_sha256"] = sha(folder.parent / "plan.json")
        save(path, record)
    return deadline_for(folder, role, case)


def deadline_for(folder, role, case):
    """查询已有时钟，不创建或重置派发窗口。"""
    record = read(folder / "clock.json")
    require(record["role"] == role and record["limit"] == limit(role, case)
            and 0 < record["started"] <= time.time(), "时限记录异常")
    return record["started"] + record["limit"]


def options(role, case, thread=None):
    schema = None if role == "author" else "/opt/report.json"
    config = case["runtime"]
    return codex.job_options(config["model"], config["effort"], schema=schema, thread=thread)


def interrupted_review(folder, case, *, record=False):
    require(folder.name in ("visual", "compare", "engineering"), "需要审核角色")
    return _interrupted(folder, case, record=record)


def check_unsubmitted(version, case, *, first_only=False):
    """只允许首次中断恢复和未交卷诊断使用，二者共享起点和历史清单。"""
    folder = version / "author"
    require(folder.is_dir() and not folder.is_symlink() and (folder / "1").is_dir(),
            "需要首次派发记录")
    names = {"author", "task.json"}
    if "checkpoint" in read(version / "task.json"):
        names.add("seed")
    require({p.name for p in version.iterdir()} == names, "需要未交卷且无下游记录的作者工单")
    expected = {"clock.json", "1", "probe-1.json"}
    if not first_only and (folder / "2").exists():
        expected.update(("2", "probe-2.json"))
    if (folder / "interruption.json").exists():
        expected.add("interruption.json")
        if first_only and (folder / "session-2").is_dir():
            expected.add("session-2")
    for number in ("1", "2"):
        if number in expected and (folder / f"session-{number}").is_dir():
            expected.add(f"session-{number}")
    if "layerfs" in case["runtime"]:
        for number in ("1", "2"):
            if number in expected:
                history = folder / f"history-{number}"
                require(not history.is_symlink() and read(history / "release.json") == case["runtime"]["layerfs"],
                        "作者历史起点不符")
                expected.add(history.name)
    require({p.name for p in folder.iterdir()} == expected, "派发记录缺失或多余")


def recover_author(folder, case, work, prompt, expected, thread=None):
    """只承接可核验的原工作区。保留作者的草稿，不引入审核材料。"""
    require(folder.name == "author" and not (folder / "probe-2.json").exists(), "无作者恢复机会")
    require((folder / "1/prompt.txt").read_text() == prompt, "中断前作者任务不符")
    require(read(folder / "probe-1.json")["marker"] == "STRATA_ISOLATED " + isolation.digest_files(expected),
            "中断前作者材料不符")
    files = manifest(work)
    marker = "STRATA_ISOLATED " + isolation.digest_files(files)
    capabilities.verify_retry(case, {"marker": marker, "retry_files": files})
    if thread is not None:
        clock = read(folder / "clock.json")
        require(clock["base_sha256"] == base.identity() and not clock.get("experiment_sha256"),
                "同线程续接需要原基座，不能改变已登记对照的会话安排")
        if "layerfs" in case["runtime"]:
            history = folder / "history-1"
            receipt = dispatch.verify(folder / "1")
            current = {k: files[k] for k in layerfs.scan(work)}
            require(current == layerfs.confirmed_files(history, folder / "1", receipt, case["runtime"]["layerfs"]),
                    "中断现场与最后一次已确认的历史不符")
    if (folder / "interruption.json").exists():
        # 前次可能在登记后、实派发前失败。不得变更恢复方式或改写已留证据。
        receipt = check_attempt(folder, folder / "1", "author", case)
        require(receipt.get("resume_thread") == thread, "请沿用已确认的恢复方式和线程")
        _check_resume_marker(folder, {"marker": marker})
        return receipt
    return _interrupted(folder, case, record=True, retry_marker=marker, thread=thread)


def _recover_blind_session(folder, argv, thread):
    """外层被强杀时只从本次匿名暂存复制一个文件。原件留在原处。"""
    source = Path(next(a.split("=", 1)[1] for a in argv if a.startswith("STRATA_SESSION=")))
    info = source.stat()
    require(info.st_uid == 0 and [info.st_dev, info.st_ino] == read(folder / "probe-1.json").get("stage"),
            "盲审会话暂存身份不符")
    isolation.session_file(source, thread)
    from .files import staging
    home = folder / "session-1"
    require(home.resolve() == home and home.is_dir() and not home.stat().st_mode & 0o077, "会话目录不独立")
    with staging(home / "sessions") as target:
        isolation.copy_session(source, target, thread, isolation.fingerprint(source))


def _history_anchor(folder, case):
    """只固定已落盘步骤。中断本身不证明有完整的封存历史。"""
    history = folder / "history-1"
    require(history.resolve() == history and read(history / "release.json") == case["runtime"]["layerfs"],
            "中断时的历史配置不符")
    index = history / "index.json"
    return {"steps": isolation.fingerprint(history / "steps"), "index": sha(index) if index.exists() else None}


def _interrupted(folder, case, *, record=False, retry_marker=None, thread=None):
    """只在明确确认外部中断后记录旁证。保留断流现场，不补造进程退出码。"""
    attempt = folder / "1"
    status = read(attempt / "status.json")
    terminal = status["state"] == "interrupted"
    names = {"status.json", "request.json", "prompt.txt", "stderr.log", "run.events.jsonl"}
    if terminal:
        status = dispatch.verify(attempt)
        names.update(("process.json", "answer.txt"))
    require(folder.name in ROLES and status["ok"] is False and not status.get("launch_error")
            and status.get("start_ticks") and dispatch.active(attempt) is False
            and (terminal and type(status["exit_code"]) is int and status["gpu_lock_released"] is True
                 or status["state"] == "running" and status["exit_code"] is None
                 and not status.get("timed_out") and not status.get("interrupted")),
            "不能确认首轮进程已退出")
    files = manifest(attempt)
    require(set(files) == names, "首轮存在意外文件或缺少原始证据")
    request = read(attempt / "request.json")
    require(files["prompt.txt"] == request["prompt_sha256"], "原工单已变动")
    stream = attempt / "run.events.jsonl"
    info, answer = dispatch.read_events(stream, model=case["runtime"]["model"], open_turn=True)
    counts = info["event_counts"]
    require(not answer and not info["errors"] and set(counts) <= {
        "thread.started", "turn.started", "item.started", "item.completed", "item.updated"
    }, "非单纯中断，禁止恢复")
    deadline = deadline_for(folder, folder.name, case)
    start = datetime.fromisoformat(request["started_at"]).timestamp()
    require(deadline - limit(folder.name, case) <= start < deadline, "派发时间异常")
    path = folder / "interruption.json"
    if record:
        require(not (folder / "2").exists() and time.time() < deadline, "无恢复窗口")
        retained = _verify_request(folder, attempt, folder.name, case, request["started_at"])
        if thread is not None:
            require(folder.name == "author" and retained and terminal and thread == info["thread_id"]
                    and status.get("session_sha256"), "仅可续接有完整中断收据的原作者线程")
        with isolation.lock_path(case["runtime"]).open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            anchors = {}
            if folder.name == "author" and "layerfs" in case["runtime"]:
                anchors["history"] = _history_anchor(folder, case)
            if retained:
                sessions = folder / "session-1/sessions"
                if folder.name in ("visual", "compare") and not sessions.exists():
                    _recover_blind_session(folder, request["argv"], info["thread_id"])
                digest = status.get("session_sha256") or isolation.fingerprint(sessions)
                isolation.session_file(sessions, info["thread_id"], digest=digest)
                anchors["session_sha256"] = digest
            save(path, {**anchors, "state": "interrupted", "child_exit_code": status["exit_code"],
                        "checked_at": time.time(), **({"resume_thread": thread} if thread else {}),
                        "gpu_lock_released": True, "thread_id": info["thread_id"], "files": files,
                        **({"retry_marker": retry_marker} if retry_marker else {})})
    evidence = read(path)
    if folder.name == "author":
        require(bool(evidence.get("retry_marker")), "缺少作者恢复工作区记录")
    if "history" in evidence:
        require(evidence["history"] == _history_anchor(folder, case), "中断历史摘要不符")
    resume = evidence.get("resume_thread")
    if resume is not None:
        require(terminal and folder.name == "author" and resume == info["thread_id"]
                and status.get("session_sha256") == evidence["session_sha256"]
                and ("layerfs" not in case["runtime"] or "history" in evidence), "中断线程不符")
    require(evidence["state"] == "interrupted" and evidence["child_exit_code"] == status["exit_code"]
            and start <= evidence["checked_at"] < deadline and evidence["checked_at"] <= time.time()
            and evidence["files"] == files and evidence["gpu_lock_released"] is True
            and evidence["thread_id"] == info["thread_id"], "首轮中断证据不一致")
    if terminal:
        return {**status, "checked_at": evidence["checked_at"], "resume_thread": resume, "transient": True}
    return {"ok": False, "state": "interrupted", "errors": ["外层中断，子进程退出码未知"],
            "thread_id": info["thread_id"], "transient": True, "started_at": request["started_at"],
            "session_sha256": evidence.get("session_sha256"), "checked_at": evidence["checked_at"]}


def check_attempt(folder, attempt, role, case, *, archive=None):
    if attempt.name == "1" and (folder / "interruption.json").exists():
        receipt = _interrupted(folder, case)
    else:
        receipt = dispatch.verify(attempt)
    retained = _verify_request(folder, attempt, role, case, receipt["started_at"], archive=archive)
    if retained and receipt["thread_id"]:
        isolation.session_file(folder / f"session-{attempt.name}/sessions", receipt["thread_id"],
                               digest=receipt.get("session_sha256"))
    if role == "author" and "layerfs" in case["runtime"] and receipt["state"] != "interrupted":
        history = folder / f"history-{attempt.name}"
        receipt["history"] = layerfs.verify(history, attempt, receipt, case["runtime"]["layerfs"])
    return receipt


def _verify_request(folder, attempt, role, case, started_at, *, archive=None):
    request = read(attempt / "request.json")
    argv = request["argv"]
    resume = None
    if attempt.name == "2" and (folder / "interruption.json").exists():
        resume = read(folder / "interruption.json").get("resume_thread")
        if resume:
            require(role == "author" and read(folder / "probe-2.json").get("harness_sha256")
                    == read(folder / "probe-1.json")["harness_sha256"], "续接执行端不符")
    flags = options(role, case, resume)
    clock = read(folder / "clock.json")
    require(clock["role"] == role == folder.name, "派发角色不符")
    require("retain_session" not in clock or type(clock["retain_session"]) is bool, "会话留存标记无效")
    mounts = [a for a in argv if a.startswith("STRATA_SESSION=")]
    if not clock.get("retain_session") and not mounts:
        # 只兼容旧的临时会话收据。新派发始终使用独立持久目录。
        flags.insert(flags.index("--skip-git-repo-check"), "--ephemeral")
    else:
        require(len(mounts) == 1 and [a for a in argv if a.startswith("STRATA_RESUME=")] ==
                (["STRATA_RESUME=1"] if resume else []), "缺少本次独立会话挂载或续接设置不符")
        mount = Path(mounts[0].partition("=")[2])
        expected_session = folder / f"session-{attempt.name}/sessions"
        if role in ("visual", "compare"):
            require(mount.parent == Path("/tmp") and mount.name.startswith("strata-"), "盲审会话未匿名")
        else:
            require(mount == expected_session, "会话挂载路径不符")
    work = folder.parent.parent / "work" / folder.parent.name if role == "author" else folder / "package"
    root = isolation.ROOT
    if archive is not None:
        # 仅供历史回查。冻结副本的完整摘要须与派发时钟一致，绝不执行副本中的代码。
        require(archive == archive.resolve() and archive.is_dir(), "冻结副本路径无效")
        names = base.archive_runtime(archive)
        require(isolation.digest_files(base.checksums(archive, names)) == clock["base_sha256"],
                "历史基座与派发记录不符")
        root = archive / "src/strata"
    prefix = [*isolation.NAMESPACE, "bash", str(root / "sandbox.sh"), str(work), role]
    # 角色后固定为 Blender、CLI、Python、包、uv 和登录文件六个挂载参数。
    end = len(argv) - len(flags) - 6
    require(request["model"] == case["runtime"]["model"] and request["effort"] == case["runtime"]["effort"]
            and argv[-len(flags):] == flags and argv[end-len(prefix):end] == prefix
            and request["cwd"] == "/", "派发参数、角色或挂载路径不符")
    if role == "author" and "layerfs" in case["runtime"]:
        history = folder / f"history-{attempt.name}"
        require(f"STRATA_GATE={history / 'gate'}" in argv[:end-len(prefix)], "作者缺少历史钩子")
    observed = read(folder / f"probe-{attempt.name}.json")
    expected = [arg.removeprefix("STRATA_EXPECTED=") for arg in argv if arg.startswith("STRATA_EXPECTED=")]
    # 旧版只传摘要，且两次作者挂载必须相同。新版同时传前缀，重试另存完整文件清单。
    marker = observed["marker"]
    legacy = expected == [marker.removeprefix("STRATA_ISOLATED ")]
    require(not expected or expected == [marker] or legacy, "预期挂载与探针不符")
    if attempt.name == "2":
        if role != "author" or legacy:
            require(marker == read(folder / "probe-1.json")["marker"], "重试材料与首次不符")
        if role == "author" and (case.get("capabilities") or "retry_files" in observed or expected and not legacy):
            capabilities.verify_retry(case, observed)
    require(observed["marker"] in (attempt / "stderr.log").read_text(errors="replace").splitlines(),
            "实派发文件与预检不一致")
    start = datetime.fromisoformat(started_at).timestamp()
    require(type(request.get("timeout")) in (float, int) and request["timeout"] > 0
            and clock["limit"] == limit(role, case) and clock["started"] <= start
            and start + request["timeout"] <= clock["started"] + limit(role, case) + 0.25, "不在本轮时限内")
    return bool(mounts)


def checked_attempts(folder, role, case, *, archive=None):
    """核对每次派发和重试关系。仅供本地复核，生产流程用 result 要求成功。"""
    first = folder / "1"
    receipt = check_attempt(folder, first, role, case, archive=archive)
    attempt = first
    if (folder / "2").exists():
        require(receipt["transient"], "缺少临时故障依据")
        prior = receipt
        attempt = folder / "2"
        receipt = check_attempt(folder, attempt, role, case, archive=archive)
        if prior.get("resume_thread"):
            if (receipt["state"] == "failed" and not receipt["thread_id"]
                    and (attempt / "run.events.jsonl").stat().st_size == 0):
                # CLI 可能在解析恢复参数时退出。只登记失败，不给空事件流补造线程。
                require(receipt.get("session_sha256") == prior["session_sha256"], "启动失败但会话已有变动")
                isolation.session_file(folder / "session-2/sessions", prior["thread_id"],
                                       digest=prior["session_sha256"])
            else:
                require(receipt["thread_id"] == prior["thread_id"], "续接返回了其他线程")
        else:
            require(not prior["thread_id"] or prior["thread_id"] != receipt["thread_id"], "重试复用了首轮会话")
        require(sha(first / "prompt.txt") == sha(attempt / "prompt.txt"), "重试工单已变动")
        if prior["state"] == "interrupted":
            # 旧工单没有会话摘要。新收据不能通过删除首试摘要退回旧核验规则。
            if "session_sha256" in receipt and read(folder / "clock.json").get("retain_session"):
                require(prior.get("session_sha256"), "中断会话摘要缺失")
            require(prior["checked_at"] <= datetime.fromisoformat(receipt["started_at"]).timestamp(),
                    "恢复先于中断确认")
            if role == "author":
                _check_resume_marker(folder, read(folder / "probe-2.json"))
    return receipt, attempt


def thread_ids(folder):
    """仅在 checked_attempts 通过后调用。已核验的同一线程续接只计一次。"""
    path = folder / "interruption.json"
    first = read(path if path.exists() else folder / "1/status.json")
    threads = [first.get("thread_id")]
    if (folder / "2").exists() and not first.get("resume_thread"):
        threads.append(read(folder / "2/status.json").get("thread_id"))
    return [value for value in threads if value]


def result(folder, role, case):
    receipt, attempt = checked_attempts(folder, role, case)
    require(receipt["ok"], f"{role} 未完成，见 {attempt}，{receipt['errors']}")
    return receipt, attempt


def _check_resume_marker(folder, probe):
    require(read(folder / "interruption.json")["retry_marker"] == probe["marker"],
            "恢复工作区与中断确认时不符")


def quota_blocked(jobs):
    """只采信已封存的服务失败事件，无法据此推断余额和恢复时间。"""
    for job in jobs:
        for number in ("1", "2"):
            receipt = job / number / "status.json"
            if receipt.exists() and read(receipt)["state"] == "failed":
                status = dispatch.verify(job / number)
                if any(re.search(r"\b429\b|quota|(?:usage|rate)[ _-]limit", s, re.I)
                       for s in status["service_errors"]):
                    return True
    return False


def _guard_trial(folder, role, case, prompt, deadline, probe):
    from . import briefs, trials

    parent = folder.parent
    if role == "compare":
        # 跨工单比较的目录由主持端指定，普通返修比较没有实验计划。
        planned = read(folder / "clock.json").get("experiment_sha256")
        if planned or (parent / "plan.json").exists():
            require(not planned or planned == sha(parent / "plan.json"), "比较预案已变动")
            _, _, cases = trials.load(parent, live=True, probe=probe)
            require(cases["baseline"] == case, "比较工单与预案不符")
    elif parent.name == "v0":
        task = read(parent / "task.json")
        planned = trials.guard(parent.parent, case, task, probe=probe)
        require(planned == read(parent / "author/clock.json").get("experiment_sha256")
                and (role != "author" or prompt == briefs.author_prompt(case, task, utc(deadline))),
                "派发前预案或任务已变动")


def launch(folder, role, work, case, prompt, deadline, cancel=None, *, expected, resume_thread=None, peers=()):
    """相同目录只复核，不重新消费。临时故障最多在同一截止时间前再试一次。"""
    blender = Path(case["blender"])
    digest = isolation.digest_files(expected)
    require(not (folder / "2").exists() or (folder / "1").exists(), "尝试记录断号，拒绝重发")
    for number in ("1", "2"):
        attempt = folder / number
        if not attempt.exists():
            record = folder / f"probe-{number}.json"
            require(not record.exists(), "已有派发准备记录但缺少收据，拒绝重发")
            require(0 < deadline - time.time() <= limit(role, case), f"{role} 已到时限或时钟异常")
            require(sha(blender / "blender") == case["blender_sha256"], "Blender 可执行文件已变动")
            probe = isolation.probe(work, role, blender, case["runtime"])
            if role != "author" or number == "1":
                require(probe["marker"] == "STRATA_ISOLATED " + digest,
                        "实际挂载与授权清单不符")
            if role != "author" and number == "2":
                require(probe["marker"] == read(folder / "probe-1.json")["marker"],
                        "补审必须沿用首审材料")
            if role == "author" and number == "2":
                probe["retry_files"] = manifest(work)
                capabilities.verify_retry(case, probe)
                if (folder / "interruption.json").exists():
                    _check_resume_marker(folder, probe)
                    require(receipt.get("resume_thread") == resume_thread, "须明确选择原中断线程")
                    if resume_thread:
                        require(probe.get("harness_sha256") and probe["harness_sha256"] ==
                                read(folder / "probe-1.json")["harness_sha256"], "续接执行端不符")
                else:
                    require({k: v for k, v in probe["retry_files"].items()
                             if not k.startswith("studies/")} == expected,
                            "临时故障后作者交接或工作文件已变动，停止自动重试")
            _guard_trial(folder, role, case, prompt, deadline, probe)
            config = case["runtime"].get("layerfs") if role == "author" else None
            # 同一条错误可同时含断流与限流提示。保留旧收据的暂态判定，重试前也检查本角色。
            require(not quota_blocked((folder, *peers)), "已遇到限流或额度不足，暂停派发")
            history = folder / f"history-{number}"
            home = folder / f"session-{number}"
            reuse = resume_thread and home.is_dir() and number == "2"
            with nullcontext(home / "sessions") if reuse else isolation.session_directory(home, role) as session:
                if role in ("visual", "compare"):
                    probe["stage"] = [session.stat().st_dev, session.stat().st_ino]
                if resume_thread:
                    require(role == "author" and number == "2" and receipt.get("resume_thread") == resume_thread,
                            "续接缺少首轮中断证据")
                    if reuse:
                        isolation.session_file(session, resume_thread, digest=receipt["session_sha256"])
                    else:
                        isolation.copy_session(folder / "session-1/sessions", session, resume_thread,
                                               receipt["session_sha256"])
                argv = isolation.command(work, role, blender, options(role, case, resume_thread), case["runtime"],
                                         session=session, expected_marker=probe["marker"],
                                         **({"gate": history / "gate"} if config else {}))
                with layerfs.capture(history, config, work) if config else nullcontext() as recorder:
                    remaining = deadline - time.time()
                    require(0 < remaining <= limit(role, case), "实派发超出指定时限")
                    save(record, probe)
                    print(f"{role} 第 {number} 次，截止 {utc(deadline)}，证据 {attempt}", flush=True)
                    receipt = dispatch.run(argv, cwd=Path("/"), prompt=prompt, evidence=attempt,
                                           timeout=remaining, cancel=cancel, session=session,
                                           model=case["runtime"]["model"],
                                           effort=case["runtime"]["effort"],
                                           lock_path=isolation.lock_path(case["runtime"]),
                                           observer=recorder.feed if recorder else None)
                    if recorder:
                        require(not receipt["launch_error"], receipt["launch_error"])
            if recorder:
                layerfs.seal(history, attempt, receipt)
        receipt = check_attempt(folder, attempt, role, case)
        require((attempt / "prompt.txt").read_text() == prompt, "该版已有其他任务，拒绝重复派发")
        if receipt["ok"] or not receipt["transient"] or (cancel and cancel.is_set()):
            break
    return result(folder, role, case)
