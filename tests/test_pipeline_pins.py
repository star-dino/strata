"""用独立 CLI 进程检验无裁决底模的本地接续。"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from unittest.mock import patch

from PIL import Image

from strata import checkpoint
from strata.casefiles import REPO, load_case, sha, prepare


class Pins(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = self.tmp / "资料 库"
        self.name = "花园 初稿"
        self.source = self.tmp / "first.glb"
        self.source.write_bytes(b"glTF first")
        self.digest = sha(self.source)
        self.project = self.tmp / "project"
        self.cli("init", self.project)
        self.brief = self.project / "brief.md"
        self.brief.write_text("portrait")
        self.refs = self.project / "ref"
        self.refs.mkdir()
        Image.new("RGB", (8, 8)).save(self.refs / "ref.png")
        self.blender = self.tmp / "工具" / "blender"
        self.blender.parent.mkdir()
        self.blender.touch(mode=0o700)
        self.run_dir = self.tmp / "case"

    def cli(self, *args, ok=True):
        result = subprocess.run([REPO / "strata", *args], cwd=self.tmp, capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
        return result.stdout if ok else result.stderr

    def pin(self, ok=True):
        return self.cli("library", "pin", self.lib, self.name, self.source, "--sha256", self.digest, ok=ok)

    def prepare(self, *args, ok=True, history=False):
        return self.cli("prepare", self.project, self.run_dir, "--brief", self.brief, "--ref", self.refs,
                        "--blender", self.blender, "--codex", self.blender, "--size", "16x16",
                        "--model", "test", "--pinned-base", self.lib, self.name,
                        *([] if history else ["--no-layerfs"]), *args, ok=ok)

    def test_default_history_frozen_at_prepare(self):
        self.pin()
        binary = self.tmp / "bin/layerfs"
        daemon = self.tmp / "bundle/linux-x86_64/layerfs-daemon"
        for tool in (binary, daemon):
            tool.parent.mkdir(parents=True)
            tool.touch(mode=0o755)
        with patch.dict(os.environ, {"PATH": f"{binary.parent}:{os.environ['PATH']}",
                                     "XDG_CONFIG_HOME": str(self.tmp / "config")}):
            self.prepare(history=True)
        case = load_case(self.run_dir)
        self.assertEqual(case["runtime"]["layerfs"]["binary"], str(binary))
        self.assertIn("LayerFS 作者历史 已开启", self.cli("status", self.run_dir))

    def test_reopen_and_freeze(self):
        self.pin()
        self.pin(ok=False)
        self.assertEqual(self.lib.stat().st_mode & 0o077, 0)
        self.assertIn("只能指定一次", self.prepare("--pinned-base", self.lib, self.name, ok=False))
        self.assertEqual(json.loads(self.cli("library", "find", self.lib, self.name)), [])
        found = json.loads(self.cli("library", "locate", self.lib, self.name))
        self.assertEqual(found["sha256"], self.digest)
        self.prepare()
        self.source.unlink()
        self.cli("library", "locate", self.lib, self.name, ok=False)
        case = load_case(self.run_dir)
        self.assertNotIn("layerfs", case["runtime"])
        self.assertIn("LayerFS 作者历史 已关闭", self.cli("status", self.run_dir))
        self.assertEqual(case["pinned_base"], found)
        self.assertEqual(case["inputs"]["assets/base.glb"], self.digest)
        self.assertNotIn(self.name, json.dumps(case["templates"], ensure_ascii=False))
        self.assertEqual(list((self.run_dir / "input/assets").iterdir()), [self.run_dir / "input/assets/base.glb"])

    def test_checkpoint_reopens_pinned_case_with_engineering_reference(self):
        self.pin()
        self.prepare("--engineering-ref", "1")
        self.source.unlink()
        (self.refs / "ref.png").unlink()
        case = load_case(self.run_dir)
        work = self.tmp / "work"
        (work / "src").mkdir(parents=True)
        (work / "src/build.py").write_text("# local stage")
        stage = self.tmp / "stage"

        def fake_render(cwd, blender, argv, log, *_):
            self.assertEqual(sha(cwd / case["asset"]), self.digest)
            self.assertFalse((cwd / "engineering-reference.png").exists())
            (cwd / "scene.blend").write_bytes(b"BLENDER")
            log.write_text("done")

        parser = argparse.ArgumentParser()
        checkpoint.configure(parser)
        args = parser.parse_args(["run", str(self.run_dir), str(work), str(stage),
                                  "--note", "接续原版", "--output", "scene.blend"])
        with patch.object(checkpoint.inspection, "local", fake_render):
            checkpoint.run(args)
        restored = self.tmp / "restored"
        self.cli("checkpoint", "restore", stage, restored, "--inputs-only")
        self.assertEqual(sha(restored / case["asset"]), self.digest)
        self.assertEqual(sha(restored / "ref/001.png"), case["inputs"]["ref/001.png"])
        self.assertFalse((restored / "scene.blend").exists())
        self.assertFalse((restored / "engineering-reference.png").exists())
        (self.run_dir / "engineering-reference.png").write_bytes(b"changed")
        args.stage = self.tmp / "invalid"
        with self.assertRaises(ValueError):
            checkpoint.run(args)
        self.assertFalse(args.stage.exists())

    def test_mismatch_and_conflicts(self):
        copy = self.tmp / "copy.glb"
        shutil.copyfile(self.source, copy)
        self.source.write_bytes(b"glTF other")
        self.pin(ok=False)
        self.source, other = copy, self.source
        self.pin()
        self.assertIn("冲突", self.prepare("--from-scratch", ok=False))
        self.assertIn("登记摘要", self.prepare("--base", other, ok=False))
        (self.project / "project.toml").write_text('[project]\nbase = "../first.glb"\n')
        self.assertIn("登记摘要", self.prepare(ok=False))
        self.assertFalse(self.run_dir.exists())
        self.prepare("--base", copy)
        self.source.write_bytes(b"glTF later")
        self.cli("library", "locate", self.lib, self.name, ok=False)

    def test_copy_changed_before_manifest(self):
        original = shutil.copyfile

        def change(src, dest):
            result = original(src, dest)
            if dest.parent.name == "ref":
                (dest.parent.parent / "assets/base.glb").write_bytes(b"glTF modified")
            return result

        with patch.object(shutil, "copyfile", change), self.assertRaisesRegex(ValueError, "登记摘要"):
            prepare(self.project, self.run_dir, self.brief, self.refs, self.source, "16x16", self.blender,
                    {"model": "test"}, pinned={"sha256": self.digest})
        self.assertFalse(self.run_dir.exists())

    def test_reject_alias_and_wrong_name(self):
        link = self.tmp / "alias"
        link.symlink_to(self.source)
        self.cli("library", "pin", self.lib, self.name, link, "--sha256", self.digest, ok=False)
        self.pin()
        (self.lib / self.name).rename(self.lib / "renamed")
        self.cli("library", "locate", self.lib, "renamed", ok=False)
        self.cli("library", "locate", self.lib, "..", ok=False)
