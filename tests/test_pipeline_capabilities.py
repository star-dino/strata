"""可选作者材料的白名单、版本和适用条件。"""
import json
from pathlib import Path
import tempfile
import unittest

from strata import capabilities as caps
from strata import casefiles as cf


class Packs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="静帧 工具 ")))
        self.src = self.root / "来件"
        self.dst = self.root / "库" / "对照"
        self.src.mkdir()
        (self.src / "README.md").write_text("Check local views.")
        (self.src / "check.py").write_text("raise RuntimeError('do not import')")
        (self.src / "unselected.json").write_text("private")
        self.args = [self.src, self.dst, "check", "tool", "对照", ["README.md", "check.py"], []]

    def test_allowlist(self):
        digest = caps.pack(*self.args)
        record = caps.inspect(self.dst)
        self.assertEqual(set(record["files"]), {"README.md", "check.py"})
        self.assertEqual(digest, caps._digest(record))
        self.assertNotIn(str(self.root), json.dumps(record, ensure_ascii=False))
        with self.assertRaises(ValueError):
            caps.pack(*self.args)
        alias = self.root / "alias"
        alias.hardlink_to(self.dst / "payload/check.py")
        with self.assertRaises(ValueError):
            caps.inspect(self.dst)
        alias.unlink()
        (self.dst / "payload/anything.json").touch()
        with self.assertRaises(ValueError):
            caps.inspect(self.dst)

    def test_reject_untrusted_names_and_links(self):
        (self.src / "sym").symlink_to(self.src)
        (self.src / "hard.py").hardlink_to(self.src / "check.py")
        for bad in ["../else.py", "/else.py", "a/../../x.md", "./note.md", "a//x.md", "x\\y.md",
                    "secret.json", "run.events.jsonl", "auth.json", ".agents/other.md", "AGENTS.md",
                    "hard.py", "sym/README.md", "README.md"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                caps.pack(*self.args[:5], ["README.md", bad], [])
            self.assertFalse(self.dst.exists())
        for name in ("../x", "bad name", "a/b", "foo\n", "A", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                caps.pack(self.src, self.dst, name, "guide", "提示", ["README.md"], [])
        with self.assertRaisesRegex(ValueError, "类型"):
            caps.pack(self.src, self.dst, "tips", "guide", "提示", ["README.md", "check.py"], [])

    def test_binding_and_duplicate_guards(self):
        bind = ("ref/002.jpg", "a"*64)
        for entries in [([bind, bind]), [("../file", "b"*64)], [("assets/base.blend", "foo")]]:
            with self.assertRaises(ValueError):
                caps.pack(*self.args[:-1], entries)
        digest = caps.pack(*self.args[:-1], [bind])
        record = caps.inspect(self.dst)
        with self.assertRaisesRegex(ValueError, "重复"):
            caps.selected([record, record], dict([bind]))
        for wrong in ({}, {"ref/002.jpg": "f"*64}):
            with self.assertRaisesRegex(ValueError, "不适用"):
                caps.selected([record], wrong)
        with self.assertRaisesRegex(ValueError, "摘要"):
            caps.freeze([(self.dst, "0"*64)], self.root / "copy", dict([bind]), {})
        (self.dst / "payload/check.py").write_text("changed")
        with self.assertRaises(ValueError):
            caps.freeze([(self.dst, digest)], self.root / "copy", dict([bind]), {})
        self.assertFalse((self.root / "copy").exists())

    def test_study_links_tool_code_to_its_own_reference(self):
        first, second = "ref/001.jpg", "ref/002.jpg"
        refs = {first: "a"*64, second: "b"*64}
        caps.pack(*self.args[:-1], [(first, refs[first])])
        tool = caps.inspect(self.dst)
        skill = dict(tool, kind="skill", name="technique", files={"SKILL.md": "c"*64, "check.py": "d"*64})
        other = dict(tool, name="detail", bind={second: refs[second]})
        upper = dict(other, name="upper", files={"README.md": "e"*64, "probe.PY": "f"*64})
        case = dict(inputs=refs, capabilities=[tool, skill, other, upper])
        key = "studies/comparison"
        folder = self.root / key
        view = "views/test.png"
        (folder / "views").mkdir(parents=True)
        (folder / view).write_bytes(b"study")
        digest = cf.sha(folder / view)
        copy = f"{key}/{view}"

        def check(records, references):
            files = {caps.prefix(r) + name: value for r in records
                     for name, value in r["files"].items() if name.lower().endswith(".py")}
            data = dict(inputs={**files, **references, view: digest},
                        snapshots={view: copy}, outputs={copy: digest})
            (folder / "receipt.json").write_text(json.dumps(data))
            caps.verify_study(self.root, key, case, {})

        check([tool, skill], {first: refs[first]})
        check([tool, other], refs)
        check([upper], {second: refs[second]})
        for records, selected in [([skill], refs), ([tool], {second: refs[second]}),
                                  ([tool, upper], {first: refs[first]}),
                                  ([tool, other], {first: refs[first]})]:
            with self.subTest(selected=selected, records=records), self.assertRaises(ValueError):
                check(records, selected)
        tool["bind"] = refs.copy()
        check([tool], {second: refs[second]})
        tool["bind"] = {}
        check([tool], {first: refs[first]})

    def test_study_matches_frozen_and_historical_images(self):
        caps.pack(*self.args)
        work = self.root / "work"
        key = "studies/check/001"
        folder = work / key
        (folder / "views").mkdir(parents=True)
        (work / "views").mkdir()
        current = work / "views/left45.png"
        saved = folder / "views/left45.png"
        saved.write_bytes(b"left")
        current.write_bytes(saved.read_bytes())
        tool = "tools/capabilities/check/check.py"
        case = {"inputs": {"ref/001.jpg": "a"*64}, "capabilities": [caps.inspect(self.dst)]}
        copy = f"{key}/views/left45.png"
        data = {"inputs": {tool: {"sha256": caps.author_files(case)[tool]},
                           "ref/001.jpg": "a"*64, "views/left45.png": cf.sha(current)},
                "outputs": {copy: cf.sha(saved)}, "snapshots": {"views/left45.png": copy}}
        receipt = folder / "receipt.json"
        cf.save(receipt, data)

        def check(directory=key):
            result = caps.verify_study(work, directory, case, {})
            return result["current_view_matches"]["views/left45.png"]

        self.assertTrue(check())
        current.write_bytes(b"revised")
        self.assertFalse(check())
        current.unlink()
        self.assertIsNone(check())
        current.symlink_to(saved)
        with self.assertRaisesRegex(ValueError, "链接"):
            check()
        current.unlink()
        (work / "studies/alias").symlink_to(folder)
        for path in ("studies/alias", "studies/../check", str(folder), "studies", "studies/./other"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                check(path)
        for field, altered in [
            ("inputs", {**data["inputs"], "ref/001.jpg": "b"*64}),
            ("inputs", {**data["inputs"], tool: "c"*64}),
            ("inputs", {**data["inputs"], "../outside": None}),
            ("snapshots", {"views/left45.png": f"{key}/views/right45.png"}),
            ("outputs", {"../outside": "x"}),
            ("outputs", {}),
        ]:
            receipt.write_text(json.dumps({**data, field: altered}))
            with self.subTest(field=field), self.assertRaises(ValueError):
                check()
        receipt.write_text(json.dumps(data))
        saved.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "产物"):
            check()
        saved.write_bytes(b"left")
        source = folder / "source/src/build.py"
        source.parent.mkdir(parents=True)
        source.write_text("# candidate")
        data.update(source_files={"src/build.py": cf.sha(source)},
                    scene_sha256={"scene.blend": "e"*64, "neutral.blend": "b"*64})
        data["outputs"][key + "/source/src/build.py"] = cf.sha(source)
        receipt.write_text(json.dumps(data))
        final = {"src/build.py": cf.sha(source), "scene.blend": "e"*64}
        observed = caps.verify_study(work, key, case, final)
        self.assertTrue(observed["snapshot_scene_matches"] and observed["snapshot_source_matches"])
        historical = caps.verify_study(work, key, case, {})
        self.assertFalse(historical["snapshot_scene_matches"] or historical["snapshot_source_matches"])
        data["source_files"]["src/build.py"] = "a"*64
        receipt.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "源码"):
            check()
