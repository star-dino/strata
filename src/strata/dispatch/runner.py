"""一次派发独占一个仓外证据目录。上层决定是否允许另开一次尝试。"""

import fcntl
import hashlib
import json
import math
import os
import re
import selectors
import signal
import subprocess
import threading
import time
from contextlib import contextmanager, nullcontext, suppress
from datetime import datetime, timezone
from pathlib import Path

from .events import check_request, read_events

FILES = ("request.json", "prompt.txt", "run.events.jsonl", "stderr.log", "process.json", "answer.txt")
READ_SIZE = 65536


def _now():
    return datetime.now(timezone.utc).isoformat()


def _save(path, record):
    tmp = path.with_suffix(".pending")
    with tmp.open("x", encoding="utf-8") as out:
        json.dump(record, out, ensure_ascii=False, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)


def _load(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"缺少独立证据文件 {path}")
    obj = json.loads(path.read_bytes())
    if not isinstance(obj, dict):
        raise ValueError(f"记录格式无效 {path}")
    return obj


def _digest(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"缺少独立证据文件 {path}")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _start_ticks(pid):
    try:
        # /proc/PID/stat 的第 2 列进程名可能包含空格与括号。
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return None if fields[0] == "Z" else int(fields[19])
    except FileNotFoundError:
        return None


def active(evidence: Path) -> bool | None:
    """只核对本机仍活跃的派发。单凭任务不活跃不能认定成功或允许重派。"""
    try:
        status = _load(evidence / "status.json")
        if status["state"] in {"completed", "failed", "interrupted", "timeout"}:
            return False
        if all(type(status.get(k)) is int and status[k] > 0 for k in ("pid", "start_ticks")):
            return _start_ticks(status["pid"]) == status["start_ticks"]
    except (OSError, ValueError, KeyError):
        pass
    return None


@contextmanager
def interruptible():
    """主线程包住整批并发任务，工作线程传入同一个 cancel。"""
    cancel = threading.Event()
    previous = {}
    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                previous[sig] = signal.signal(sig, lambda *_: cancel.set())
        yield cancel
        if cancel.is_set():
            raise KeyboardInterrupt
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _stop(proc):
    # 新会话只包含本次命令。实际派发再由 unshare --pid --fork --kill-child
    # 清理即使另开进程组也仍留在此 PID 命名空间的子进程。
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)


def _released(path):
    try:
        with path.open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        # 有其他 GPU 任务时只报告未确认，不杀其他进程。
        return False


def _pump(proc, data, stdout, stderr, deadline, cancel, receipt, observer, started_ns):
    # 三条流全走匿名管道。盲审子进程从 /proc/self/fd 看不到宿主证据路径。
    pending = memoryview(data)
    drain_until = None
    offset = 0
    with selectors.DefaultSelector() as sel:
        for pipe, dest in ((proc.stdout, stdout), (proc.stderr, stderr), (proc.stdin, None)):
            os.set_blocking(pipe.fileno(), False)
            sel.register(pipe, selectors.EVENT_READ if dest else selectors.EVENT_WRITE, dest)
        while sel.get_map() or proc.poll() is None:
            now = time.monotonic()
            if drain_until is None:
                if cancel.is_set() or now >= deadline:
                    receipt["interrupted"] = cancel.is_set()
                    receipt["timed_out"] = not receipt["interrupted"]
                    _stop(proc)
                    drain_until = now + 3
                elif proc.poll() is not None:
                    # 主进程退出后也不能留下持有 GPU 锁或管道的同组进程。
                    _stop(proc)
                    drain_until = now + 3
            elif now >= drain_until:
                raise OSError("清理后仍有进程或管道未关闭")
            wait = max(0, min(0.1, (drain_until or deadline) - now))
            for key, _ in sel.select(wait):
                try:
                    if key.fileobj is proc.stdin:
                        try:
                            pending = pending[os.write(key.fd, pending[:65536]):]
                        except BrokenPipeError:
                            pending = b""
                        if pending:
                            continue
                    else:
                        chunk = os.read(key.fd, READ_SIZE)
                        if chunk:
                            # 按宿主实际读到的块计时，不改官方字节，也不把历史提交耗时算进本块。
                            if key.data is stdout:
                                elapsed = time.monotonic_ns() - started_ns
                            key.data.write(chunk)
                            key.data.flush()
                            if key.data is stdout:
                                offset += len(chunk)
                                receipt["stdout_arrivals"].append({"end_byte": offset, "elapsed_ns": elapsed})
                            if key.data is stdout and observer is not None:
                                try:
                                    observer(chunk)
                                except Exception as exc:
                                    # Keep draining the official pipes, but never admit another write.
                                    receipt["launch_error"] = f"作者历史记录失败 {exc}"
                                    observer = None
                                    _stop(proc)
                                    drain_until = time.monotonic() + 3
                            continue
                    sel.unregister(key.fileobj)
                    key.fileobj.close()
                except BlockingIOError:
                    continue


