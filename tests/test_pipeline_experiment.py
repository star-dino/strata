"""跨工单预登记、复核与取舍。使用仿真收据，离线执行。"""
from contextlib import redirect_stdout
from io import StringIO
import json
import sys
import unittest
from unittest.mock import patch

import test_pipeline
from strata import base, capabilities, casefiles as cf, experiment, isolation, pipeline, reviews, trials


class Experiment(unittest.TestCase):
    def setUp(self):
        t = self.t = test_pipeline.Trial()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.root = t.root / "plan"
        self.left = t.run_dir
        self.right = t.root / "candidate"
        self.cli = t.root / "mock-cli"
        (self.cli / "bin").mkdir(parents=True)
        (self.cli / "bin/codex").write_text("same")
        self.enterContext(patch.object(isolation, "runtime", return_value=self.cli))

    def prepare(self, run, **options):
        cf.prepare(self.t.opts[0], run, *self.t.opts[2:], **options)

    def pack(self, label, script, doc="Read guide.", name="ink"):
        src = self.t.root / f"{label}-src"
        dst = self.t.root / label
        src.mkdir()
        (src / "README.md").write_text(doc)
        (src / "test.py").write_text(script)
        digest = capabilities.pack(src, dst, name, "tool", "test", ["README.md", "test.py"], [])
        return (dst, digest)

    def call(self, *args):
        with patch.object(sys, "argv", ["strata", "experiment", *map(str, args)]), \
                redirect_stdout(StringIO()) as text:
            pipeline.main()
        return text.getvalue()

    def pair(self, variable="repeat", root=None):
        return trials.prepare(root or self.root, self.left, self.right, variable)

    def draft(self, run, **kw):
        pipeline.author(run, cf.load_case(run), "v0", **kw)

    def test_controlled_report_rejects_drift_in_any_dispatch(self):
        self.prepare(self.right)
        self.pair()
        self.draft(self.left)
        self.draft(self.right)
        reviews.review(self.t.v0, self.t.case)
        self.call("compare", self.root)
        for job in [self.t.v0 / "author", self.t.v0 / "visual", self.t.v0 / "engineering",
                    self.right / "v0/author", self.root / "compare"]:
            with self.subTest(job=job):
                probe = job / "probe-1.json"
                saved = probe.read_bytes()
                probe.write_text(json.dumps(dict(cf.read(probe), harness_sha256="f" * 64)))
                with self.assertRaisesRegex(ValueError, "Codex 构建"):
                    experiment.report(self.root)
                probe.write_bytes(saved)
        clock = self.root / "compare/clock.json"
        clock.write_text(json.dumps(dict(cf.read(clock), base_sha256="f" * 64)))
        with self.assertRaisesRegex(ValueError, "派发基座"):
            self.call("provenance", self.root, "--json")

    def test_blind_review_cannot_reuse_a_visual_review_thread(self):
        self.prepare(self.right)
        self.pair()
        self.draft(self.left)
        self.draft(self.right)
        reviews.review(self.t.v0, self.t.case)
        thread = cf.read(self.t.v0 / "visual/1/status.json")["thread_id"]
        with patch.object(test_pipeline, "uuid4", return_value=thread):
            with self.assertRaisesRegex(ValueError, "独立会话"):
                self.call("compare", self.root)
        self.assertFalse((self.root / "compare/result.json").exists())
        with self.assertRaisesRegex(ValueError, "独立会话"):
            experiment.report(self.root)

    def test_partial_review_still_requires_independent_threads(self):
        self.prepare(self.right)
        self.pair()
        self.draft(self.left)
        self.draft(self.right)
        with patch.object(reviews, "save", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            reviews.review(self.t.v0, self.t.case)
        thread = cf.read(self.t.v0 / "visual/1/status.json")["thread_id"]
        with patch.object(test_pipeline, "uuid4", return_value=thread), self.assertRaisesRegex(ValueError, "独立会话"):
            self.call("compare", self.root)

    def test_retain_session_flag_must_be_boolean(self):
        self.prepare(self.right)
        self.pair()
        self.draft(self.left)
        clock = self.t.v0 / "author/clock.json"
        clock.write_text(json.dumps(dict(cf.read(clock), retain_session="/private/session")))
        with self.assertRaisesRegex(ValueError, "登记计划"):
            self.call("provenance", self.root, "--json")

    def test_strict_to_blind_to_history(self):
        self.prepare(self.right, style="gufeng-paper")
        args = (self.left, self.right, "--variable", "pack:gufeng-paper")
        before = cf.manifest(self.t.root)
        check = json.loads(self.call("check", *args))
        self.assertEqual(cf.manifest(self.t.root), before)
        self.assertEqual(len(check["changed_files"]), 1)
        plan = json.loads(self.call("plan", self.root, *args))
        self.assertEqual(check, {k: v for k, v in plan.items() if k != "created"})
        self.assertEqual(self.call("report", self.root).count("尚未派发"), 2)
        self.assertFalse(self.t.launched)
        for run in (self.left, self.right):
            self.draft(run)
            self.assertFalse((run / "work/v0/requirements").exists())
            self.assertNotIn("experiment", (run / "v0/author/1/prompt.txt").read_text())
        reviews.review(self.t.v0, self.t.case)
        before = len(self.t.launched)
        self.call("compare", self.root)
        self.call("compare", self.root)
        note = ("--scope", "一份稿", "--reason", "需复验", "--limitations", "仅一次")
        self.call("record", self.root, "--decision", "retest", *note)
        self.call("record", self.root, "--decision", "optional", *note)
        data = json.loads(self.call("report", self.root, "--json", "--rates", 1, 0, 2))
        self.assertEqual(len(self.t.launched), before + 1)
        self.assertEqual(data["baseline"]["review"]["state"], "revise")
        self.assertEqual(data["identical_views"], ["A.png"])
        self.assertIn("两版像素相同", self.call("report", self.root))
        self.assertIsNone(data["candidate"]["review"])
        self.assertEqual(len(data["records"]), 2)
        self.assertNotIn("records", data["records"][1]["evidence"])
        self.assertIsNone(data["candidate_minus_baseline"]["total_tokens"])
        self.assertEqual(set(data["comparison"]["labels"].values()), set(trials.SIDES))
        self.assertNotIn("gufeng-paper", (self.root / "compare/1/prompt.txt").read_text())
        self.assertIn("按需使用", self.call("report", self.root))
        path = next(self.root.glob("record-*.json"))
        old = cf.read(path)
        path.write_text(json.dumps(dict(old, decision="retire")))
        with self.assertRaisesRegex(ValueError, "取舍"):
            experiment.report(self.root)

    def test_cross_review_recovery_uses_fresh_private_session(self):
        self.prepare(self.right)
        self.pair()
        self.draft(self.left)
        self.draft(self.right)
        args = ("compare", self.root, "--recover-interrupted")
        with self.assertRaisesRegex(ValueError, "恢复机会"):
            self.call(*args)
        with self.t.stop_dispatch(), self.assertRaisesRegex(ValueError, "未完成"):
            self.call("compare", self.root)
        job = self.root / "compare"
        before = cf.manifest(job / "1")
        self.call(*args)
        data = json.loads(self.call("report", self.root, "--json"))
        self.assertEqual(data["comparison"]["state"], "complete")
        self.assertEqual(len(set(data["comparison"]["threads"])), 2)
        self.assertEqual([t["state"] for t in data["comparison_usage"]["attempts"]],
                         ["interrupted", "completed"])
        self.assertEqual(cf.manifest(job / "1"), before)
        self.assertEqual(cf.sha(job / "1/prompt.txt"), cf.sha(job / "2/prompt.txt"))
        with self.assertRaisesRegex(ValueError, "恢复机会"):
            self.call(*args)

    def test_same_author_path_different_file(self):
        self.left = self.t.root / "baseline"
        self.prepare(self.left, packs=[self.pack("old", "#1")])
        self.prepare(self.right, packs=[self.pack("new", "#2")])
        plan = self.pair("file:ink/test.py")
        self.assertEqual(plan["baseline"]["prompt_sha256"], plan["candidate"]["prompt_sha256"])
        self.assertEqual(plan["changed_files"], ["tools/capabilities/ink/test.py"])
        self.draft(self.left, dry_run=True)
        self.draft(self.right, dry_run=True)
        self.assertFalse(self.t.launched)

    def test_file_and_pack_not_interchangeable(self):
        first = self.t.root / "first"
        self.prepare(first, packs=[self.pack("old", "#1")])
        self.prepare(self.right, packs=[self.pack("new", "#2", "extra")])
        with self.assertRaisesRegex(ValueError, "单个"):
            trials.prepare(None, first, self.right, "file:ink/test.py")
        for var in ("repeat", "pack:other", "file:ink/test.py", "anything", "pack:ink/test.py"):
            with self.subTest(var=var), self.assertRaises(ValueError):
                trials.prepare(None, self.left, self.right, var)
        extra = self.t.root / "extra"
        self.prepare(extra, packs=[self.pack("extra-1", "#2"), self.pack("extra-2", "#3", name="other")])
        with self.assertRaisesRegex(ValueError, "另一个"):
            trials.prepare(None, first, extra, "pack:ink")
        with self.assertRaisesRegex(ValueError, "重合"):
            trials.prepare(None, first, first, "repeat")
        with self.assertRaises(ValueError):
            trials.prepare(first / "inner", first, self.right, "pack:ink")

    def test_text_bytes_and_task_are_locked(self):
        self.t.opts[2].write_bytes("画面目标\r\n".encode())
        self.prepare(self.right)
        with self.assertRaisesRegex(ValueError, "brief_sha256"):
            self.pair()
        delivery = self.t.root / "delivery"
        self.left = self.t.root / "a"
        self.right = self.t.root / "b"
        delivery.write_bytes(b"Output.\n")
        self.prepare(self.left, delivery=delivery)
        delivery.write_bytes(b"Output.\r\n")
        self.prepare(self.right, delivery=delivery)
        with self.assertRaisesRegex(ValueError, "delivery_sha256"):
            self.pair()
        case = cf.load_case(self.right)
        case["templates"]["author"] += " One more hint"
        (self.right / "case.json").write_text(json.dumps(case))
        (self.right / "case.sha256").write_text(cf.sha(self.right / "case.json"))
        with self.assertRaisesRegex(ValueError, "模板"):
            self.pair()
        self.assertFalse(self.root.exists())
        self.assertFalse(self.t.launched)

    def test_dispatch_checks_both_cases_and_binaries(self):
        self.prepare(self.right)
        self.pair()
        with patch.object(base, "identity", return_value="different"), self.assertRaisesRegex(ValueError, "基座"):
            self.draft(self.left)
        binary = self.cli / "bin/codex"
        binary.write_text("changed")
        with self.assertRaisesRegex(ValueError, "Codex"):
            self.draft(self.right)
        binary.write_text("same")
        original = self.right / "requirements/brief.txt"
        original.write_text("changed")
        with self.assertRaisesRegex(ValueError, "原文"):
            self.draft(self.left)
        original.write_bytes(self.t.opts[2].read_bytes())
        (self.right / "input/AGENTS.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "输入"):
            self.draft(self.left, dry_run=True)
        self.assertFalse(self.t.launched)
        self.assertFalse((self.left / "v0").exists())

    def test_changed_after_probe_stops_before_billing(self):
        self.prepare(self.right)
        self.pair()
        def drift(*args):
            (self.right / "requirements/brief.txt").write_text("late change")
            return self.t.probe(*args)
        with patch.object(isolation, "probe", drift), self.assertRaisesRegex(ValueError, "原文"):
            self.draft(self.left)
        self.assertFalse(self.t.launched)

    def test_checkpoint_inputs_must_match(self):
        self.prepare(self.right)
        stages = []
        for run in (self.left, self.right):
            source = self.t.root / f"{run.name}-src"
            (source / "src").mkdir(parents=True)
            (source / "src/build.py").write_text("# same")
            stage = self.t.root / f"{run.name}-stage"
            stages.append(stage)
            with patch.object(sys, "argv", ["strata", "checkpoint", "save", str(run), str(source),
                                            str(stage), "--note", "test"]):
                pipeline.main()
        with self.assertRaisesRegex(ValueError, "阶段"):
            trials.prepare(None, self.left, self.right, "repeat", (stages[0], None))
        self.call("plan", self.root, self.left, self.right, "--variable", "repeat", "--checkpoints", *stages)
        with self.assertRaisesRegex(ValueError, "快照"):
            self.draft(self.left)
        self.draft(self.left, stage=stages[0])
        self.draft(self.right, stage=stages[1])
        self.assertEqual(len(self.t.launched), 2)
        self.assertNotEqual(*[experiment.report(self.root)[s]["checkpoint"] for s in trials.SIDES])

    def test_observe_does_not_rewrite_legacy_or_claim_control(self):
        self.prepare(self.right)
        for run in (self.left, self.right):
            self.draft(run)
        before = [cf.manifest(r) for r in (self.left, self.right)]
        with self.assertRaisesRegex(ValueError, "新工单"):
            self.pair()
        self.call("observe", self.root, self.left, self.right)
        self.assertIn("事后回顾", self.call("report", self.root))
        self.assertEqual([cf.manifest(r) for r in (self.left, self.right)], before)

    def test_removed_plan_pointer_never_downgrades(self):
        self.prepare(self.right)
        self.pair()
        (self.right / trials.LINK).unlink()
        with self.assertRaisesRegex(ValueError, "登记"):
            self.draft(self.right)
        with self.assertRaisesRegex(ValueError, "缺少记录"):
            self.draft(self.left)
        self.assertFalse(self.t.launched)

    def test_partial_registration_rolls_back(self):
        self.prepare(self.right)
        def fail(path, value):
            if path == self.right / trials.LINK:
                raise OSError("full")
            cf.save(path, value)
        with patch.object(trials, "save", fail), self.assertRaises(OSError):
            self.pair()
        for path in (self.root, self.left / trials.LINK, self.left / trials.SEAL):
            self.assertFalse(path.exists())
        self.pair()

    def test_record_requires_archived_evidence_but_allows_more_checks(self):
        self.prepare(self.right)
        self.pair()
        for run in (self.left, self.right):
            self.draft(run)
        args = ("record", self.root, "--scope", "test", "--reason", "one", "--limitations", "two",
                "--decision", "retest")
        self.call(*args)
        self.call("compare", self.root)
        self.call(*args)
        (self.root / "compare").rename(self.t.root / "moved")
        with self.assertRaisesRegex(ValueError, "盲评"):
            self.call("report", self.root)
        with self.assertRaisesRegex(ValueError, "盲评"):
            self.call("compare", self.root)
        self.assertEqual(len(self.t.launched), 3)

    def test_record_pins_first_attempt_after_retry_but_allows_repricing(self):
        from strata.dispatch import runner
        from test_pipeline_usage import simulated_usage

        self.prepare(self.right)
        self.pair()
        self.t.mode = "transient"

        def retry(*args, **kwargs):
            argv = self.t.command(*args, **kwargs)
            self.t.mode = None
            return argv

        with patch.object(isolation, "command", retry):
            self.draft(self.left)
        with simulated_usage(80):
            self.draft(self.right)
        self.call("record", self.root, "--scope", "test", "--reason", "one", "--limitations", "two",
                  "--decision", "retest", "--rates", 1, 1, 1)
        report = json.loads(self.call("report", self.root, "--json", "--rates", 2, 2, 2))
        self.assertEqual(report["candidate"]["usage"]["totals"]["estimated_cost"], .00024)
        self.assertEqual([a["state"] for a in report["baseline"]["usage"]["attempts"]], ["failed", "completed"])

        # 首次尝试的事件未变，进程收据和对应状态已一起重算，单次 verify 仍能通过。
        attempt = self.left / "v0/author/1"
        process = cf.read(attempt / "process.json")
        process["elapsed_seconds"] += 1
        (attempt / "process.json").write_text(json.dumps(process))
        (attempt / "status.json").write_text(json.dumps(runner._assess(attempt)))
        self.assertTrue(runner.verify(attempt)["transient"])
        with self.assertRaisesRegex(ValueError, "取舍所依据的派发已变化"):
            self.call("report", self.root)

    def test_retry_rechecks_entire_plan(self):
        self.prepare(self.right)
        self.pair()
        self.t.mode = "transient"
        def change(*args, **kwargs):
            argv = self.t.command(*args, **kwargs)
            (self.right / "requirements/brief.txt").write_bytes(b"drift")
            return argv
        with patch.object(isolation, "command", change), self.assertRaisesRegex(ValueError, "原文"):
            self.draft(self.left)
        self.assertEqual(len(self.t.launched), 1)
        self.assertFalse((self.left / "v0/author/2").exists())

    def test_model_budget_seed_and_reference_are_not_pack_variables(self):
        for i, field in enumerate(("model", "author_seconds", "effort", "review_seconds", "layerfs")):
            target = self.t.root / str(i)
            runtime = dict(self.t.opts[-1], **{field: "changed"})
            cf.prepare(self.t.opts[0], target, *self.t.opts[2:-1], runtime, style="gufeng-paper")
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "runtime"):
                trials.prepare(None, self.left, target, "pack:gufeng-paper")
        test_pipeline.still(self.t.opts[3] / "more.png")
        self.prepare(self.right, style="gufeng-paper")
        with self.assertRaisesRegex(ValueError, "inputs"):
            self.pair("pack:gufeng-paper")
        self.assertFalse(self.t.launched)

    def test_observe_stage_provenance_and_missing_originals(self):
        self.prepare(self.right)
        source = self.t.root / "source"
        (source / "src").mkdir(parents=True)
        (source / "src/build.py").write_text("# inherited")
        stage = self.t.root / "stage"
        with patch.object(sys, "argv", ["strata", "checkpoint", "save", str(self.left), str(source),
                                       str(stage), "--note", "test"]):
            pipeline.main()
        self.draft(self.left, stage=stage)
        self.draft(self.right)
        data = self.pair(None)
        self.assertEqual(set(data["differing_fields"]), {"seed", "prompt_sha256"})
        self.assertIn("事后回顾", self.call("report", self.root))
