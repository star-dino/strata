"""历史必须遵循作者的真实完成边界，不参与原生交付和盲审。"""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from strata import layerfs as lf, layerfs_gate as gate
from strata.casefiles import manifest, read, save


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.history = self.root / "history-1"
        self.work = self.root / "work"
        self.work.mkdir()
        self.file = self.work / "scene.blend"
        self.file.write_bytes(b"seed")
        self.raw = self.root / "run.events.jsonl"
        self.ticket = self.history / "gate/busy"
        self.receipt = dict(thread_id="thread", sha256={}, launch_error="")

    def recorder(self):
        self.ticket.parent.mkdir(parents=True)
        (self.history / "steps").mkdir()
        save(self.history / "release.json", {})

        def send(op, **kw):
            return dict(commit="1" * 66, unchanged=not (kw["writes"] or kw["deleted"]))

        return lf.Recorder(self.history, send, self.work)

    def emit(self, recorder, event, key="a", kind="command_execution", **kwargs):
        item = dict(type=kind, id=key, **kwargs)
        raw = (json.dumps(dict(type="item." + event, item=item)) + "\n").encode()
        with self.raw.open("ab") as stream:
            stream.write(raw)
        recorder.feed(raw[:7])
        recorder.feed(raw[7:])

    def test_completion_not_yield_and_failed_writes(self):
        r = self.recorder()
        gate.enter(dict(tool_name="Bash", tool_use_id="one"), self.ticket)
        self.emit(r, "started")
        self.file.write_bytes(b"early")
        self.emit(r, "updated")
        self.assertEqual(r.steps, 1)
        self.file.write_bytes(b"late")
        # Simulate a filesystem whose timestamps have not advanced since seed.
        with patch.object(lf, "scan", return_value=r.writer.stats):
            self.emit(r, "completed", status="failed", exit_code=7)
        self.assertFalse(self.ticket.exists())
        self.assertEqual(r.writer.files, manifest(self.work))
        self.emit(r, "completed", "v", "mcp_tool_call")
        self.ticket.touch()
        self.emit(r, "started", "b")
        self.emit(r, "completed", "b")
        r.finish()
        lf.seal(self.history, self.root, self.receipt)
        check = lf.verify(self.history, self.root, self.receipt, {})
        self.assertEqual(check["files"], manifest(self.work))
        self.assertEqual([t["step"] for t in read(self.history / "index.json")["tools"]], [1, 1, 2])
        self.assertTrue(read(self.history / "steps/000002.json")["unchanged"])
        step = self.history / "steps/000001.json"
        step.write_bytes(step.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "摘要"):
            lf.verify(self.history, self.root, self.receipt, {})

    def test_noop_keeps_events_without_backend_commits(self):
        self.file.unlink()
        r = self.recorder()
        # An empty seed must still establish a real backend revision.
        seed = read(self.history / "steps/000000.json")
        self.assertEqual(seed["commit"], "1" * 66)
        with patch.object(r.writer, "send", wraps=r.writer.send) as send:
            for n, payload in enumerate([None, b"data", b"data", None, None], 1):
                self.ticket.touch()
                self.emit(r, "started", str(n))
                if payload is None:
                    self.file.unlink(missing_ok=True)
                else:
                    self.file.write_bytes(payload)
                self.emit(r, "completed", str(n), status="failed", exit_code=1)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args_list[-1].kwargs["deleted"], ["scene.blend"])
        r.finish()
        lf.seal(self.history, self.root, self.receipt)
        self.assertEqual(lf.verify(self.history, self.root, self.receipt, {})["files"], {})
        self.assertEqual(len(read(self.history / "index.json")["tools"]), 5)
        for n in (1, 3, 5):
            step = read(self.history / f"steps/{n:06}.json")
            prev = read(self.history / f"steps/{n-1:06}.json")
            self.assertTrue(step["unchanged"])
            self.assertEqual(step["commit"], prev["commit"])
            self.assertEqual(step["files"], prev["files"])
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.command("list", "--changes-only")
        self.assertEqual([line.split()[0] for line in out.getvalue().splitlines()], ["2", "4"])
        self.assertIn("内容变化 2", err.getvalue())
        self.assertIn("未变化 3", err.getvalue())

    def test_unchanged_step_still_checks_for_concurrent_writes(self):
        r = self.recorder()
        self.ticket.touch()
        self.emit(r, "started")
        with patch.object(lf, "scan", side_effect=[r.writer.stats, {}]), self.assertRaisesRegex(ValueError, "并发"):
            self.emit(r, "completed")
        self.assertTrue(self.ticket.exists())
        self.assertFalse((self.history / "steps/000001.json").exists())

    def test_patch_reuses_parent_only(self):
        r = self.recorder()
        gate.enter(dict(tool_name="Bash", tool_use_id="p"), self.ticket)
        nested = dict(tool_name="apply_patch", tool_use_id="child", parent_tool_use_id="p")
        gate.enter(nested, self.ticket)
        with patch.object(gate.time, "monotonic", side_effect=[0, 11]), self.assertRaises(TimeoutError):
            gate.enter(dict(nested, parent_tool_use_id="other"), self.ticket)
        self.emit(r, "started", kind="file_change")
        self.emit(r, "completed", kind="file_change")
        r.finish()

    def test_overlapping_pending_and_missing_gate(self):
        r = self.recorder()
        self.emit(r, "started")
        with self.assertRaisesRegex(ValueError, "重叠"):
            self.emit(r, "started", "b")
        with self.assertRaisesRegex(ValueError, "未确认"):
            r.finish()
        with self.assertRaisesRegex(ValueError, "锁不一致"):
            self.emit(r, "completed")

    def test_background_change_and_links(self):
        (self.work / "assets").mkdir()
        (self.work / "assets/private.png").touch()
        (self.work / ".private.md").touch()
        (self.work / "run.events.jsonl").touch()
        r = self.recorder()
        self.assertEqual(set(r.writer.files), {"scene.blend"})
        self.file.write_bytes(b"unaccounted")
        with self.assertRaisesRegex(ValueError, "完成事件"):
            r.finish()
        (self.work / "other.png").symlink_to(self.file)
        with self.assertRaisesRegex(ValueError, "符号链接"):
            lf.scan(self.work)

    def test_failed_save_keeps_native_and_gate(self):
        r = self.recorder()
        self.ticket.touch()
        self.emit(r, "started")
        self.file.write_bytes(b"native")
        with patch.object(r.writer, "send", side_effect=OSError("full")), self.assertRaises(OSError):
            self.emit(r, "completed")
        self.assertTrue(self.ticket.exists())
        self.assertEqual(self.file.read_bytes(), b"native")
        self.assertFalse((self.history / "steps/000001.json").exists())

    def command(self, action, *args):
        parser = argparse.ArgumentParser()
        lf.configure(parser)
        lf.run(parser.parse_args([action, str(self.history), *map(str, args)]))

    @unittest.skipUnless(os.getenv("STRATA_TEST_LAYERFS"), "设置 STRATA_TEST_LAYERFS 可运行真实挂载测试")
    def test_mounted_history(self):
        config = lf.release(os.environ["STRATA_TEST_LAYERFS"])
        with lf.capture(self.history, config, self.work) as r:
            with self.assertRaises(BlockingIOError):
                self.command("restore", self.root / "busy", "--step", 0)
            self.ticket.touch()
            self.emit(r, "started")
            (self.work / "new.py").write_text("x")
            self.emit(r, "completed")
            self.ticket.touch()
            self.emit(r, "started", "unchanged")
            self.emit(r, "completed", "unchanged")
        lf.seal(self.history, self.root, self.receipt)
        lf.verify(self.history, self.root, self.receipt, config)
        base = read(self.history / "steps/000001.json")["commit"]
        self.assertEqual(read(self.history / "steps/000002.json")["commit"], base)
        self.command("restore", self.root / "same", "--step", 2)
        self.assertEqual(manifest(self.root / "same"), manifest(self.work))
        partial = self.root / "partial"
        self.command("restore", partial, "--step", 1, "--path", "new.py")
        self.assertEqual(set(manifest(partial)), {"new.py"})
        for name in ("left", "right"):
            dest = self.root / name
            self.command("fork", 1, name)
            with self.assertRaisesRegex(ValueError, "缺少文件"):
                self.command("save", name, partial, "--expected", base)
            self.command("restore", dest, "--branch", name)
            (dest / (name + ".py")).touch()
            self.command("save", name, dest, "--expected", base)
            with self.assertRaisesRegex(ValueError, "前移"):
                self.command("save", name, dest, "--expected", base)
        self.command("merge", "left", "right", "both")
        merged = self.root / "merged"
        self.command("restore", merged, "--branch", "both")
        self.assertEqual(set(manifest(merged)), {"left.py", "right.py", "new.py", "scene.blend"})
        for name in ("first", "second"):
            dest = self.root / name
            self.command("fork", 1, name)
            self.command("restore", dest, "--branch", name)
            (dest / "scene.blend").write_bytes(name.encode())
            self.command("save", name, dest, "--expected", base)
        with self.assertRaisesRegex(ValueError, "Conflict"):
            self.command("merge", "first", "second", "conflict")
        for name in ("first", "second"):
            dest = self.root / (name + "-after")
            self.command("restore", dest, "--branch", name)
            self.assertEqual((dest / "scene.blend").read_bytes(), name.encode())
        self.assertEqual(self.file.read_bytes(), b"seed")