def _execute(request, work, data, env, deadline, cancel, lock_path, observer, started_ns):
    receipt = {
        "pid": None, "start_ticks": None, "exit_code": None, "timed_out": False,
        "interrupted": False, "launch_error": "", "gpu_lock_released": None,
        "stdout_arrivals": [],
    }
    proc = None
    with (work / "run.events.jsonl").open("xb") as out, (work / "stderr.log").open("xb") as err:
        try:
            check_request(request["argv"], request["model"], request["effort"])
            if cancel.is_set():
                receipt["interrupted"] = True
            elif time.monotonic() >= deadline:
                receipt["timed_out"] = True
            else:
                proc = subprocess.Popen(
                    request["argv"], cwd=request["cwd"], env=env, start_new_session=True,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                receipt.update(pid=proc.pid, start_ticks=_start_ticks(proc.pid))
                _save(work / "status.json", {**receipt, "state": "running", "ok": False})
                _pump(proc, data, out, err, deadline, cancel, receipt, observer, started_ns)
        except (OSError, ValueError) as exc:
            receipt["launch_error"] = str(exc)
        except KeyboardInterrupt:
            receipt["interrupted"] = True
            cancel.set()
        finally:
            if proc:
                if proc.poll() is None:
                    _stop(proc)
                for pipe in (proc.stdin, proc.stdout, proc.stderr):
                    pipe.close()
                try:
                    receipt["exit_code"] = proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    receipt["launch_error"] = "无法确认子进程已退出"
            if receipt["interrupted"] or receipt["timed_out"] or receipt["launch_error"]:
                receipt["gpu_lock_released"] = _released(lock_path)
    return receipt


_TEMP = re.compile(
    r"\b(?:HTTP(?:/\d+(?:\.\d+)?)?|status(?: code)?)[ \t:=]+(?:502|503|504)\b|"
    r"\b(?:502[ :]+bad gateway|503[ :]+service unavailable|504[ :]+gateway timeout)\b|"
    r"temporarily unavailable|server overloaded|"
    r"connection reset by peer|stream disconnected before completion|temporary failure in name resolution",
    re.I,
)
_PERMANENT = re.compile(
    r"\b(?:400|401|403|404|429)\b|quota|billing|rate limit|usage limit|invalid.schema|"
    r"invalid request|context length|not supported|unauthori[sz]ed|forbidden|"
    r"authentication|permission denied", re.I,
)


def _check_arrivals(rows, size, elapsed_seconds):
    """end_byte 是原始 stdout 的累计字节数。跨块行按最后一个字节归时。"""
    if not isinstance(rows, list):
        raise ValueError("事件接收记录格式无效")
    offset = elapsed = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"end_byte", "elapsed_ns"}:
            raise ValueError("事件接收记录格式无效")
        end, ns = row["end_byte"], row["elapsed_ns"]
        if (type(end) is not int or not 0 < end - offset <= READ_SIZE
                or type(ns) is not int or ns < elapsed):
            raise ValueError("事件接收偏移或时间异常")
        offset, elapsed = end, ns
    # elapsed_seconds 与旧收据一样保留到微秒。
    if offset != size or elapsed > round(elapsed_seconds * 1_000_000_000) + 500:
        raise ValueError("事件接收记录与原始流或派发时长不符")


