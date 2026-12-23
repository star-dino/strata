"""配置只在 prepare 时解析。无需真实的 Blender 和 Codex。"""
import argparse
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from strata import settings


class Config(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        self.enterContext(patch.dict(os.environ, {"XDG_CONFIG_HOME": directory, "PATH": str(self.root / "bin")}))
        self.binary = self.make_layerfs(self.root)
        self.machine = self.root / "strata/machine.toml"
        self.machine.parent.mkdir()
        for name in ("blender", "codex"):
            (self.root / name).touch(mode=0o755)
        self.machine.write_text("""
[tools]
blender = "../blender"
codex = "../codex"
[model]
name = "machine-model"
reasoning_effort = "medium"
[resources]
gpu_lock = "shared lock"
""")
        self.project = self.root / "project"
        self.project.mkdir()
        self.config = self.project / "project.toml"
        self.config.write_text("""
[project]
brief = "brief.md"
ref = "pictures"
base = "base.glb"
[render]
width = 300
height = 400
[budget]
author_minutes = 8
review_minutes = 4
""")
        self.args = argparse.Namespace(project=self.project, machine=None, model=None, effort=None,
            size=None, max_channel_delta=None, author_minutes=None, review_minutes=None, brief=None, ref=None, base=None,
            blender=None, codex=None, gpu_lock=None)

    def make_layerfs(self, root):
        for name in ("bin/layerfs", "bundle/linux-x86_64/layerfs-daemon"):
            path = root / name
            path.parent.mkdir(parents=True)
            path.touch(mode=0o755)
        return root / "bin/layerfs"

    def test_layerfs_selection(self):
        def binary():
            return settings.resolve(self.args)[-1]["layerfs"]["binary"]

        self.assertEqual(binary(), str(self.binary))
        self.binary.unlink()
        with self.assertRaisesRegex(ValueError, "--no-layerfs"):
            binary()
        other = self.make_layerfs(self.root / "other")
        self.machine.write_text(self.machine.read_text().replace("[tools]", '[tools]\nlayerfs = "../other/bin/layerfs"'))
        self.assertEqual(binary(), str(other))
        self.args.layerfs = self.make_layerfs(self.root / "cli")
        self.assertEqual(binary(), str(self.args.layerfs))
        self.args.layerfs = None
        other.unlink()
        self.args.no_layerfs = True
        self.assertNotIn("layerfs", settings.resolve(self.args)[-1])

    def test_precedence_and_relative_paths(self):
        brief, ref, base, size, blender, runtime = settings.resolve(self.args)
        self.assertEqual((brief, ref, base), tuple(self.project / name for name in
                                                  ("brief.md", "pictures", "base.glb")))
        self.assertEqual((size, blender), ("300x400", self.root / "blender"))
        self.assertEqual(runtime.pop("layerfs")["binary"], str(self.binary))
        self.assertEqual(runtime, dict(model="machine-model", effort="medium",
            max_channel_delta=1, author_seconds=480, review_seconds=240, codex=str(self.root / "codex"),
            gpu_lock=str(self.machine.parent / "shared lock")))
        self.config.write_text(self.config.read_text() + '\n[model]\nname = "project-model"\n')
        self.assertEqual(settings.resolve(self.args)[-1]["model"], "project-model")
        self.args.model, self.args.size, self.args.review_minutes = "cli-model", "64x64", 2
        self.args.gpu_lock = self.root / "gpu.lock"
        *_, size, blender, runtime = settings.resolve(self.args)
        self.assertEqual((size, runtime["model"], runtime["review_seconds"]), ("64x64", "cli-model", 120))
        self.assertEqual(runtime["gpu_lock"], str(self.args.gpu_lock))

    def test_explicit_machine_and_no_implicit_model(self):
        self.args.machine = self.root / "another.toml"
        with self.assertRaises(FileNotFoundError):
            settings.resolve(self.args)
        self.args.machine.touch()
        with self.assertRaisesRegex(ValueError, "--model"):
            settings.resolve(self.args)

    def test_project_cannot_supply_host_tools_or_credentials(self):
        for table in ('[tools]\ncodex = "./other"', '[tools]\nlayerfs = "./other"', '[resources]\ngpu_lock = "file"',
                      '[model]\napi_key = "example"', '[render]\nwidth = true'):
            self.config.write_text(table)
            with self.assertRaises(ValueError):
                settings.resolve(self.args)

    def test_channel_limit(self):
        original = self.config.read_text()
        for value in ("true", "2.5", "-1", "256"):
            self.config.write_text(original.replace("width =", f"max_channel_delta = {value}\nwidth ="))
            with self.assertRaisesRegex(ValueError, "max_channel_delta"):
                settings.resolve(self.args)
        self.config.write_text(original.replace("width =", "max_channel_delta = 5\nwidth ="))
        self.assertEqual(settings.resolve(self.args)[-1]["max_channel_delta"], 5)
        self.args.max_channel_delta = 0
        self.assertEqual(settings.resolve(self.args)[-1]["max_channel_delta"], 0)
        self.args.max_channel_delta = -1
        with self.assertRaisesRegex(ValueError, "max_channel_delta"):
            settings.resolve(self.args)

    def test_scratch_conflict(self):
        self.args.from_scratch = True
        with self.assertRaisesRegex(ValueError, "冲突"):
            settings.resolve(self.args)
        self.config.write_text(self.config.read_text().replace('base = "base.glb"', ''))
        self.assertIsNone(settings.resolve(self.args)[2])
        self.args.from_scratch = False
        with self.assertRaisesRegex(ValueError, "--base"):
            settings.resolve(self.args)
        self.args.from_scratch, self.args.base = True, self.root / "mesh"
        with self.assertRaisesRegex(ValueError, "冲突"):
            settings.resolve(self.args)

    def test_invalid_overrides(self):
        for key, value in (("author_minutes", 0), ("author_minutes", 61), ("review_minutes", 21),
                           ("effort", "unknown"), ("model", "invalid model")):
            with self.subTest(key=key), patch.object(self.args, key, value), self.assertRaises(ValueError):
                settings.resolve(self.args)
