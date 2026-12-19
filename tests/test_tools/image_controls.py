# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=10"]
# ///
"""Synthetic PNG checks. All files live in a fresh temporary directory."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image
from PIL.PngImagePlugin import PngInfo

TOOL = Path(__file__).resolve().parents[2] / "src/strata/tools/image.py"
sys.path.insert(0, str(TOOL.parent))
from image import compare


class TestStill(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="验图 A ")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.png = self.folder / "原 图.png"
        self.base = Image.new("RGBA", (6, 4), (24, 50, 120, 255))
        self.base.putpixel((3, 2), (42, 20, 30, 255))
        meta = PngInfo()
        meta.add_text("Artist", "control")
        self.base.save(self.png, pnginfo=meta)

    def invoke(self, *args, fails=False):
        proc = subprocess.run(
            [sys.executable, TOOL, *args], cwd=self.folder, capture_output=True, text=True
        )
        if fails:
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("Traceback", proc.stderr)
        else:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

    def test_full_pixels(self):
        same = self.invoke(self.png, "--size", "6x4", "--compare", self.png)
        self.assertEqual(same["comparison"]["changed_pixels"], 0)
        copy = self.base.copy()
        copy.putpixel((5, 1), (24, 50, 119, 255))
        copy.putpixel((2, 2), (24, 50, 120, 251))
        copy.save(self.folder / "b.png")
        diff = self.invoke(self.png, "--compare", "b.png")
        self.assertEqual(compare(self.base, copy), diff["comparison"])
        self.assertEqual(diff["comparison"], {
            "changed_pixels": 2, "max_channel_delta": 4, "changed_box": [2, 1, 6, 3]
        })

    def test_crop_and_protection(self):
        before = self.png.read_bytes()
        for bad in (self.png, "old.png"):
            if bad != self.png:
                (self.folder / bad).symlink_to(self.png)
            self.invoke(self.png, "--crop", "1", "1", "3", "2", "--out", bad, fails=True)
        self.assertEqual(self.png.read_bytes(), before)
        self.invoke(self.png, "--crop", "4", "1", "3", "1", "--out", "bad.png", fails=True)
        self.invoke(self.png, "--crop", "2", "1", "3", "2", "--out", "detail.png")
        with Image.open(self.folder / "detail.png") as detail:
            self.assertNotIn("Artist", detail.info)
            self.assertEqual(detail.tobytes(), self.base.crop((2, 1, 5, 3)).tobytes())

    def test_reject_invalid(self):
        self.invoke(self.png, "--size", "4x6", fails=True)
        self.invoke("missing.png", fails=True)
        self.invoke(self.png, "--size", "abc", fails=True)
        bad = self.folder / "bad.png"
        for blob in [b"bad", self.png.read_bytes()[:-3]]:
            bad.write_bytes(blob)
            self.invoke(bad, fails=True)
        for mode in ("RGBA", "RGB", "I;16"):
            Image.new(mode, (3, 3)).save(bad)
            self.invoke(bad, fails=True)
        self.base.save(bad, save_all=True, append_images=[Image.new("RGBA", (6, 4))])
        self.invoke(bad, fails=True)


if __name__ == "__main__":
    unittest.main()
