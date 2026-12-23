"""离线验证多角度图的匿名配对和独立授权。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from strata.dispatch import pack, verify_pack
from strata.dispatch.package import EPOCH, validate_views


class ViewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="多视图 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.refs = self.root / "参考"
        self.refs.mkdir()
        Image.new("RGB", (2, 8)).save(self.refs / "original.png")
        self.work = self.root / "匿名"
        self.mapping = self.root / "私有.json"
        self.versions = {}
        self.views = {}
        for i, version in enumerate(("初稿", "返修")):
            folder = self.root / version
            folder.mkdir()
            self.versions[version] = folder / "main.png"
            Image.new("RGB", (6, 6), (i, 0, 0)).save(self.versions[version])
            self.views[version] = {}
            for j, name in enumerate(("front", "left45")):
                source = folder / f"private-{name}.png"
                self.views[version][name] = source
                info = PngImagePlugin.PngInfo()
                info.add_text("Camera", "private")
                info.add_itxt("File", str(source))
                Image.new("RGBA", (8, 3 + j), (i, j, 42, 127)).save(source, pnginfo=info)

    def build(self):
        return pack(self.refs, self.versions, self.work, self.mapping, views=self.views)

    def test_pair_uses_one_label_order_and_strips_metadata(self):
        self.views["返修"] = dict(reversed(self.views["返修"].items()))
        for bit, first in enumerate(self.versions):
            with self.subTest(first=first):
                self.work = self.root / f"匿名{bit}"
                self.mapping = self.root / f"私有{bit}.json"
                with patch("strata.dispatch.package.secrets.randbelow", return_value=bit):
                    record = self.build()
                names = iter(("left45", "front"))
                self.assertEqual(verify_pack(self.work, self.mapping, views=names), record)
                self.assertEqual(set(record), {"labels", "files", "sha256"})
                self.assertEqual(record["labels"]["A"], first)
                self.assertEqual(set(record["files"]), {
                    "A.png", "B.png", "ref/001.png",
                    "A/front.png", "A/left45.png", "B/front.png", "B/left45.png",
                })
                for label, version in record["labels"].items():
                    self.assertEqual(record["files"][f"{label}.png"]["source"], str(self.versions[version]))
                    for name, source in self.views[version].items():
                        key = f"{label}/{name}.png"
                        self.assertEqual(record["files"][key]["source"], str(source))
                        with Image.open(self.work / key) as public, Image.open(source) as original:
                            self.assertEqual(public.size, original.size)
                            self.assertEqual(public.tobytes(), original.tobytes())
                            self.assertFalse(public.info)
                self.assertEqual({p.stat().st_mtime for p in self.work.rglob("*")}, {EPOCH})

    def test_allowlist_is_required_even_for_one_version(self):
        del self.versions["返修"], self.views["返修"]
        record = self.build()
        self.assertEqual(set(record["files"]), {"A.png", "A/front.png", "A/left45.png", "ref/001.png"})
        with self.assertRaises(ValueError):
            verify_pack(self.work, self.mapping)
        for names in (["front"], ["front", "right"], ["front", "left45", "back"],
                      ["front", "front", "left45"], ["front", "../left45"]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                verify_pack(self.work, self.mapping, views=names)
        self.assertEqual(verify_pack(self.work, self.mapping, views={"front", "left45"}), record)

    def test_name_rules_and_empty_views(self):
        names = ("a", "left_45-back", "b" * 32)
        self.assertEqual(validate_views(iter(names)), names)
        for bad in (None, "front", ["front", "front"], [None], [1], [[]], [""], ["a" * 33],
                    ["Front"], ["前"], ["1a"], ["_a"], ["a.b"], ["a\n"], ["a/b"], ["../x"], ["/tmp"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_views(bad)
        self.views = {v: {} for v in self.versions}
        record = self.build()
        self.assertEqual(set(record["files"]), {"A.png", "B.png", "ref/001.png"})
        self.assertEqual(verify_pack(self.work, self.mapping), record)
        with self.assertRaises(ValueError):
            verify_pack(self.work, self.mapping, views=["front"])

    def test_invalid_inputs_publish_nothing(self):
        group = self.views["初稿"]
        link = self.root / "alias"
        link.symlink_to(group["front"])
        wrong = self.root / "other.png"
        Image.new("RGB", (8, 4)).save(wrong)
        cases = [
            {}, {"初稿": group}, {**self.views, "多余": group},
            {"初稿": group, "返修": ["front"]}, {"初稿": group, "返修": {"front": wrong}},
            {v: {"../escape": wrong} for v in self.versions},
        ]
        for path in (wrong, link, self.work / "A.png", None):
            cases.append({"初稿": group, "返修": {**group, "front": path}})
        for bad in cases:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pack(self.refs, self.versions, self.work, self.mapping, views=bad)
            self.assertFalse(self.work.exists())
            self.assertFalse(self.mapping.exists())
        Image.new("I;16", (8, 3)).save(group["front"])
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.work.exists())
        self.assertFalse(self.mapping.exists())

    def test_private_mapping_must_be_outside_and_unlinked(self):
        with self.assertRaises(ValueError):
            pack(self.refs, self.versions, self.work, self.work / "A/private.json", views=self.views)
        link = self.root / "alias"
        link.symlink_to(self.root)
        with self.assertRaises(ValueError):
            pack(self.refs, self.versions, self.work, link / "private.json", views=self.views)
        self.assertFalse((self.root / "private.json").exists())
        self.build()
        hidden = self.work / "A/private.json"
        self.mapping.rename(hidden)
        with self.assertRaises(ValueError):
            verify_pack(self.work, hidden, views=["front", "left45"])

    def test_forbid_extra_paths_mutations_and_links(self):
        self.build()
        names = ("front", "left45")

        def rejected():
            with self.assertRaises(ValueError):
                verify_pack(self.work, self.mapping, views=names)

        extra = self.work / "A/back.png"
        extra.touch()
        rejected()
        extra.unlink()
        image = self.work / "B/left45.png"
        os.utime(image, (1, 1))
        rejected()
        os.utime(image, (EPOCH, EPOCH))
        alias = self.root / "same.png"
        alias.hardlink_to(image)
        rejected()
        alias.unlink()
        image.rename(alias)
        rejected()
        image.symlink_to(alias)
        rejected()
        image.unlink()
        alias.rename(image)
        verify_pack(self.work, self.mapping, views=names)
        image.write_bytes((self.work / "A/left45.png").read_bytes())
        os.utime(image, (EPOCH, EPOCH))
        rejected()
