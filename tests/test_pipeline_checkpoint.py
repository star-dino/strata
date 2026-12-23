"""用假渲染器验证阶段边界，保留原工单。"""
import argparse
import fcntl
import json
import shutil
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

from strata import capabilities, checkpoint
from strata.casefiles import manifest, read, save, sha


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.run_dir = self.root / "run"
        self.work = self.root / "work"
        self.stage = self.root / "01"
        self.src = self.work / "src/build.py"
        self.src.parent.mkdir(parents=True)
        self.src.write_text("first")
        (self.work / "render.png").write_text("stale")
        (self.work / "run.events.jsonl").write_text("private")
        inp = self.run_dir / "input"
        (inp / "ref").mkdir(parents=True)
        (inp / "ref/001.jpg").write_bytes(b"ref")
        (self.root / "blender").write_text("fake")
        save(self.run_dir / "case.json", dict(templates={}, runtime={}, inputs=manifest(inp),
             blender=str(self.root), blender_sha256=sha(self.root / "blender")))
        (self.run_dir / "case.sha256").write_text(sha(self.run_dir / "case.json"))
        self.parser = argparse.ArgumentParser()
        checkpoint.configure(self.parser)

    def command(self, *args):
        checkpoint.run(self.parser.parse_args(list(map(str, args))))

    def trial(self, dest, *args):
        self.command("run", self.run_dir, self.work, dest, "--note", "眼角", "--output", "render.png", *args)

    def render(self, cwd, blender, argv, log, *_):
        self.assertTrue((log.parent / "input.json").exists())
        self.assertFalse((cwd / "render.png").exists())
        self.assertFalse((cwd / "run.events.jsonl").exists())
        self.assertFalse((cwd / "HANDOFF.md").exists())
        self.assertEqual(argv, ["run", "src/build.py"])
        log.write_text("rendered")
        Image.new("RGB", (8, 8)).save(cwd / "render.png")
        (cwd / "unlisted.txt").write_text("private")

    def test_restore_and_parent(self):
        with patch.object(checkpoint.inspection, "local", self.render):
            self.trial(self.stage)
            self.src.write_text("second")
            second = self.root / "02"
            self.trial(second, "--parent", self.stage)
            record = read(second / "input.json")
            self.assertEqual(record["changed"], ["src/build.py"])
            self.assertEqual(record["parent"]["result"], sha(self.stage / "result.json"))
            with self.assertRaisesRegex(ValueError, "已存在"):
                self.trial(self.stage)
        dest = self.root / "restored"
        self.command("restore", self.stage, dest)
        self.assertEqual(set(manifest(dest)), {"src/build.py", "ref/001.jpg", "render.png"})
        self.assertEqual((dest / "src/build.py").read_text(), "first")
        with self.assertRaises(ValueError):
            self.command("restore", self.stage, dest)
        (self.stage / "output/render.png").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.command("restore", self.stage, self.root / "tampered")
        self.assertFalse((self.root / "tampered").exists())

    def test_source_save_and_same_named_parents(self):
        note = self.work / "HANDOFF.md"
        note.write_text("作者交接")
        parent = self.root / "a/checkpoint"
        other = self.root / "b/checkpoint"
        stage = self.root / "c/checkpoint"
        with patch.object(checkpoint.inspection, "local", side_effect=AssertionError):
            self.command("save", self.run_dir, self.work, parent, "--note", "原版")
            self.src.write_text("new")
            self.command("save", self.run_dir, self.work, other, "--note", "另一路")
        self.command("verify", parent, "--inputs-only")
        with self.assertRaisesRegex(ValueError, "仅有源码"):
            self.command("restore", parent, self.root / "bad")
        with patch.object(checkpoint.inspection, "local", self.render):
            self.trial(stage, "--parent", parent)
        link = read(stage / "input.json")["parent"]
        self.assertEqual((stage / link["relative"]).resolve(), parent)
        self.command("verify", stage, "--parent", parent)
        with self.assertRaisesRegex(ValueError, "父快照"):
            self.command("restore", stage, self.root / "bad", "--parent", other)
        self.assertFalse((self.root / "bad").exists())
        self.command("restore", parent, self.root / "source", "--inputs-only")
        self.assertEqual((self.root / "source/HANDOFF.md").read_text(), "作者交接")
        self.assertEqual((self.root / "source/src/build.py").read_text(), "first")
        (parent / "input/HANDOFF.md").unlink()
        with self.assertRaisesRegex(ValueError, "阶段输入"):
            self.command("verify", stage, "--parent", parent)

    def test_interruption_and_input_seal(self):
        with patch.object(checkpoint.inspection, "local", self.render):
            self.trial(self.stage)
        (self.stage / "result.json").unlink()
        self.command("restore", self.stage, self.root / "retry", "--inputs-only")
        with self.assertRaises(ValueError):
            self.command("verify", self.stage)
        with (self.stage / "input.json").open("a") as f:
            f.write(" ")
        with self.assertRaisesRegex(ValueError, "输入记录"):
            self.command("verify", self.stage, "--inputs-only")

    def test_busy_gpu_preserves_timeout_and_other_owner(self):
        lock = self.root / "busy.lock"
        log = self.root / "timeout.log"
        command = [sys.executable, "-c", "import time; time.sleep(10)"]
        with lock.open("w") as owner, patch.object(checkpoint.inspection.isolation, "command", return_value=command):
            fcntl.flock(owner, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, "超时.*共享 GPU 锁正忙.*timeout.log"):
                checkpoint.inspection.local(self.work, self.root, [], log, time.time() + .2,
                                            threading.Event(), {"gpu_lock": str(lock)})
            with lock.open("r") as other, self.assertRaises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_changed_reference_and_invalid_handoff(self):
        def rewrite(cwd, *args):
            self.render(cwd, *args)
            (cwd / "ref/001.jpg").write_bytes(b"changed")
        with patch.object(checkpoint.inspection, "local", rewrite), self.assertRaisesRegex(ValueError, "输入被改写"):
            self.trial(self.stage)
        note = self.work / "HANDOFF.md"
        for text in (" ", "a\0b"):
            note.write_text(text)
            with self.assertRaisesRegex(ValueError, "HANDOFF"):
                self.command("save", self.run_dir, self.work, self.root / "bad", "--note", "test")
        note.unlink()
        note.symlink_to(self.src)
        with self.assertRaises(ValueError):
            self.command("save", self.run_dir, self.work, self.root / "bad", "--note", "test")

    def test_missing_result_retains_input_and_log(self):
        def incomplete(cwd, blender, argv, log, *_):
            log.write_text("did not render")
        with patch.object(checkpoint.inspection, "local", incomplete), self.assertRaises(ValueError):
            self.trial(self.stage)
        self.assertFalse(read(self.stage / "result.json")["ok"])
        self.assertFalse((self.stage / "output").exists())
        with self.assertRaises(ValueError):
            self.command("restore", self.stage, self.root / "bad")
        self.command("restore", self.stage, self.root / "retry", "--inputs-only")
        self.assertEqual((self.root / "retry/src/build.py").read_text(), "first")
        (self.stage / "input/src/build.py").write_text("tampered")
        with self.assertRaises(ValueError):
            self.command("restore", self.stage, self.root / "again", "--inputs-only")

    def test_freeze_rechecks_author_note_and_keeps_work_outside_runs(self):
        note = self.work / "HANDOFF.md"
        note.write_text("prior")
        copy_files = checkpoint.copy_files

        def change_note(origin, *args):
            copy_files(origin, *args)
            if origin == self.work:
                note.write_text("next")

        with patch.object(checkpoint, "copy_files", change_note), self.assertRaisesRegex(ValueError, "交接变动"):
            self.command("save", self.run_dir, self.work, self.stage, "--note", "test")
        self.assertFalse(self.stage.exists())
        self.command("save", self.run_dir, self.work / "../work", self.stage, "--note", "test")
        target = self.run_dir / "work/v0"
        with self.assertRaisesRegex(ValueError, "已有工单"):
            self.command("restore", self.stage, target, "--inputs-only")
        self.assertFalse(target.exists())

    def test_reject_links_and_paths_outside_allowlist(self):
        with self.assertRaises(ValueError):
            self.trial(self.stage, "--output", "views/../../secret.png")
        (self.work / "src/fake.py").symlink_to(self.src)
        with self.assertRaises(ValueError):
            self.trial(self.stage)
        self.assertFalse(self.stage.exists())

    def test_failed_render_and_mutated_source(self):
        def fail(cwd, blender, argv, log, *_):
            log.write_text("trace")
            raise ValueError("render error")
        with patch.object(checkpoint.inspection, "local", fail), self.assertRaisesRegex(ValueError, "render error"):
            self.trial(self.stage)
        result = read(self.stage / "result.json")
        self.assertEqual(result["error"], "render error")
        self.assertEqual(result["log"], sha(self.stage / "run.log"))

        def rewrite(cwd, *args):
            self.render(cwd, *args)
            (cwd / "src/build.py").write_text("edited during render")
        with patch.object(checkpoint.inspection, "local", rewrite), self.assertRaisesRegex(ValueError, "输入被改写"):
            self.trial(self.root / "02")
        self.assertEqual(self.src.read_text(), "first")
        self.assertFalse((self.root / "02/output").exists())

    def author(self):
        work = self.run_dir / "work/v0"
        shutil.copytree(self.work, work)
        return work

    def test_save_source_before_delivery_and_branch(self):
        work = self.author()
        (work / "scene.blend").write_text("old scene")
        (work / "studies").mkdir()
        (work / "studies/local.py").write_text("private")
        before = manifest(self.run_dir)
        with patch.object(checkpoint.inspection, "local") as renderer:
            self.command("save", self.run_dir, "v0", self.stage, "--note", "中间稿")
            renderer.assert_not_called()
        self.assertEqual(before, manifest(self.run_dir))
        record, outputs = checkpoint.verify(self.stage, inputs_only=True)
        self.assertEqual(outputs, {})
        self.assertEqual(record["kind"], "source")
        self.assertEqual(set(record["files"]), {"src/build.py", "ref/001.jpg"})
        target = self.root / "restored"
        with self.assertRaisesRegex(ValueError, "inputs-only"):
            self.command("restore", self.stage, target)
        self.assertFalse(target.exists())
        for sub in ("child", "input/nested"):
            with self.assertRaisesRegex(ValueError, "已有快照"):
                self.command("save", self.run_dir, "v0", self.stage / sub, "--note", "重叠", "--parent", self.stage)
            self.assertFalse((self.stage / sub).exists())
        self.command("restore", self.stage, target, "--inputs-only")
        self.assertEqual(manifest(target), record["files"])
        second = self.root / "second"
        (work / "src/build.py").write_text("new")
        self.command("save", self.run_dir, "v0", second, "--parent", self.stage, "--note", "调整")
        self.assertEqual(read(second / "input.json")["changed"], ["src/build.py"])
        with patch.object(checkpoint.inspection, "local", self.render):
            self.trial(self.root / "03", "--parent", second)
        (self.stage / "input.json").write_text(json.dumps({**record, "note": "altered"}))
        with self.assertRaisesRegex(ValueError, "源码快照记录"):
            checkpoint.verify(self.stage, inputs_only=True)

    def test_source_save_for_study_preserves_historical_revision(self):
        work = self.author()
        source, pack = self.root / "source", self.root / "pack"
        source.mkdir()
        (source / "README.md").write_text("Inspect")
        (source / "compare.py").write_text("raise RuntimeError")
        digest = capabilities.pack(source, pack, "compare", "tool", "对照", ["README.md", "compare.py"], [])
        case = read(self.run_dir / "case.json")
        case["templates"]["author"] = ""
        case["capabilities"] = capabilities.freeze([(pack, digest)], self.run_dir / "author-input",
                                                     case["inputs"], case["templates"])
        (self.run_dir / "case.json").write_text(json.dumps(case))
        (self.run_dir / "case.sha256").write_text(sha(self.run_dir / "case.json"))
        key = "studies/ref/001"
        study = work / key
        (study / "source/src").mkdir(parents=True)
        (study / "source/src/build.py").write_text("history")
        (study / "views").mkdir()
        (study / "views/front.png").write_bytes(b"frame")
        receipt = dict(inputs={**case["inputs"], "tools/capabilities/compare/compare.py": sha(source / "compare.py"),
                               "views/front.png": sha(study / "views/front.png")},
                       outputs={f"{key}/{k}": v for k, v in manifest(study).items()},
                       snapshots={"views/front.png": key + "/views/front.png"},
                       source_files=manifest(study / "source"),
                       scene_sha256={"scene.blend": "1"*64, "neutral.blend": "2"*64})
        save(study / "receipt.json", receipt)
        captured = capabilities.verify_study(work, key, case, None)
        self.assertEqual(captured["archived_source_files"], 1)
        self.assertNotIn("snapshot_source_matches", captured)
        self.assertNotIn("snapshot_scene_matches", captured)
        with self.assertRaisesRegex(ValueError, "不能重复"):
            self.command("save", self.run_dir, "v0", self.root / "unsafe", "--note", "拒收",
                         "--study", "studies/missing", "--study", key)
        with self.assertRaisesRegex(ValueError, "不能重复"):
            self.command("save", self.run_dir, "v0", self.root / "unsafe", "--note", "拒收",
                         "--study-root", "studies/missing", "--study-root", "studies/other", "--study", key)
        nested = work / "studies/variant"
        shutil.copytree(study, nested / key)
        trial = self.root / "nested"
        self.command("save", self.run_dir, "v0", trial, "--note", "分支", "--study", key,
                     "--study-root", "studies/variant")
        copy, _ = checkpoint.verify(trial, inputs_only=True)
        self.assertEqual(copy["study_root"], "studies/variant")
        self.assertEqual(copy["receipt_sha256"], sha(study / "receipt.json"))
        self.assertEqual((trial / "input/src/build.py").read_text(), "history")
        (work / "studies/link").symlink_to(nested, target_is_directory=True)
        for rel in ("studies/link", "../work", "studies/../studies/variant", "", str(nested)):
            with self.subTest(name=rel), self.assertRaises(ValueError):
                self.command("save", self.run_dir, "v0", self.root / "unsafe", "--note", "拒收", "--study", key,
                             "--study-root", rel)
        with self.assertRaisesRegex(ValueError, "需要 --study"):
            self.command("save", self.run_dir, "v0", self.root / "unsafe", "--note", "拒收",
                         "--study-root", "studies/variant")
        self.assertFalse((self.root / "unsafe").exists())
        self.command("save", self.run_dir, "v0", self.stage, "--note", "旧图", "--study", key)
        record, _ = checkpoint.verify(self.stage, inputs_only=True)
        self.assertEqual(record["receipt_sha256"], sha(study / "receipt.json"))
        self.assertEqual((self.stage / "input/src/build.py").read_text(), "history")
        self.assertEqual(set(record["files"]), {"src/build.py", "ref/001.jpg"})
        scene = work / "scene.blend"
        scene.write_bytes(b"stage")
        receipt["inputs"]["scene.blend"] = receipt["scene_sha256"]["scene.blend"] = sha(scene)
        (study / "receipt.json").write_text(json.dumps(receipt))
        saved = self.root / "with_scene"
        self.command("save", self.run_dir, "v0", saved, "--note", "固定输入", "--study", key)
        self.assertFalse((saved / "input/scene.blend").exists())
        scene.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "固定场景"):
            self.command("save", self.run_dir, "v0", self.root / "wrong", "--note", "异版", "--study", key)
        scene.write_bytes(b"stage")
        (study / "source/src/build.py").write_text("forged")
        for bad in (key, "studies/../src", "/tmp", "studies"):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                self.command("save", self.run_dir, "v0", self.root / "bad", "--note", "拒收", "--study", bad)
        self.assertFalse((self.root / "bad").exists())

    def test_source_save_rejects_non_independent_input_and_destination(self):
        work = self.author()
        with self.assertRaises(ValueError):
            self.command("save", self.run_dir, "v0", work / "output", "--note", "错位")
        (work / "src/extra.py").hardlink_to(work / "src/build.py")
        with self.assertRaises(ValueError):
            self.command("save", self.run_dir, "v0", self.stage, "--note", "硬链接")
        self.assertFalse(self.stage.exists())
