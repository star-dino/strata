"""纯离线测试单版及成对审核包。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from strata.dispatch import pack, verify_pack


class PackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="匿名 比较 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ref = self.root / "参考"
        self.ref.mkdir()
        self.work = self.root / "审稿人"
        self.mapping = self.root / "私有" / "key.json"
        self.files = {"旧版": self.root / "author_v0.png", "返修": self.root / "repair1.png"}
        for i, source in enumerate(self.files.values()):
            meta = PngImagePlugin.PngInfo()
            meta.add_text("File", str(source))
            meta.add_text("Camera", "repair1")
            meta.add_itxt("Comment", "可识别作者")
            image = Image.new("RGBA", (41, 29), (32, 71, i, 255))
            image.putpixel((33, 15), (1, 45, 23, 77))
            image.save(source, pnginfo=meta, dpi=(300, 300))
            os.utime(source, (1000 + i, 1000 + i))
        (self.ref / "frames").mkdir()
        Image.new("RGB", (32, 18), "red").save(self.ref / "frames/private.jpg")
        (self.ref / "AGENTS.md").write_text("旧版说明")
        (self.ref / "archive.events.jsonl").write_text("旧版模型")
        Image.new("RGB", (8, 8), "cyan").save(self.ref / ".hidden.png")

    def build(self, versions=None):
        result = pack(self.ref, self.files if versions is None else versions, self.work, self.mapping)
        self.assertEqual(verify_pack(self.work, self.mapping), result)
        return result

    def test_single_ignores_sidecars_and_keeps_pixels(self):
        result = self.build({"返修": self.files["返修"]})
        self.assertEqual(result["labels"], {"A": "返修"})
        self.assertEqual(sorted(result["files"]), ["A.png", "ref/001.png"])
        self.assertNotIn("key.json", [p.name for p in self.work.rglob("*")])
        for name, row in result["files"].items():
            path = self.work / name
            with Image.open(path) as public, Image.open(row["source"]) as original:
                self.assertEqual(public.size, original.size)
                self.assertEqual(public.tobytes(), original.convert("RGBA").tobytes())
                self.assertFalse(public.info)
            self.assertNotIn(b"repair1", path.read_bytes())

    def test_both_random_orders_bind_the_right_source(self):
        for random_bit, first in enumerate(("旧版", "返修")):
            self.work = self.root / f"第 {random_bit} 包"
            self.mapping = self.root / f"私有 {random_bit}.json"
            with patch("strata.dispatch.package.secrets.randbelow", return_value=random_bit):
                result = self.build()
            self.assertEqual(result["labels"]["A"], first)
            for key, version in result["labels"].items():
                self.assertEqual(result["files"][f"{key}.png"]["source"], str(self.files[version]))
            mtimes = {p.stat().st_mtime_ns for p in self.work.rglob("*")}
            self.assertEqual(len(mtimes), 1)

    def test_stale_or_mutated_evidence_is_blocked(self):
        result = self.build()
        labels = result["labels"]
        labels["A"], labels["B"] = labels["B"], labels["A"]
        original = self.mapping.read_bytes()
        self.mapping.write_text(json.dumps(result))
        with self.assertRaises(ValueError):
            verify_pack(self.work, self.mapping)
        self.mapping.write_bytes(original)
        (self.work / "logs").mkdir()
        with self.assertRaises(ValueError):
            verify_pack(self.work, self.mapping)
        (self.work / "logs").rmdir()
        (self.work / "A.png").write_bytes((self.work / "B.png").read_bytes())
        with self.assertRaises(ValueError):
            verify_pack(self.work, self.mapping)

    def test_links_and_incompatible_sources(self):
        link = self.ref / "link"
        link.symlink_to(self.root)
        with self.assertRaises(ValueError):
            self.build()
        link.unlink()
        link.hardlink_to(self.files["旧版"])
        with self.assertRaises(ValueError):
            self.build()
        link.unlink()
        Image.new("RGB", (11, 30)).save(self.files["旧版"])
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.work.exists())
        self.assertFalse(self.mapping.exists())
        Image.new("I;16", (41, 29)).save(self.files["旧版"])
        with self.assertRaises(ValueError):
            self.build()
        with self.assertRaises(ValueError):
            self.build({})

    def test_exclusive_package_and_mapping(self):
        with self.assertRaises(ValueError):
            pack(self.ref, self.files, self.work, self.work / "inside.json")
        with self.assertRaises(ValueError):
            pack(self.ref, self.files, self.ref / "blinded", self.mapping)
        self.work.mkdir()
        existing = self.work / "用户文件"
        existing.write_text("别动")
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(existing.read_text(), "别动")
        self.mapping.write_text("先前映射")
        self.work = self.root / "未创建"
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertFalse(self.work.exists())
        self.assertEqual(self.mapping.read_text(), "先前映射")
