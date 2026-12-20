"""用假渲染器验证阶段边界，保留原工单。"""
import argparse
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from strata import checkpoint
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
