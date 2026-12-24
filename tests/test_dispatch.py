"""离线仿真 CLI 进程，不进行模型调用。"""

import concurrent.futures
import hashlib
import json
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from strata import dispatch

FLAGS = ["codex", "exec", "--json", "-m", "test-model",
         "-c", 'model_reasoning_effort="xhigh"', "-"]


def events(*middle, model=None, phase="final_answer"):
    start = {"type": "thread.started", "thread_id": "会话"}
    if model:
        start["model"] = model
    items = [
        start, {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message",
         "text": "模型 other", "phase": "commentary"}},
        *middle,
        {"type": "item.completed", "item": {"type": "agent_message",
         "text": "结果\n未改写", "phase": phase}},
        {"type": "turn.completed", "usage": {"input_tokens": 100}},
    ]
    return b"".join((json.dumps(x, ensure_ascii=False) + "\r\n").encode() for x in items)


def fake(raw, *, stderr=b"", code=0):
    return [sys.executable, "-B", "-c", f"""
import sys
sys.stderr.buffer.write({stderr!r})
sys.stderr.flush()
sys.stdout.buffer.write({raw!r})
sys.exit({code})
""", *FLAGS]


class DispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="仓外 调度 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.work = self.root / "工作包"
        self.work.mkdir()
        self.evidence = self.root / "证据 1"

    def execute(self, argv, name=None, *, timeout=3, **extra):
        evidence = self.root / name if name else self.evidence
        status = dispatch.run(argv, cwd=self.work, model="test-model", effort="xhigh", prompt="请求\n", timeout=timeout,
                              evidence=evidence, **extra)
        self.assertEqual(status, dispatch.verify(evidence))
        return status

    def test_raw_events_and_final_only(self):
        raw = events({"type": "item.completed", "item": {"type": "command_execution",
                     "model": "other", "aggregated_output": "model rerouted: a -> b"}})
        stderr = b"\xff\r\n" * 3000
        status = self.execute(fake(raw, stderr=stderr))
        self.assertTrue(status["ok"], status)
        self.assertEqual(status["model_evidence"], "仅确认请求参数")
        self.assertEqual(status["usage"]["input_tokens"], 100)
        self.assertFalse(dispatch.active(self.evidence))
        for name, content in (
            ("run.events.jsonl", raw), ("stderr.log", stderr),
            ("answer.txt", "结果\n未改写".encode()), ("prompt.txt", "请求\n".encode()),
        ):
            self.assertEqual((self.evidence / name).read_bytes(), content)
        self.assertEqual(list(self.work.iterdir()), [])
        with self.assertRaises(FileExistsError):
            self.execute(fake(events(model="other")))
        self.assertEqual(status, dispatch.verify(self.evidence))

    def test_failed_history_preserves_raw_stream(self):
        def observer(data):
            raise OSError("cannot commit")

        raw = events()
        status = self.execute(fake(raw), observer=observer)
        self.assertFalse(status["ok"])
        self.assertFalse(status["transient"])
        self.assertIn("cannot commit", status["launch_error"])
        self.assertEqual((self.evidence / "run.events.jsonl").read_bytes(), raw)

    def test_stdout_arrivals_track_raw_chunks_only(self):
        # 同一行超过一次读取上限，含多字节字符、CRLF 且最后一行没有换行符。
        raw = events({"type": "item.updated", "item": {"text": "x" * 70000}}).rstrip(b"\r\n")
        chunks = []
        status = self.execute(fake(raw, stderr=b"unrelated"), observer=chunks.append)
        self.assertTrue(status["ok"])
        self.assertNotIn("stdout_arrivals", status)
        self.assertEqual(b"".join(chunks), raw)
        rows = json.loads((self.evidence / "process.json").read_bytes())["stdout_arrivals"]
        self.assertGreater(len(rows), 1)
        offset = elapsed = 0
        for row, chunk in zip(rows, chunks, strict=True):
            offset += len(chunk)
            self.assertEqual(set(row), {"end_byte", "elapsed_ns"})
            self.assertEqual(row["end_byte"], offset)
            self.assertGreaterEqual(row["elapsed_ns"], elapsed)
            elapsed = row["elapsed_ns"]
        self.assertEqual(offset, len(raw))
        self.assertLessEqual(round(elapsed / 1_000_000_000, 6), status["elapsed_seconds"])

    def test_arrivals_validate_offsets_and_elapsed_even_with_fresh_digest(self):
        raw = events()
        status = self.execute(fake(raw))
        path = self.evidence / "process.json"
        process = json.loads(path.read_bytes())

        def refresh():
            path.write_text(json.dumps(process))
            status["sha256"]["process.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
            (self.evidence / "status.json").write_text(json.dumps(status))

        for rows in ([], [{"end_byte": len(raw) - 1, "elapsed_ns": 0}],
                     [{"end_byte": len(raw), "elapsed_ns": 10**14}],
                     [{"end_byte": 1, "elapsed_ns": 1}, {"end_byte": len(raw), "elapsed_ns": 0}],
                     [{"end_byte": 0, "elapsed_ns": 0}, {"end_byte": len(raw), "elapsed_ns": 1}]):
            process["stdout_arrivals"] = rows
            refresh()
            with self.assertRaisesRegex(ValueError, "事件接收"):
                dispatch.verify(self.evidence)
        # 旧派发的 process.json 没有这一字段，复算结论和文件集合保持不变。
        del process["stdout_arrivals"]
        refresh()
        self.assertEqual(dispatch.verify(self.evidence), status)

    def test_request_and_declarations(self):
        accepted = self.execute(fake(events(model="test-model")))
        self.assertEqual(accepted["model_evidence"], "声明一致")
        for n, row in enumerate([
            events(model="other"),
            events({"type": "item.completed", "item": {
                "type": "error", "message": "model rerouted: test-model -> other (reason)"}}),
            events({"type": "model/rerouted", "params": {"toModel": "other"}}),
            events({"type": "item.completed", "item": {
                "type": "agent_message", "model_slug": "other", "text": "ok"}}),
        ]):
            status = self.execute(fake(row), f"模型{n}")
            self.assertFalse(status["ok"])
            self.assertEqual(status["model_evidence"], "声明不符")
            self.assertFalse(status["transient"])
        for n, args in enumerate([
            fake(events())[:-3], fake(events()) + ["-c", "model='other'"],
            fake(events()) + ["-c", 'model_reasoning_effort="low"'],
            fake(events()) + ["--model", "other"],
            [x for x in fake(events()) if x != "--json"],
        ]):
            status = self.execute(args, f"请求{n}")
            self.assertFalse(status["ok"])
            self.assertIsNone(status["pid"])

    def test_failure_and_incomplete_evidence(self):
        for n, cmd in enumerate([
            fake(events(phase="commentary")), fake(b""),
            fake(events() + b"\xff"), fake(events() + events()),
            fake(events() + b'{"type":"turn.failed"}\n'),
            fake(events(), code=3), ["/missing-executable", *FLAGS],
        ]):
            got = self.execute(cmd, f"失败{n}")
            self.assertFalse(got["ok"])
            self.assertFalse(got["transient"])
            self.assertTrue(got["errors"])
        self.execute(fake(events()))
        for name in ("answer.txt", "run.events.jsonl", "request.json", "process.json", "status.json"):
            target = self.evidence / name
            old = target.read_bytes()
            target.write_bytes(old.replace(b"true", b"false") + b"tamper")
            with self.assertRaises(ValueError):
                dispatch.verify(self.evidence)
            target.write_bytes(old)
        (self.evidence / "stderr.log").unlink()
        with self.assertRaises(ValueError):
            dispatch.verify(self.evidence)

    def test_explicit_service_failure_only(self):
        failed = b'{"type":"turn.failed","error":{"message":"HTTP 503"}}\n'
        self.assertTrue(self.execute(fake(failed, code=1))["transient"])
        for n, cmd in enumerate([
            fake(failed, stderr=b"quota exceeded", code=1),
            fake(failed, code=0),
            fake(events(model="another"), stderr=b"HTTP 503", code=1),
            fake(events(), stderr=b"HTTP 503", code=1),
        ]):
            self.assertFalse(self.execute(cmd, f"拒重试{n}")["transient"])

    def test_status_numbers_are_not_token_or_line_counts(self):
        for n, (message, expected) in enumerate((
            ("maximum context length exceeded by 503 tokens", False),
            ("input was 503 tokens", False),
            ("script failed on line 502", False),
            ("504 pixels required", False),
            ("HTTP 503: invalid request", False),
            ("HTTP/2 502 Bad Gateway", True),
            ("unexpected status 503", True),
            ("status code: 504", True),
            ("503 Service Unavailable", True),
        )):
            raw = json.dumps({"type": "turn.failed", "error": {"message": message}}).encode()
            status = self.execute(fake(raw, code=1), f"编号{n}")
            self.assertEqual(status["transient"], expected, message)
        self.assertFalse(self.execute(fake(b"", stderr=b"HTTP 503"))["transient"])

    def test_pipe_safety_and_large_stdin(self):
        prompt = "中文" * 150000
        code = f"""
import os, sys
assert all(os.readlink(f"/proc/self/fd/{{i}}").startswith("pipe:") for i in range(3))
sys.stderr.buffer.write(b"z"*500000)
sys.stderr.flush()
assert sys.stdin.buffer.read() == "中文".encode()*150000
sys.stdout.buffer.write({events()!r})
"""
        result = dispatch.run([sys.executable, "-B", "-c", code, *FLAGS], cwd=self.work, model="test-model", effort="xhigh",
                              prompt=prompt, timeout=3, evidence=self.evidence)
        self.assertTrue(result["ok"], result)

    def test_timeout_and_descendant_lock(self):
        lock = self.work / "模仿 GPU 锁"
        code = """
import fcntl, os, signal, sys, time
lock = open("模仿 GPU 锁", "a")
fcntl.flock(lock, fcntl.LOCK_EX)
if os.fork() == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.write(1, b"partial")
time.sleep(20)
"""
        status = self.execute([sys.executable, "-B", "-c", code, *FLAGS],
                              timeout=0.65, lock_path=lock)
        self.assertFalse(status["ok"])
        self.assertTrue(status["timed_out"])
        self.assertTrue(status["gpu_lock_released"])
        self.assertFalse(status["transient"])
        self.assertEqual((self.evidence / "run.events.jsonl").read_bytes(), b"partial")
        rows = json.loads((self.evidence / "process.json").read_bytes())["stdout_arrivals"]
        self.assertEqual(rows[-1]["end_byte"], len(b"partial"))

    def test_active_and_parallel_cancellation(self):
        argv = [sys.executable, "-B", "-c",
                "import os,time; os.write(1,b'partial'); time.sleep(30)", *FLAGS]
        children = [self.root / n for n in ("第一", "第二")]
        script = f"""
from strata.dispatch import run, interruptible
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
try:
    with interruptible() as stop, ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(run, {argv!r}, cwd=Path({str(self.work)!r}), prompt="test", model="test-model", effort="xhigh",
                   evidence=Path(path), timeout=10, cancel=stop)
                   for path in {list(map(str, children))!r}]
        for future in futures:
            future.result()
except KeyboardInterrupt:
    raise SystemExit(130)
"""
        with subprocess.Popen([sys.executable, "-B", "-c", script]) as proc:
            limit = time.monotonic() + 5
            while not all(dispatch.active(p) and (p / "run.events.jsonl").stat().st_size
                          for p in children):
                if proc.poll() is not None or time.monotonic() >= limit:
                    proc.terminate()
                    self.fail("模拟进程未及时启动")
                time.sleep(0.02)
            for p in children:
                with self.assertRaises(ValueError):
                    dispatch.verify(p)
            proc.send_signal(signal.SIGTERM)
            self.assertEqual(proc.wait(timeout=5), 130)
        for p in children:
            self.assertFalse(dispatch.active(p))
            result = dispatch.verify(p)
            self.assertEqual(result["state"], "interrupted")
            self.assertFalse(result["ok"])
            self.assertEqual((p / "run.events.jsonl").read_bytes(), b"partial")

    def test_exclusive_claim(self):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(self.execute, fake(events())) for _ in range(2)]
        self.assertEqual(sum(isinstance(f.exception(), FileExistsError) for f in attempts), 1)
        self.assertEqual(sum(f.exception() is None for f in attempts), 1)