def _assess(work, *, save_answer=False):
    request = _load(work / "request.json")
    process = _load(work / "process.json")
    if "stdout_arrivals" in process:
        # 仅在 process.json 存一份，由既有文件摘要保护；旧收据不补造时序。
        _check_arrivals(process.pop("stdout_arrivals"), (work / "run.events.jsonl").stat().st_size,
                        process["elapsed_seconds"])
    public, answer = read_events(work / "run.events.jsonl", model=request["model"])
    if save_answer:
        with (work / "answer.txt").open("xb") as f:
            f.write(answer.encode())
    hashes = {name: _digest(work / name) for name in FILES}
    if ((work / "answer.txt").read_bytes() != answer.encode()
            or request["prompt_sha256"] != hashes["prompt.txt"]):
        raise ValueError("提示或终稿与原始证据不一致")
    errors = public["errors"]
    try:
        check_request(request["argv"], request["model"], request["effort"])
    except ValueError as exc:
        errors.append(str(exc))
        public["model_evidence"] = "请求不符"
    if process["launch_error"]:
        errors.append(process["launch_error"])
    if process["exit_code"] != 0:
        errors.append(f"进程退出码 {process['exit_code']}")
    if process["gpu_lock_released"] is False:
        errors.append("尚未确认 GPU 锁已释放")
    state = "failed" if errors else "completed"
    if process["timed_out"]:
        state = "timeout"
        errors.append("派发超时")
    elif process["interrupted"]:
        state = "interrupted"
        errors.append("派发中断")
    # 仅从官方失败事件和 CLI stderr 识别暂态错误，不采信助手或工具文本。
    with (work / "stderr.log").open("rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - 8192))
        message = "\n".join(public["service_errors"] + [f.read().decode(errors="replace")])
    transient = bool(
        state == "failed" and not answer and not process["launch_error"]
        and process["exit_code"] is not None and process["exit_code"] > 0
        and not public["event_counts"].get("turn.completed")
        and public["model_evidence"] in ("仅确认请求参数", "声明一致")
        and _TEMP.search(message) and not _PERMANENT.search(message)
    )
    return {
        **process, **public, "state": state, "ok": state == "completed", "transient": transient,
        "started_at": request["started_at"], "sha256": hashes,
    }


def verify(evidence: Path) -> dict:
    """复算已完成尝试；残缺、被改写或进行中均不当成可复用结果。"""
    if evidence.is_symlink():
        raise ValueError("证据目录不能是符号链接")
    saved = _load(evidence / "status.json")
    if saved.get("state") in ("starting", "running"):
        raise ValueError(f"未收齐进程退出证据 {evidence}")
    try:
        if saved.get("sha256") != {name: _digest(evidence / name) for name in FILES}:
            raise ValueError("派发文件摘要不一致")
        if saved != _assess(evidence):
            raise ValueError("派发结论与原始证据不一致")
    except (KeyError, TypeError) as exc:
        raise ValueError("派发记录字段无效") from exc
    return saved


def run(argv, *, cwd: Path, prompt: str, evidence: Path, timeout: float, model: str, effort: str, env=None,
        cancel=None, lock_path=Path("/tmp/base_gpu.lock"), observer=None, session=None) -> dict:
    """执行一次。独占建目录先于派发，已存在的尝试只能 verify，不能重复收费。"""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("需要正数秒时限")
    started_ns = time.monotonic_ns()
    data = prompt.encode()
    request = {
        "argv": list(map(str, argv)), "cwd": str(cwd.resolve()), "timeout": timeout,
        "model": model, "effort": effort, "started_at": _now(),
        "prompt_sha256": hashlib.sha256(data).hexdigest(),
    }
    with (interruptible() if cancel is None else nullcontext(cancel)) as stop:
        evidence.mkdir(mode=0o700, parents=True, exist_ok=False)
        _save(evidence / "status.json", {"state": "starting", "ok": False})
        _save(evidence / "request.json", request)
        (evidence / "prompt.txt").write_bytes(data)
        deadline = started_ns / 1_000_000_000 + timeout
        receipt = _execute(request, evidence, data, env, deadline, stop, lock_path, observer, started_ns)
        receipt.update(finished_at=_now(), elapsed_seconds=round((time.monotonic_ns() - started_ns) / 1_000_000_000, 6))
        if session is not None:
            # 摘要随进程收据保留。盲审目录随后匿名归档，收据不记录内容。
            from ..isolation import fingerprint
            try:
                receipt["session_sha256"] = fingerprint(session)
            except (OSError, ValueError) as exc:
                receipt["launch_error"] = f"会话留存失败 {exc}"
        _save(evidence / "process.json", receipt)
        status = _assess(evidence, save_answer=True)
        _save(evidence / "status.json", status)
        return status
