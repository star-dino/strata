"""本机批次状态、停发和跨进程锁，不接入模型。"""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import test_pipeline_experiment
from strata import batch, dispatch, inspection, isolation, pipeline
from strata.files import sha


class Batch(unittest.TestCase):
    def setUp(self):
        t = self.t = test_pipeline_experiment.Experiment()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.prepare(t.right)
        t.pair()
        self.root = t.root.parent / "queue"
        self.parser = argparse.ArgumentParser()
        batch.configure(self.parser)
        self.enterContext(patch.object(batch, "_execute", self.launch))

    def call(self, action, *args):
        with redirect_stdout(StringIO()) as text:
            batch.run(self.parser.parse_args([action, str(self.root), *map(str, args)]))
        return text.getvalue().strip()

    def launch(self, argv, locks, log):
        with patch.object(sys, "argv", ["strata", *argv]):
            try:
                pipeline.main()
            except ValueError as exc:
                log.write(str(exc).encode())
                return subprocess.Popen([sys.executable, "-c", "raise SystemExit(1)"], pass_fds=locks)
        return subprocess.Popen([sys.executable, "-c", "pass"], pass_fds=locks)

    def test_resume_and_verify_without_relaunch(self):
        key = self.call("plan", self.t.root)
        self.assertEqual(key, sha(self.root / "batch.json"))
        self.assertEqual(len(self.t.t.launched), 0)
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.call("run", "--sha256", "wrong")
        self.call("run", "--sha256", key, "--max-stages", "1")
        self.assertEqual(len(self.t.t.launched), 1)
        (self.root / "1-1/end.json").unlink()  # 子进程完成，但父进程未能写入确认。
        self.call("run", "--sha256", key)
        self.call("run", "--sha256", key)
        self.assertEqual(len(self.t.t.launched), 7)
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "done")
        with self.assertRaisesRegex(ValueError, "隔离"):
            self.call("skip", "1", "--reason", "完结")
        (self.t.left / "v0/author/1/run.events.jsonl").write_text("")
        with self.assertRaisesRegex(ValueError, "未闭合"):
            self.call("run", "--sha256", key)
        self.assertEqual(len(self.t.t.launched), 7)

    def test_claim_survives_failure_and_never_replays(self):
        key = self.call("plan", self.t.root)
        with patch.object(batch, "_execute", side_effect=OSError("launch failed")), self.assertRaises(OSError):
            self.call("run", "--sha256", key)
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "pending")
        with self.assertRaisesRegex(ValueError, "未闭合"):
            self.call("run", "--sha256", key)
        self.call("skip", "1", "--reason", "保留未发现场")
        self.call("run", "--sha256", key)
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "skipped")
        self.assertFalse(self.t.t.launched)

    def test_quota_blocks_unlaunched_review_of_same_version(self):
        t = self.t
        key = self.call("plan", t.root)
        self.call("run", "--sha256", key, "--max-stages", "2")
        version = t.left / "v0"
        build = inspection.build_package
        closed = threading.Event()
        run = dispatch.run

        def observe(*args, **kwargs):
            receipt = run(*args, **kwargs)
            if kwargs["evidence"].parent.name == "visual":
                closed.set()
            return receipt

        def delayed(*args, **kwargs):
            self.assertTrue(closed.wait(5))
            return build(*args, **kwargs)

        def quota(*args, **kwargs):
            t.t.mode = "transient" if args[1] == "visual" else None
            argv = t.t.command(*args, **kwargs)
            argv[2] = argv[2].replace("HTTP 503 Service unavailable", "HTTP 429 usage limit reached")
            return argv

        with patch.object(dispatch, "run", observe), patch.object(inspection, "build_package", delayed), \
                patch.object(isolation, "command", quota), self.assertRaises(ValueError):
            self.call("run", "--sha256", key)
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "quota")
        self.assertFalse((version / "engineering/1").exists())
        self.assertFalse((version / "engineering/probe-1.json").exists())

    def test_quota_pauses_whole_batch_even_on_restart(self):
        t = self.t
        left = self.root.parent / "second-left"
        right = self.root.parent / "second-right"
        pair = self.root.parent / "second-pair"
        t.left, t.right = left, right
        t.prepare(left)
        t.prepare(right)
        t.pair(root=pair)
        key = self.call("plan", t.root, pair)
        t.t.mode = "transient"

        def quota(*args, **kw):
            argv = t.t.command(*args, **kw)
            argv[2] = argv[2].replace("HTTP 503 Service unavailable", "HTTP 429 usage limit reached")
            return argv

        with patch.object(isolation, "command", quota), self.assertRaises(ValueError):
            self.call("run", "--sha256", key)
        self.assertEqual([r["state"] for r in json.loads(self.call("status"))], ["quota", "ready"])
        with self.assertRaisesRegex(ValueError, "未闭合"):
            self.call("run", "--sha256", key)
        self.assertEqual(len(t.t.launched), 1)
        self.call("skip", "1", "--reason", "模拟额度耗尽，保留失败")
        t.t.mode = None
        self.call("run", "--sha256", key, "--max-stages", "1")
        self.assertTrue((right / "v0/snapshot.json").exists())
        self.assertFalse((left / "v0").exists())

    def test_incomplete_review_stops_following_stages(self):
        key = self.call("plan", self.t.root)
        self.t.t.mode = "gap"
        with self.assertRaisesRegex(ValueError, "暂停"):
            self.call("run", "--sha256", key)
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "incomplete")
        self.assertFalse((self.t.right / "v0/visual").exists())
        self.assertFalse((self.t.root / "compare").exists())
        (self.t.left / "v0/engineering/package/proof.png").unlink()
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "invalid")

    def test_pending_does_not_hide_tampering(self):
        key = self.call("plan", self.t.root)
        self.call("run", "--sha256", key, "--max-stages", "1")
        with patch.object(batch, "_execute", side_effect=OSError("launch failed")), self.assertRaises(OSError):
            self.call("run", "--sha256", key)
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "pending")
        (self.t.left / "v0/author/1/status.json").unlink()
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "invalid")

    def test_separate_home_and_concurrent_gpu_lock(self):
        with patch.dict(os.environ, CODEX_HOME=str(self.root)):
            with self.assertRaisesRegex(ValueError, "重叠"):
                self.call("plan", self.t.root)
        t = self.t
        t.left = self.root.parent / "second-left"
        t.right = self.root.parent / "second-right"
        t.t.opts[-1]["gpu_lock"] = str(self.root.parent / "other.lock")
        t.prepare(t.left)
        t.prepare(t.right)
        pair = self.root.parent / "second-pair"
        t.pair(root=pair)
        with self.assertRaisesRegex(ValueError, "GPU"):
            self.call("plan", t.root, pair, "--jobs", "2")
        self.assertFalse(self.root.exists())

    def test_blind_mounts_exclude_other_pairs_on_plan_and_claim(self):
        t = self.t
        first_cli = t.cli
        second_cli = self.root.parent / "second-cli"
        (second_cli / "bin").mkdir(parents=True)
        (second_cli / "bin/codex").write_bytes((first_cli / "bin/codex").read_bytes())
        t.t.opts[-1]["codex"] = str(second_cli / "bin/codex")
        t.left = first_cli / "foreign"
        t.right = self.root.parent / "second-right"
        t.prepare(t.left)
        t.prepare(t.right)
        pair = self.root.parent / "second-pair"
        t.pair(root=pair)
        def runtime(name):
            return second_cli if name == str(second_cli / "bin/codex") else first_cli
        with patch.object(isolation, "runtime", side_effect=runtime), patch.object(batch, "staging") as stage:
            with self.assertRaisesRegex(ValueError, "重叠"):
                self.call("plan", t.root, pair, "--jobs", "2")
            stage.assert_not_called()
        self.assertFalse(self.root.exists())
        # 执行端入口指向另一份同字节安装，计划本身可以通过。实派前换回原路径。
        with patch.object(isolation, "runtime", return_value=second_cli):
            key = self.call("plan", t.root, pair)
        with patch.object(isolation, "runtime", side_effect=runtime):
            with self.assertRaisesRegex(ValueError, "重叠"):
                self.call("run", "--sha256", key)
        self.assertFalse((self.root / "1-1").exists())
        self.assertFalse(t.t.launched)

    def test_space_and_preview(self):
        key = self.call("plan", self.t.root, "--min-free-gib", str(2**40))
        with self.assertRaisesRegex(ValueError, "空间不足"):
            self.call("run", "--sha256", key)
        (self.root / "1-candidate.json").write_text("changed")
        self.assertEqual(json.loads(self.call("status"))[0]["state"], "invalid")
        self.assertFalse(self.t.t.launched)

    def test_extra_volume_gates_launch(self):
        mirror = self.t.root.parent / "mirror"
        other = self.t.root.parent / "other"
        for folder in (mirror, other):
            folder.mkdir()
        key = self.call("plan", self.t.root, "--min-free-gib", "1",
                        "--space-path", mirror, "--space-path", other)
        actual = batch.shutil.disk_usage(mirror)

        def space(path):
            return actual._replace(free=2**30 if path == other else 2**34)

        with patch.object(batch.shutil, "disk_usage", side_effect=space):
            with self.assertRaisesRegex(ValueError, "空间不足.*other"):
                self.call("run", "--sha256", key)
        mirror.rename(mirror.with_name("missing"))
        with self.assertRaisesRegex(ValueError, "目录缺失"):
            self.call("run", "--sha256", key)
        self.assertFalse(self.t.t.launched)
        self.assertFalse((self.root / "1-1").exists())

    def test_controlled_only_and_unique(self):
        with self.assertRaisesRegex(ValueError, "重复"):
            self.call("plan", self.t.root, self.t.root)
        self.t.draft(self.t.left)
        with self.assertRaisesRegex(ValueError, "分配"):
            self.call("plan", self.t.root)
        self.assertFalse(self.root.exists())

    def test_locks_inherited_even_when_scheduler_fd_closed(self):
        key = self.call("plan", self.t.root)
        for path in (self.root / "batch.json", self.t.root / "plan.json"):
            with batch.ExitStack() as stack:
                fd = batch._lock(stack, path)
                child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE,
                                         pass_fds=[fd])
            try:
                with self.assertRaisesRegex(ValueError, "仍在执行"):
                    self.call("run", "--sha256", key)
            finally:
                child.communicate(input=b"done\n", timeout=10)
            self.assertFalse(self.t.t.launched)
