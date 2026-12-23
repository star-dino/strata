"""只用本地假渲染器核对审核视角和冻结边界。"""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image

from strata import inspection, review_views
from strata.casefiles import manifest, read, save, sha


class ViewRenderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.version = root / "run/v0"
        self.package = self.version / "inspection-views"
        self.camera = root / "run/inspection-source/views.py"
        self.scene = self.version / "snapshot/scene.blend"
        self.blender = root / "bin/blender"
        inputs = root / "run/input"
        self.tool = inputs / "tools/scene.py"
        for p in (self.blender, self.camera, self.scene, self.tool, inputs / "tools/blender.sh",
                  inputs / "ref/001.png", inputs / "tools/image.py", self.version / "snapshot/src/build.py"):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(p.name)
        save(self.version / "snapshot.json", {"files": manifest(self.version / "snapshot")})
        self.case = dict(blender=str(self.blender.parent), blender_sha256=sha(self.blender),
                         inputs=manifest(inputs), runtime={}, size=[16, 24],
                         review_views=["left45", "side_1"], review_camera_sha256=sha(self.camera))
        self.cancel = threading.Event()
        self.local = self.enterContext(patch.object(inspection, "local", side_effect=self.render))

    def build(self):
        return review_views.build(self.version, self.case, 123, self.cancel)

    def render(self, work, blender, args, log, deadline, cancel, config):
        self.assertEqual((blender, args, deadline, cancel, config),
                         (self.blender.parent, ["run", "src/views.py"], 123, self.cancel, self.case["runtime"]))
        self.assertEqual(set(manifest(work)), {"scene.blend", "src/views.py", "tools/scene.py", "tools/blender.sh"})
        self.assertFalse(log.is_relative_to(work))
        log.write_text("trace")
        (work / "neutral.blend").touch()
        (work / "views").mkdir()
        for i, name in enumerate(self.case["review_views"]):
            image = Image.new("RGB", (4 + i, 4))
            image.putpixel((0, 0), (255, 0, 0))
            image.save(work / "views" / f"{name}.png")

    def test_optional_and_missing(self):
        self.assertEqual(review_views.build(self.version, {}, 0, None), {})
        self.assertEqual(review_views.verify(self.version, {"review_views": []}), {})
        self.assertFalse(self.package.exists())
        with self.assertRaises(ValueError):
            review_views.verify(self.version, self.case)
        for names in ([], "side", ["left", "left"], ["../outside"], ["Left"], ["a" * 33]):
            with self.assertRaises(ValueError):
                review_views.build(self.version, dict(self.case, review_views=names), 0, None)
        self.local.assert_not_called()

    def test_missing_package_after_review_is_never_rebuilt(self):
        for role in ("visual", "compare"):
            job = self.version / role
            job.mkdir()
            for name in ("package", "private.json", "1", "2", "probe-1.json"):
                path = job / name
                path.touch()
                with self.subTest(path=path), self.assertRaises(ValueError):
                    self.build()
                path.unlink()
        self.local.assert_not_called()

    def test_freeze_once_and_verify(self):
        original = manifest(self.version / "snapshot")
        paths = self.build()
        self.assertEqual(paths, {n: self.package / "views" / f"{n}.png" for n in self.case["review_views"]})
        self.assertEqual(self.build(), paths)
        self.assertEqual(review_views.verify(self.version, self.case), paths)
        self.assertEqual(set(manifest(self.package)),
                         {"views/left45.png", "views/side_1.png", "views.py", "receipt.json", "run.log"})
        self.assertEqual(manifest(self.version / "snapshot"), original)
        self.local.assert_called_once()

    def test_blender_is_checked_only_for_new_renders(self):
        original = self.blender.read_bytes()
        self.blender.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Blender"):
            self.build()
        self.local.assert_not_called()
        self.blender.write_bytes(original)
        paths = self.build()
        self.blender.unlink()
        self.assertEqual(review_views.verify(self.version, self.case), paths)
        self.assertEqual(self.build(), paths)
        self.local.assert_called_once()

    def test_changed_inputs_or_frozen_evidence_are_never_replaced(self):
        paths = self.build()
        for path in (self.scene, self.tool, self.camera, self.package / "run.log",
                     self.package / "views.py", self.package / "receipt.json", paths["left45"]):
            with self.subTest(path=path):
                data = path.read_bytes()
                path.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    self.build()
                path.write_bytes(data)
        paths["side_1"].write_bytes(paths["left45"].read_bytes())
        with self.assertRaises(ValueError):
            self.build()
        paths["side_1"].unlink()
        with self.assertRaises(ValueError):
            self.build()
        self.local.assert_called_once()

    def test_bad_outputs_or_mutated_copy(self):
        def link_dir(work):
            (work / "views").rename(work / "other")
            (work / "views").symlink_to("other")

        for alter in (lambda w: (w / "views/left45.png").unlink(),
                      lambda w: (w / "views/other.png").touch(),
                      lambda w: (w / "views/extra").mkdir(),
                      lambda w: (w / "alias").hardlink_to(w / "views/side_1.png"),
                      link_dir,
                      lambda w: Image.new("RGB", (4, 4)).save(w / "views/side_1.png"),
                      lambda w: Image.new("I;16", (4, 4)).save(w / "views/side_1.png"),
                      lambda w: (w / "scene.blend").write_text("changed"),
                      lambda w: (w / "src/views.py").write_text("changed")):
            def mutate(work, *args):
                self.render(work, *args)
                alter(work)
            self.local.side_effect = mutate
            with self.assertRaises(ValueError):
                self.build()
            self.assertFalse(self.package.exists())
        self.assertEqual(self.scene.read_text(), "scene.blend")

    def test_reject_source_and_destination_links(self):
        self.package.symlink_to(self.version / "missing")
        with self.assertRaises(ValueError):
            self.build()
        self.package.unlink()
        self.camera.parent.rename(self.version / "actual")
        self.camera.parent.symlink_to(self.version / "actual")
        with self.assertRaises(ValueError):
            self.build()
        self.local.assert_not_called()

    def test_failed_render_keeps_log_and_allows_explicit_retry(self):
        def fail(work, blender, args, log, *rest):
            log.write_text("failed")
            raise ValueError("stopped")
        self.local.side_effect = fail
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.build()
        self.assertFalse(self.package.exists())
        self.local.side_effect = self.render
        self.build()
        failed, = self.version.glob("inspection-views-failed-*")
        self.assertEqual((failed / "run.log").read_text(), "failed")
        self.assertEqual(read(failed / "receipt.json")["log"], sha(failed / "run.log"))
        self.assertEqual(self.local.call_count, 2)
