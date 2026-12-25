"""离线模拟两个独立工单和匿名审核，核对材料、会话与复验边界。"""
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

import test_pipeline
from strata import casefiles as cf, cross_review, dispatch, isolation, pipeline, review_views, reviews, trials


class CrossReview(unittest.TestCase):
    def test_single_view_source_pixels_are_checked_even_with_consistent_metadata(self):
        from strata.dispatch import package

        pipeline.author(self.left, self.trial.case, "v0")
        version = self.left / "v0"
        job = version / "visual"
        mapping = job / "private.json"
        original = version / "snapshot/render.png"
        other = self.trial.root / "other.png"
        Image.new("RGB", (30, 20), "red").save(other)
        record = dispatch.pack(self.left / "input/ref", {"v0": other}, job / "package", mapping)
        # 原档路径和哈希正确，匿名图来自另一份同尺寸文件。
        record["files"]["A.png"].update(source=str(original), source_sha256=cf.sha(original))
        del record["sha256"]
        record["sha256"] = package._seal(record)
        import json
        mapping.write_text(json.dumps(record))
        dispatch.verify_pack(job / "package", mapping)
        with self.assertRaisesRegex(ValueError, "像素"):
            reviews.pictures(version, "visual", self.trial.case)

    def setUp(self):
        trial = self.trial = test_pipeline.Trial()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        self.root = trial.root / "实验"
        self.left = trial.run_dir
        self.right = trial.root / "候选"
        self.job = self.root / "compare"

    def draft(self, run, *, config=None, **options):
        project, _, *source, runtime = self.trial.opts
        cf.prepare(project, run, *source, config or runtime, **options)
        pipeline.author(run, cf.load_case(run), "v0")

    def pair(self):
        self.trial.mode = "handoff"
        pipeline.author(self.left, self.trial.case, "v0")
        delivery = self.trial.root / "delivery.txt"
        delivery.write_text("Author only data")
        self.trial.mode = "variant"
        self.draft(self.right, delivery=delivery)
        self.trial.mode = None

    def compare(self):
        return cross_review.compare(self.root, self.left, self.right)

    def verify(self):
        return cross_review.verify(self.root, self.left, self.right)

    def controlled(self):
        cf.prepare(self.trial.opts[0], self.right, *self.trial.opts[2:])
        trials.prepare(self.root, self.left, self.right, "repeat")
        for run in (self.left, self.right):
            pipeline.author(run, cf.load_case(run), "v0")

    def test_registered_reviews_require_planned_cli(self):
        self.controlled()
        binary = self.trial.cli / "bin/codex"
        binary.write_text("changed")
        with self.assertRaisesRegex(ValueError, "Codex"):
            reviews.review(self.trial.v0, self.trial.case)
        with self.assertRaisesRegex(ValueError, "Codex"):
            self.compare()
        self.assertEqual(len(self.trial.launched), 2)
        binary.write_bytes(b"")
        reviews.review(self.trial.v0, self.trial.case)
        self.assertEqual(self.compare()["state"], "complete")

    def test_registered_comparison_rechecks_cli_after_transient_failure(self):
        self.controlled()
        self.trial.mode = "transient"

        def change(*args, **kwargs):
            argv = self.trial.command(*args, **kwargs)
            (self.trial.cli / "bin/codex").write_text("changed")
            return argv

        with patch.object(isolation, "command", change), self.assertRaisesRegex(ValueError, "Codex"):
            self.compare()
        self.assertTrue(dispatch.verify(self.job / "1")["transient"])
        self.assertFalse((self.job / "2").exists())
        self.assertEqual(len(self.trial.launched), 3)

    def test_registered_reviews_reject_different_probe_even_after_cli_restored(self):
        self.controlled()

        def unexpected_probe(*args):
            return dict(self.trial.probe(*args), harness_sha256="a" * 64)

        with patch.object(isolation, "probe", unexpected_probe):
            with self.assertRaisesRegex(ValueError, "Codex"):
                reviews.review(self.trial.v0, self.trial.case)
            with self.assertRaisesRegex(ValueError, "Codex"):
                self.compare()
        self.assertEqual(len(self.trial.launched), 2)

    def test_blind_package_both_directions_and_idempotence(self):
        self.pair()
        before = [cf.manifest(run) for run in (self.left, self.right)]
        self.trial.mode = "both-sides"
        with patch("secrets.randbelow", return_value=1):
            result = self.compare()
        self.assertEqual(result["labels"], {"A": "candidate", "B": "baseline"})
        self.assertEqual([f["version"] for f in result["findings"]], ["candidate", "baseline"])
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["checks"]["view_image"], 1)
        self.assertEqual(before, [cf.manifest(run) for run in (self.left, self.right)])
        package = self.job / "package"
        self.assertEqual(set(cf.manifest(package)), {"A.png", "B.png", "ref/001.png"})
        with Image.open(package / "A.png") as im:
            self.assertFalse(im.info)
            self.assertEqual(im.getpixel((1, 0)), (0, 0, 0, 128))
        prompt = (self.job / "1/prompt.txt").read_text()
        self.assertIn("画面目标", prompt)
        for private in ("私有交接", "Author only data", "candidate", "baseline", str(self.root)):
            self.assertNotIn(private, prompt)
        self.assertEqual(self.verify(), result)
        self.assertEqual(self.compare(), result)
        with self.assertRaises(ValueError):
            cross_review.compare(self.root, self.right, self.left)
        self.assertEqual(len(self.trial.launched), 3)

    def test_mutated_evidence_never_recreated(self):
        self.pair()
        self.compare()
        session, = (self.job / "session-1/sessions").glob("*.jsonl")
        for path in (self.job / "result.json", self.job / "sources.json", self.job / "private.json",
                     self.job / "1/run.events.jsonl", self.job / "package/ref/001.png",
                     self.left / "v0/snapshot/render.png", self.right / "v0/snapshot.json", session):
            data = path.read_bytes()
            if path.parent.name == "ref":
                # 时间戳是匿名包的一部分，单独验证时避免影响后面的子测试。
                path.rename(self.root / "missing")
            else:
                path.write_bytes(b"{}" if path.suffix == ".json" else b"")
            with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
                self.compare()
            if path.parent.name == "ref":
                (self.root / "missing").rename(path)
            else:
                path.write_bytes(data)
        self.verify()
        self.assertEqual(len(self.trial.launched), 3)

    def test_missing_snapshot_does_not_write_source(self):
        self.pair()
        (self.right / "v0/snapshot.json").unlink()
        with self.assertRaisesRegex(ValueError, "已封存"):
            self.compare()
        self.assertFalse((self.right / "v0/snapshot.json").exists())
        self.assertFalse(self.job.exists())

    def test_unrelated_or_relabelled_package_rejected_before_dispatch(self):
        self.pair()
        with patch("strata.jobs.launch", side_effect=RuntimeError("已封存，未派发")):
            with self.assertRaises(RuntimeError):
                self.compare()
        # 用合法的打包入口另建一份来源颠倒的包，匿名像素和映射自身都能通过验包。
        package, mapping = self.job / "package", self.job / "private.json"
        package.rename(self.root / "old")
        mapping.rename(self.root / "old.json")
        dispatch.pack(self.left / "input/ref", {"baseline": self.right / "v0/snapshot/render.png",
                      "candidate": self.left / "v0/snapshot/render.png"}, package, mapping)
        with self.assertRaisesRegex(ValueError, "匿名标签"):
            self.compare()
        self.assertEqual(len(self.trial.launched), 2)

    def test_output_in_source_or_through_symlink_rejected(self):
        self.pair()
        self.root.mkdir()
        self.job.symlink_to(self.left / "v0")
        before = cf.manifest(self.left)
        with self.assertRaisesRegex(ValueError, "独立"):
            self.compare()
        with self.assertRaisesRegex(ValueError, "独立"):
            cross_review.compare(self.left / "v0", self.left, self.right)
        self.assertEqual(before, cf.manifest(self.left))

    def test_existing_and_missing_views(self):
        script = self.trial.root / "camera.py"
        script.write_text("# approved")
        opts = dict(review_camera=(script, cf.sha(script)), review_views=["front", "left45"])
        self.left = self.trial.root / "初稿"
        self.draft(self.left, **opts)
        self.draft(self.right, **opts)
        review_views.build(self.left / "v0", cf.load_case(self.left), time.time() + 60, threading.Event())
        before = [cf.manifest(run) for run in (self.left, self.right)]
        result = self.compare()
        self.assertEqual(result["findings"][0]["version"], result["labels"]["A"])
        self.assertEqual(before, [cf.manifest(run) for run in (self.left, self.right)])
        self.assertEqual(len(cf.manifest(self.job / "package")), 7)
        self.assertFalse((self.job / "baseline").exists())
        self.assertEqual(self.verify(), result)
        (self.job / "candidate/inspection-views/views/front.png").unlink()
        with self.assertRaises(ValueError):
            self.compare()
        self.assertEqual(len(self.trial.launched), 3)

    def test_incompatible_sources_rejected_before_blind_dispatch(self):
        pipeline.author(self.left, self.trial.case, "v0")
        brief, refs = self.trial.opts[2:4]
        for key in ("model", "review_seconds", "goal", "references"):
            self.right = self.trial.root / key
            runtime = dict(self.trial.opts[-1])
            if key == "goal":
                brief.write_text("另一个目标")
            elif key == "references":
                Image.new("RGB", (30, 20)).save(refs / "假名.jpg")
            else:
                runtime[key] = "other" if key == "model" else 600
            self.draft(self.right, config=runtime)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "不一致"):
                self.compare()
            brief.write_text("画面目标")
        self.assertFalse(self.job.exists())
        self.assertFalse(any(role == "compare" for role, _ in self.trial.launched))

    def test_reused_author_or_review_thread_rejected(self):
        with patch.object(test_pipeline, "uuid4", return_value=test_pipeline.uuid4()):
            self.pair()
            with self.assertRaisesRegex(ValueError, "独立会话"):
                self.compare()
            self.assertFalse(self.job.exists())
            self.left = self.trial.root / "同线程"
        self.draft(self.left)
        previous = cf.read(self.right / "v0/author/1/status.json")["thread_id"]
        with patch.object(test_pipeline, "uuid4", return_value=previous):
            with self.assertRaisesRegex(ValueError, "独立会话"):
                self.compare()
        self.assertFalse((self.job / "result.json").exists())

    def test_transient_review_preserves_sessions(self):
        self.pair()
        self.trial.mode = "transient"
        original = dispatch.run

        def retry(*args, **kwargs):
            receipt = original(*args, **kwargs)
            self.trial.mode = None
            return receipt

        with patch.object(dispatch, "run", retry):
            result = self.compare()
        self.assertEqual(result, self.verify())
        self.assertTrue((self.job / "1/run.events.jsonl").exists())
        self.assertTrue((self.job / "2/run.events.jsonl").exists())
        first, = (self.job / "session-1/sessions").glob("*.jsonl")
        first.unlink()
        with self.assertRaisesRegex(ValueError, "独立会话"):
            self.verify()
        self.assertEqual(len(self.trial.launched), 4)

    def test_incomplete_report_and_invalid_trace(self):
        self.pair()
        self.trial.mode = "gap"
        self.assertEqual(self.compare()["state"], "incomplete")
        self.root = self.trial.root / "未读图"
        self.trial.mode = "no-view"
        with self.assertRaisesRegex(ValueError, "实际检查"):
            self.compare()
        self.assertFalse((self.root / "compare/result.json").exists())
