"""通过本地模拟作者验证两阶段静帧的交接与账本，绝不连接模型。"""
from argparse import ArgumentParser
from contextlib import redirect_stdout
from io import StringIO
import json
import unittest
from unittest.mock import patch

import test_pipeline
from strata import base, casefiles, catalog, dispatch, isolation, pipeline, workflow
from strata.files import manifest, read, sha


PLAN = """
name = "clay-handoff"
purpose = "验证选稿后的源码交接"

[[stage]]
id = "shape"
kind = "still"
decision = true

[[stage]]
id = "finish"
kind = "still"
requires = ["shape"]
"""


class StillWorkflow(unittest.TestCase):
    def setUp(self):
        self.trial = test_pipeline.Trial()
        self.addCleanup(self.trial.doCleanups)
        self.trial.setUp()
        self.parser = ArgumentParser()
        workflow.configure(self.parser)
        self.ledger = self.trial.root / "账本"
        self.finish = self.trial.root / "设色"

    def invoke(self, action, *values):
        args = self.parser.parse_args([action, str(self.ledger), *map(str, values)])
        with redirect_stdout(StringIO()) as output:
            workflow.run(args)
        return output.getvalue()

    def start(self, binding=""):
        plan = self.trial.root / "workflow.toml"
        plan.write_text(PLAN + binding)
        self.invoke("start", plan)

    def shape(self):
        t = self.trial
        self.start()
        casefiles.prepare(t.opts[0], self.finish, *t.opts[2:])
        t.mode = "handoff"
        self.invoke("draft", "shape", t.run_dir)
        self.assertIsNone(t.received["v0"])
        receipt = workflow.Ledger(self.ledger).done["shape"]["receipt"]
        self.assertEqual(receipt["artifact"], sha(t.v0 / "snapshot.json"))
        self.assertEqual(receipt["files"], {
            "src/build.py": sha(t.v0 / "snapshot/src/build.py"),
            "HANDOFF.md": sha(t.v0 / "handoff/HANDOFF.md"),
        })
        return receipt

    def decide(self, artifact):
        self.invoke("decide", "shape", artifact, "--choice", "use", "--reason", "仅宿主可见的选稿理由",
                    "--seconds", "12.5")

    def test_decision_dry_run_and_delivery(self):
        t = self.trial
        shape = self.shape()
        before = manifest(self.ledger)
        self.assertEqual(json.loads(self.invoke("report"))["state"], "awaiting_decision")
        with self.assertRaisesRegex(ValueError, "人工"):
            self.invoke("draft", "finish", self.finish)
        with self.assertRaisesRegex(ValueError, "交付"):
            self.decide("0" * 64)
        self.assertEqual(manifest(self.ledger), before)
        self.decide(shape["artifact"])

        before = manifest(self.ledger), manifest(self.finish)
        preview = json.loads(self.invoke("draft", "finish", self.finish, "--dry-run"))
        self.assertEqual((manifest(self.ledger), manifest(self.finish)), before)
        self.assertTrue(preview["dry_run"])
        self.assertEqual(preview["author_files"], {**casefiles.load_case(self.finish)["inputs"], **shape["files"]})
        self.assertEqual(t.launched, [("author", "v0")])

        self.invoke("draft", "finish", self.finish)
        self.assertEqual(t.launched, [("author", "v0")] * 2)
        self.assertEqual(t.received["v0"], "私有交接 v0")
        version = self.finish / "v0"
        self.assertEqual(preview["author_marker"], read(version / "author/probe-1.json")["marker"])
        self.assertNotIn("选稿理由", (version / "author/1/prompt.txt").read_text())
        book = workflow.Ledger(self.ledger)
        self.assertEqual(book.choices["shape"]["seconds"], 12.5)
        self.assertEqual(book.choices["shape"]["artifact"], shape["artifact"])
        result = book.done["finish"]["receipt"]
        self.assertEqual(result["artifact"], sha(version / "snapshot.json"))
        self.assertEqual(manifest(version / "seed"), {"input.json": result["checkpoint"], **shape["files"]})
        report = json.loads(self.invoke("report", "--head", book.head))
        self.assertEqual(report["head"], book.head)
        self.assertEqual(report["state"], "delivered")
        self.assertEqual(report["rows"][1]["upstream"], {"shape": shape["artifact"]})
        self.assertEqual(report["rows"][1]["handoff"], "checked_handoff")
        self.assertEqual(report["cost"]["human_seconds"]["total"], 12.5)
        self.assertEqual(report["cost"]["model_attempts"], 2)
        self.assertIsNone(report["cost"]["output_tokens"]["total"])
        self.assertEqual(report["cost"]["output_tokens"]["unknown"], 2)
        self.assertNotIn("选稿理由", json.dumps(report, ensure_ascii=False))

        # 同一份本地证据回填时只能还原交接关系，不能反推当时的人工作业。
        live, self.ledger = self.ledger, t.root / "历史"
        self.invoke("start", t.root / "workflow.toml", "--retrospective")
        self.invoke("add", "shape", t.run_dir)
        self.invoke("add", "finish", self.finish)
        comparison = json.loads(self.invoke("compare", live))
        self.assertEqual(comparison["comparison"], "observational")
        history = comparison["left"]
        self.assertEqual(history["rows"][1]["handoff"], "reconstructed_by_content_hash")
        self.assertEqual(history["decisions"], {"shape": "unknown"})
        self.assertIsNone(history["cost"]["human_seconds"]["total"])
        self.assertEqual(comparison["right"], report)
        self.assertEqual(t.launched, [("author", "v0")] * 2)

    def test_retrospective_checks_pre_experiment_archive(self):
        t = self.trial
        archive = t.root / "旧入口"
        for name in base.STILL_RUNTIME:
            path = archive / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((base.REPO / name).read_bytes())
        digest = isolation.digest_files(base.checksums(archive, base.STILL_RUNTIME))
        with patch.object(base, "identity", return_value=digest), \
                patch.object(casefiles, "ROOT", archive / "src/strata"), \
                patch.object(isolation, "ROOT", archive / "src/strata"):
            pipeline.author(t.run_dir, t.case, "v0")
        plan = t.root / "workflow.toml"
        plan.write_text(PLAN)
        self.invoke("start", plan, "--retrospective")
        self.invoke("add", "shape", t.run_dir, "--archive", archive)
        self.assertIn("shape", workflow.Ledger(self.ledger).done)
        (archive / "src/strata/jobs.py").write_text("changed")
        with self.assertRaisesRegex(ValueError, "历史基座"):
            self.invoke("report")

    def test_busy_author_does_not_start_stage(self):
        t = self.trial
        self.start()
        before = manifest(self.ledger)
        with pipeline.exclusive(t.run_dir), self.assertRaisesRegex(ValueError, "调度运行中"):
            self.invoke("draft", "shape", t.run_dir)
        self.assertEqual(manifest(self.ledger), before)
        self.assertFalse(t.v0.exists())
        self.invoke("draft", "shape", t.run_dir)
        self.assertEqual(t.launched, [("author", "v0")])
        self.assertIn("shape", workflow.Ledger(self.ledger).done)

    def interrupt_shape(self):
        t = self.trial
        self.start()
        self.enterContext(patch.object(isolation, "probe", lambda *a: {
            **t.probe(*a), "harness_sha256": "a" * 64}))
        with t.stop_dispatch(), self.assertRaisesRegex(ValueError, "未完成"):
            self.invoke("draft", "shape", t.run_dir)
        self.assertEqual(json.loads(self.invoke("report"))["pending"], "shape")
        before = manifest(self.ledger)
        with self.assertRaisesRegex(ValueError, "close-interrupted"):
            self.invoke("collect")
        with pipeline.exclusive(t.run_dir), self.assertRaisesRegex(ValueError, "调度运行中"):
            self.invoke("collect", "--close-interrupted")
        self.assertEqual(manifest(self.ledger), before)

    def test_collect_resumed_author_keeps_both_attempts(self):
        t = self.trial
        self.interrupt_shape()
        original = manifest(t.v0 / "author/1")
        thread = dispatch.verify(t.v0 / "author/1")["thread_id"]
        with pipeline.exclusive(t.run_dir):
            pipeline.author(t.run_dir, t.case, "v0", resume_thread=thread)
        with self.assertRaisesRegex(ValueError, "首次中断"):
            self.invoke("collect", "--close-interrupted")
        result = json.loads(self.invoke("collect"))
        self.assertEqual(result["artifact"], sha(t.v0 / "snapshot.json"))
        report = json.loads(self.invoke("report", "--head", result["head"]))
        self.assertIsNone(report["pending"])
        self.assertEqual((report["attempts"], report["failed_attempts"]), (2, 1))
        self.assertEqual(t.launched, [("author", "v0")] * 2)
        self.assertEqual(manifest(t.v0 / "author/1"), original)
        self.decide(result["artifact"])

    def test_close_interrupted_explicitly_without_relaunch(self):
        t = self.trial
        self.interrupt_shape()
        original = manifest(t.run_dir)
        result = json.loads(self.invoke("collect", "--close-interrupted"))
        self.assertIsNone(result["artifact"])
        report = json.loads(self.invoke("report", "--head", result["head"]))
        self.assertIsNone(report["pending"])
        self.assertEqual((report["attempts"], report["failed_deliveries"]), (1, 1))
        self.assertEqual(report["rows"][0]["attempts"][0]["state"], "interrupted")
        self.assertEqual(manifest(t.run_dir), original)
        self.assertEqual(t.launched, [("author", "v0")])
        casefiles.prepare(t.opts[0], self.finish, *t.opts[2:])
        self.invoke("draft", "shape", self.finish)
        self.assertEqual(json.loads(self.invoke("report"))["attempts"], 2)

    def test_failed_attempts_do_not_unlock_next_stage(self):
        t = self.trial
        self.start()
        t.mode = "transient"
        with self.assertRaises(ValueError):
            self.invoke("draft", "shape", t.run_dir)
        report = json.loads(self.invoke("report"))
        self.assertEqual(report["failed_attempts"], 2)
        self.assertEqual(report["cost"]["model_attempts"], 2)
        self.assertIsNone(report["rows"][0]["artifact"])
        self.assertIsNone(report["pending"])
        self.assertEqual(workflow.Ledger(self.ledger).done, {})
        with self.assertRaisesRegex(ValueError, "缺少上游"):
            self.invoke("draft", "finish", self.finish)
        self.assertEqual(t.launched, [("author", "v0")] * 2)

    def test_changed_snapshot_and_seed_are_rejected(self):
        t = self.trial
        self.decide(self.shape()["artifact"])
        upstream = t.v0 / "snapshot/src/build.py"
        original = upstream.read_bytes()
        upstream.write_text("edited")
        with self.assertRaises(ValueError):
            self.invoke("draft", "finish", self.finish)
        self.assertEqual(t.launched, [("author", "v0")])
        self.assertFalse((self.finish / "v0").exists())
        upstream.write_bytes(original)
        self.invoke("draft", "finish", self.finish)
        (self.finish / "v0/seed/HANDOFF.md").write_text("edited")
        with self.assertRaisesRegex(ValueError, "初稿"):
            self.invoke("report")

    def test_binding_checked_before_any_attempt(self):
        t = self.trial
        source = t.root / "guide"
        source.mkdir()
        guide = source / "README.md"
        guide.write_text("Old guide")
        pinned = catalog.pack(source, t.root / "old", "tips", "guide", "提示", ["README.md"], [])
        self.start(f"""
[[binding]]
stage = "shape"
pack = "tips"
sha256 = "{pinned}"
""")
        guide.write_text("Updated guide")
        package = t.root / "new"
        current = catalog.pack(source, package, "tips", "guide", "提示", ["README.md"], [])
        run = t.root / "带包"
        casefiles.prepare(t.opts[0], run, *t.opts[2:], packs=[(package, current)])
        for options in (["--dry-run"], []):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "版本不符"):
                self.invoke("draft", "shape", run, *options)
        self.assertEqual(t.launched, [])
        self.assertFalse((run / "v0").exists())
        self.assertEqual(manifest(self.ledger / "events"), {})

    def test_completed_model_without_delivery_is_counted(self):
        t = self.trial
        self.start()
        t.mode = "no-still"
        with self.assertRaises(FileNotFoundError):
            self.invoke("draft", "shape", t.run_dir)
        result = json.loads(self.invoke("report"))
        self.assertEqual((result["attempts"], result["failed_attempts"], result["failed_deliveries"]), (1, 0, 1))
        self.assertIsNone(result["pending"])
        self.assertIsNone(result["rows"][0]["artifact"])
        with self.assertRaisesRegex(ValueError, "交付"):
            self.invoke("save")

    def test_recipe_freezes_actual_packs_and_excludes_host_evidence(self):
        t = self.trial
        source = t.root / "guide"
        source.mkdir()
        (source / "README.md").write_text("Inspect the result.")
        package = t.root / "tips"
        digest = catalog.pack(source, package, "tips", "guide", "提示", ["README.md"], [])
        case = t.root / "packed"
        casefiles.prepare(t.opts[0], case, *t.opts[2:], packs=[(package, digest)])
        self.start()
        self.invoke("draft", "shape", case)
        self.decide(sha(case / "v0/snapshot.json"))
        self.invoke("draft", "finish", t.run_dir)
        recipe = self.invoke("save")
        self.assertIn(digest, recipe)
        self.assertNotIn("选稿理由", recipe)
        self.assertNotIn(str(t.root), recipe)
        self.ledger = t.root / "新账本"
        path = t.root / "saved.toml"
        path.write_text(recipe)
        self.invoke("start", path)
        casefiles.prepare(t.opts[0], self.finish, *t.opts[2:])
        with self.assertRaisesRegex(ValueError, "版本不符"):
            self.invoke("draft", "shape", self.finish, "--dry-run")
        self.assertEqual(json.loads(self.invoke("report"))["attempts"], 0)
