"""本地全链路仿真。使用小图、模拟命令与隔离记录，不连接模型。"""
from argparse import ArgumentParser
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from strata import base
from strata import briefs
from strata import capabilities as caps
from strata import casefiles as cf
from strata import checkpoint
from strata import dispatch
from strata import inspection
from strata import isolation
from strata import jobs
from strata import pipeline
from strata import reviews


def report(role):
    inspected = {"visual": ["A.png", "ref/001.png"], "compare": ["A.png", "B.png", "ref/001.png"],
                 "engineering": ["scene.blend", "src/build.py", "render.png", *inspection.CHECKS]}[role]
    return dict(inspected=inspected, summary="测试报告", evidence="sufficient",
                keep=["保留配色"], gaps=[], findings=[])


def still(path):
    image = Image.new("RGB", (30, 20), (8, 9, 10))
    image.putpixel((0, 0), (200, 100, 100))
    image.save(path)


class Trial(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(prefix="临时 静帧 ")
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        project = self.root / "新 项目"
        project.mkdir()
        for name in cf.TEMPLATES:
            shutil.copyfile(cf.ROOT / "core" / name.replace(".md", ".template.md"), project / name)
        (project / "其他说明.md").write_text("不导出")
        refs = self.root / "参考"
        refs.mkdir()
        still(refs / "假名.jpg")
        (refs / "README.md").write_text("不导出")
        still(refs / ".旧稿.png")
        brief = self.root / "需求"
        brief.write_text("画面目标")
        mesh = self.root / "base.glb"
        mesh.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00")
        blender = self.root / "工具" / "blender"
        blender.parent.mkdir()
        blender.touch(mode=0o755)
        # 带能力包或机位的工单会检查整个 CLI 挂载目录，保留真实的路径检查。
        self.cli = self.root / "模拟执行端"
        for name in ("bin/codex", "codex-path/rg"):
            tool = self.cli / name
            tool.parent.mkdir(parents=True)
            tool.touch(mode=0o755)
        self.run_dir = self.root / "证据"
        self.opts = (project, self.run_dir, brief, refs, mesh, "30x20", blender)
        self.stdout = redirect_stdout(StringIO())
        self.enterContext(self.stdout)
        self.opts += (dict(model="test-model", effort="medium", max_channel_delta=1, author_seconds=3600, review_seconds=1200,
                           gpu_lock=str(self.root / "gpu.lock"), codex=str(self.cli / "bin/codex")),)
        cf.prepare(*self.opts)
        self.case = cf.load_case(self.run_dir)
        self.v0 = self.run_dir / "v0"
        self.v1 = self.run_dir / "v1"
        self.launched = []
        self.received = {}
        self.mode = None
        self.enterContext(patch.object(isolation, "command", self.command))
        self.enterContext(patch.object(isolation, "probe", self.probe))
        lock = self.root / "gpu.lock"
        lock.touch()
        self.enterContext(patch.object(isolation, "LOCK", lock))
        self.enterContext(patch.object(inspection, "local", self.native))

    def probe(self, work, role=None, blender=None, config=None):
        cli = isolation.runtime((config or self.opts[-1])["codex"])
        return {"marker": "STRATA_ISOLATED " + isolation.fingerprint(work),
                "harness_sha256": cf.sha(cli / "bin/codex")}

    def native(self, work, blender, args, log, *unused):
        self.assertFalse((work / "ref").exists())
        self.assertFalse(list(work.glob("engineering-reference*.png")))
        log.write_text("模拟本机检查")
        if args == ["run", "src/views.py"]:
            self.assertEqual(set(cf.manifest(work)), {"tools/blender.sh", "tools/scene.py",
                                                        "scene.blend", "src/views.py"})
            (work / "views").mkdir()
            for name in ("front", "left45"):
                still(work / "views" / (name + ".png"))
        elif args[0] == "check":
            cf.save(work / "geometry.json", {"mode": "VIEWPORT", "objects": {"test": {}}})
        elif args[0] == "run":
            (work / "scene.blend").write_text("重建")
        else:
            still(work / args[-1])

    def command(self, work, role, blender, args, config, *, expected_marker=None, session):
        version = work.name if role == "author" else work.parent.parent.name
        marker = self.probe(work)["marker"]
        self.assertEqual(marker, expected_marker)
        self.launched.append((role, version))
        resumed = args[-3] == "resume"
        if resumed:
            key = args[-2]
            with isolation.session_file(session, key).open("a") as stream:
                stream.write('{}\n')
        else:
            key = str(uuid4())
            self.assertEqual(list(session.iterdir()), [])
            entry = {"type": "session_meta", "payload": {"id": key}}
            (session / f"rollout-test-{key}.jsonl").write_text(json.dumps(entry) + "\n")
        events = [{"type": "thread.started", "thread_id": key}, {"type": "turn.started"}]
        if self.mode == "transient":
            events.append({"type": "turn.failed", "error": {"message": "HTTP 503 Service unavailable"}})
        else:
            if role == "author":
                note = work / "HANDOFF.md"
                self.received[version] = note.read_text() if note.exists() else None
                if self.mode == "handoff":
                    note.write_text("私有交接 " + version)
                (work / "src").mkdir(exist_ok=True)
                (work / "src/build.py").write_text("test")
                (work / "scene.blend").write_text("模拟场景")
                if self.mode == "variant":
                    image = Image.new("RGBA", (30, 20), (20, 30, 40, 255))
                    image.putpixel((1, 0), (0, 0, 0, 128))
                    info = PngInfo()
                    info.add_text("File", "只在原图")
                    image.save(work / "render.png", pnginfo=info)
                elif self.mode != "no-still":
                    still(work / "render.png")
                (work / "studies").mkdir(exist_ok=True)
                (work / "studies/check.py").write_text("# local study")
                if self.mode == "resource":
                    for code in (1, 0):
                        events.append(dict(type="item.completed", item=dict(type="command_execution",
                            command="cat tools/capabilities/tips/README.md", exit_code=code)))
                answer = "模拟交付"
            else:
                data = report(role)
                if role in ("visual", "compare"):
                    data["inspected"] += [p for p in cf.manifest(work) if p.startswith(("A/", "B/"))]
                    if "A/left45.png" in data["inspected"]:
                        data["findings"].append(dict(file="A/left45.png", severity="P2", detail="转面细节"))
                if role == "engineering":
                    data["inspected"] += ["ref/" + f.name for f in (work / "ref").glob("*.png")]
                if role == "visual" and version == "v0":
                    data["findings"].append(dict(file="A.png", severity="P1", detail="额发遮眼"))
                if role == "compare" and self.mode == "both-sides":
                    data["findings"] = [dict(file="A.png", severity="P1", detail="A侧的眼尾变淡"),
                                        dict(file="B.png", severity="P1", detail="B侧的发顶压平")]
                elif role == "compare":
                    data["findings"].append(dict(file="B.png", severity="P2", detail="轮廓拐点"))
                if self.mode == "gap":
                    data.update(gaps=["无法核对"], evidence="incomplete")
                answer = json.dumps(data) if self.mode != "bad-json" else "无效"
                if self.mode != "no-view":
                    events.append({"type": "item.completed", "item": {"type": "tool_call", "tool": "view_image"}})
                events.append({"type": "item.completed", "item": {"type": "command_execution", "exit_code": 0}})
            events += [{"type": "item.completed", "item": {"type": "agent_message", "text": answer,
                        "phase": "final_answer"}}, {"type": "turn.completed"}]
        body = "\n".join(map(json.dumps, events))
        return [sys.executable, "-c", f"import sys; print({marker!r}, file=sys.stderr);print({body!r});sys.exit({int(self.mode == 'transient')})",
                f"STRATA_SESSION={session}", *(["STRATA_RESUME=1"] if resumed else []), *isolation.NAMESPACE, "bash", str(cf.ROOT / "sandbox.sh"), str(work), role,
                str(blender), "runtime", "python", "packages", "uv", "mock", *args]

    def test_capability_reference_overlap_and_retry(self):
        source = self.root / "资料"
        source.mkdir()
        (source / "README.md").write_text("Local tip")
        still(source / "tip.png")
        for folder, altered in [(self.opts[3] / "bad", False), (self.root / "changed", True),
                                (self.root / "normal", False)]:
            digest = caps.pack(source, folder, "example", "guide", "经验", ["README.md", "tip.png"], [])
            target = self.root / f"工单-{folder.name}"
            opts = [self.opts[0], target, *self.opts[2:]]
            if folder.parent == self.opts[3]:
                with self.assertRaisesRegex(ValueError, "重叠"):
                    cf.prepare(*opts, engineering_ref=1, packs=[(folder, digest)])
                self.assertFalse(target.exists())
                shutil.rmtree(folder)
                continue
            cf.prepare(*opts, packs=[(folder, digest)])
            case = cf.load_case(target)
            self.mode = "transient"
            original = dispatch.run

            def retry(*a, **kw):
                result = original(*a, **kw)
                if kw["evidence"].name == "1":
                    self.mode = None
                    work = target / "work/v0"
                    (work / "studies").mkdir()
                    (work / "studies/partial.md").touch()
                    if altered:
                        (work / "tools/capabilities/example/README.md").write_text("changed")
                return result

            with patch.object(dispatch, "run", retry):
                if altered:
                    with self.assertRaisesRegex(ValueError, "重试时作者材料"):
                        pipeline.author(target, case, "v0")
                    self.assertFalse((target / "v0/author/2").exists())
                else:
                    pipeline.author(target, case, "v0")
                    trace = caps.report(target, "v0")
                    self.assertEqual(trace["attempt"], "2")
                    self.assertEqual(trace["prior_attempt"]["state"], "failed")
                    self.assertEqual(trace["prior_attempt"]["resources"][0]["name"], "example")
                    probe = target / "v0/author/probe-2.json"
                    data = cf.read(probe)
                    del data["retry_files"]["studies/partial.md"]
                    probe.write_text(json.dumps(data))
                    with self.assertRaisesRegex(ValueError, "挂载记录"):
                        caps.report(target, "v0")

    def test_unfinished_report_keeps_failure_and_checks_both_attempts(self):
        self.mode = "transient"
        with self.assertRaises(ValueError):
            pipeline.author(self.run_dir, self.case, "v0")
        job = self.v0 / "author"
        saved = cf.manifest(self.run_dir)
        self.assertEqual(len(self.launched), 2)
        with self.assertRaises(ValueError):
            caps.report(self.run_dir, "v0")
        record = caps.report(self.run_dir, "v0", unfinished=True)
        self.assertFalse(record["delivered"])
        self.assertEqual(record["state"], "failed")
        self.assertEqual(record["events_sha256"], cf.sha(job / "2/run.events.jsonl"))
        self.assertEqual(record["attempt"], "2")
        self.assertEqual(record["prior_attempt"]["state"], "failed")
        with self.assertRaises(ValueError):
            reviews.verify_snapshot(self.v0, self.case)
        with self.assertRaises(ValueError):
            caps.report(self.run_dir, "v0", unfinished=True, study_root="studies/draft")
        self.assertEqual(saved, cf.manifest(self.run_dir))
        self.assertEqual(len(self.launched), 2)
        with pipeline.exclusive(self.run_dir), self.assertRaisesRegex(ValueError, "调度尚未结束"):
            caps.report(self.run_dir, "v0", unfinished=True)
        self.assertEqual(record, caps.report(self.run_dir, "v0", unfinished=True))
        for name in ("task.json", "author/1/run.events.jsonl", "author/2/status.json",
                     "author/2/run.events.jsonl", "author/probe-1.json"):
            path = self.v0 / name
            original = path.read_bytes()
            if name == "task.json":
                path.write_text(json.dumps(dict(cf.read(path), handoff="changed")))
            elif name.endswith("status.json"):
                path.write_text(json.dumps(dict(cf.read(path), state="running")))
            elif name.endswith("probe-1.json"):
                path.write_text(json.dumps({"marker": "changed"}))
            else:
                path.write_bytes(original + b"\n")
            with self.subTest(name=name), self.assertRaises(ValueError):
                caps.report(self.run_dir, "v0", unfinished=True)
            path.write_bytes(original)
        (self.v0 / "visual").mkdir()
        with self.assertRaisesRegex(ValueError, "无下游"):
            caps.report(self.run_dir, "v0", unfinished=True)

    def test_unfinished_report_rejects_success_even_without_snapshot(self):
        self.mode = "no-still"
        with self.assertRaises(FileNotFoundError):
            pipeline.author(self.run_dir, self.case, "v0")
        self.assertTrue(cf.read(self.v0 / "author/1/status.json")["ok"])
        self.assertFalse((self.v0 / "snapshot.json").exists())
        with self.assertRaisesRegex(ValueError, "终态"):
            caps.report(self.run_dir, "v0", unfinished=True)

    def test_multiview_review_and_repair(self):
        script = self.root / "camera.py"
        script.write_text("# approved views only")
        opts = dict(review_camera=(script, cf.sha(script)), review_views=["front", "left45"])
        run = self.root / "多机位"
        cf.prepare(self.opts[0], run, *self.opts[2:], **opts)
        case = cf.load_case(run)
        script.unlink()
        for label in ("v0", "v1"):
            version = run / label
            pipeline.author(run, case, label)
            reviews.review(version, case)
            self.assertFalse((run / "work" / label / "src/views.py").exists())
            decision = reviews.verify_decision(version, case)
            self.assertIn("inspection view left45.png", reviews.feedback(decision, False))
            self.assertNotIn("left45", (version / "engineering/1/prompt.txt").read_text())
            self.assertFalse((version / "engineering/package/views").exists())
            for role in set(reviews.roles(version)) - {"engineering"}:
                record = reviews.pictures(version, role, case)
                for key, v in record["labels"].items():
                    for name in case["review_views"]:
                        relative = f"{key}/{name}.png"
                        self.assertIn(relative, (version / role / "1/prompt.txt").read_text())
                        self.assertEqual(record["files"][relative]["source"],
                                         str(run / v / "inspection-views/views" / (name + ".png")))
        with self.assertRaisesRegex(ValueError, "未检查指定附图"):
            reviews.validate_report("visual", report("visual"), decision["packages"]["visual"])
        (run / "v0/inspection-views/views/front.png").write_text("changed")
        with self.assertRaises(ValueError):
            reviews.verify_decision(run / "v1", case)
        (run / "inspection-source/views.py").write_text("changed")
        with self.assertRaisesRegex(ValueError, "机位"):
            cf.load_case(run)

    def test_review_capture_requires_approval(self):
        script = self.root / "test.py"
        script.write_text("read only")
        good = (script, cf.sha(script))
        target = self.root / "不应创建"
        for camera, names in [(None, ["front"]), (good, None), (good, ["../secret"]),
                              (good, ["front", "front"]), ((script, "0"*64), ["left"])]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                cf.prepare(self.opts[0], target, *self.opts[2:], review_camera=camera, review_views=names)
            self.assertFalse(target.exists())

    def test_capability_catalog_compares_frozen_selection_with_bindings(self):
        source = self.root / "来源"
        source.mkdir()
        (source / "README.md").write_text("Use for light studies.")
        catalog = self.root / "可选"
        project, _, *args = self.opts
        trial = self.root / "已选"
        for name, binding in [("note", []), ("other", [("ref/007.png", "a"*64)]),
                              ("similar", [("assets/base.fbx", "b"*64)]), ("unused", [])]:
            digest = caps.pack(source, catalog / name, name, "guide", "用途", ["README.md"], binding)
            if name == "note":
                cf.prepare(project, trial, *args, packs=[(catalog / name, digest)])

        def listing(*options):
            parser = ArgumentParser()
            caps.configure(parser)
            with redirect_stdout(StringIO()) as out:
                caps.run(parser.parse_args(["list", str(catalog), *options]))
            return {row["name"]: row for row in json.loads(out.getvalue())}

        self.assertNotIn("selected", listing()["note"])
        rows = listing("--for-run", str(trial))
        self.assertEqual([k for k, v in rows.items() if v["selected"]], ["note"])
        self.assertEqual(rows["unused"]["mismatches"], [])
        self.assertEqual(rows["other"]["mismatches"], ["ref/007.png"])
        self.assertEqual(rows["similar"]["mismatches"], ["assets/base.fbx"])
        self.assertFalse(any(v["selected"] for v in listing("--for-run", str(self.run_dir)).values()))
        (trial / "author-input/tools/capabilities/note/README.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "能力包已变动"):
            listing("--for-run", str(trial))

    def test_capability_only_reaches_author(self):
        source = self.root / "能力"
        source.mkdir()
        (source / "SKILL.md").write_text("Local skill")
        (source / "README.md").write_text("Local tip")
        packs = []
        for name, kind, file in [("local", "skill", "SKILL.md"), ("tips", "guide", "README.md")]:
            dest = self.root / name
            digest = caps.pack(source, dest, name, kind, "选取理由", [file],
                               [("assets/base.fbx", self.case["inputs"]["assets/base.fbx"])])
            packs.append((str(dest), digest))
        run = self.root / "有能力"
        cf.prepare(self.opts[0], run, *self.opts[2:], packs=packs)
        case = cf.load_case(run)
        self.assertEqual(case["inputs"], self.case["inputs"])
        self.assertNotIn("capabilities", self.case)
        shutil.rmtree(self.root / "tips")
        self.mode = "resource"
        paths = {".agents/skills/local/SKILL.md", "tools/capabilities/tips/README.md"}
        for label in ("v0", "v1"):
            version = run / label
            pipeline.author(run, case, label)
            reviews.review(version, case)
            reviews.verify_decision(version, case)
            observed = caps.report(run, label)["resources"]
            with self.assertRaisesRegex(ValueError, "未交卷"):
                caps.report(run, label, unfinished=True)
            self.assertEqual(observed[0]["command_mentions"], [])
            self.assertEqual([x["exit_code"] for x in observed[1]["command_mentions"]], [1, 0])
            self.assertTrue(paths <= set(cf.manifest(run / "work" / label)))
            self.assertNotIn("选取理由", (version / "author/1/prompt.txt").read_text())
            for folder in [version / "snapshot", version / "engineering/checks/1/rebuild",
                           *(version / r / "package" for r in reviews.roles(version))]:
                self.assertTrue(paths.isdisjoint(cf.manifest(folder)))
            for role in reviews.roles(version):
                self.assertNotIn("capabilities", (version / role / "1/prompt.txt").read_text())
        with self.assertRaisesRegex(ValueError, "作者专属"):
            pipeline.author(run, case, "v2", run / "author-input/tools/capabilities/tips/README.md")
        (run / "author-input/.agents/skills/local/SKILL.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "能力包已变动"):
            cf.load_case(run)

    def test_brief_digest_distinguishes_equal_visual_text(self):
        brief = self.opts[2]
        first = cf.sha(brief)
        other = self.root / "换行"
        brief.write_bytes(brief.read_bytes() + b"\r\n")
        cf.prepare(self.opts[0], other, *self.opts[2:])
        second = cf.load_case(other)
        self.assertEqual(self.case["goal"], second["goal"])
        self.assertEqual(self.case["brief_sha256"], first)
        self.assertEqual(second["brief_sha256"], cf.sha(brief))
        self.assertNotEqual(first, second["brief_sha256"])
        brief.unlink()
        self.assertEqual(self.preview("draft", self.run_dir)["brief_sha256"], first)
        self.assertEqual(self.preview("draft", other)["brief_sha256"], second["brief_sha256"])
        # Earlier runs did not record the original bytes. A digest cannot be inferred from goal.
        del second["brief_sha256"]
        with redirect_stdout(StringIO()) as output:
            pipeline.author(other, second, "v0", dry_run=True)
        self.assertIsNone(json.loads(output.getvalue())["brief_sha256"])
        self.assertEqual(self.launched, [])

    def test_visual_text_preserves_universal_newlines(self):
        brief = self.root / "双行"
        brief.write_bytes(b"Line 1\r\nLine 2\rLine 3\r\n")
        self.assertEqual(cf.visual_text(brief), "Line 1\nLine 2\nLine 3")
        with self.assertRaisesRegex(ValueError, "作者专属"):
            cf.visual_text(brief, exclude=[cf.sha(brief)])

    def test_paper_style_is_opt_in_frozen_and_author_only(self):
        run = self.root / "画纸"
        args = (*self.opts[2:4], None, *self.opts[5:])
        plain = self.root / "普通"
        cf.prepare(self.opts[0], plain, *args)
        default = cf.load_case(plain)
        self.assertEqual(default["templates"], briefs.templates(scratch=True))
        self.assertNotIn("capabilities", default)
        argv = ["strata", "prepare", str(self.opts[0]), str(run), "--from-scratch", "--style", "gufeng-paper"]
        with patch.object(sys, "argv", argv), patch.object(pipeline.settings, "resolve", return_value=args):
            pipeline.main()
        case = cf.load_case(run)
        self.assertEqual(case["inputs"], default["inputs"])
        path = "tools/capabilities/gufeng-paper/README.md"
        digest = cf.sha(cf.ROOT / "styles/gufeng-paper/README.md")
        self.assertEqual(caps.author_files(case), {path: digest})
        for role in ("visual", "compare", "engineering"):
            self.assertEqual(briefs.review(role, case, [], "T"), briefs.review(role, default, [], "T"))
        for label in ("v0", "v1"):
            version = run / label
            pipeline.author(run, case, label)
            self.assertIn(path, (version / "author/1/prompt.txt").read_text())
            self.assertEqual(cf.sha(run / "work" / label / path), digest)
            reviews.review(version, case)
            for folder in [version / "snapshot", version / "engineering/checks/1/rebuild",
                           *(version / role / "package" for role in reviews.roles(version))]:
                self.assertNotIn(path, cf.manifest(folder))
        (run / "author-input" / path).write_text("changed")
        with self.assertRaisesRegex(ValueError, "能力包已变动"):
            cf.load_case(run)

    def test_style_selection_cannot_be_overridden(self):
        argv = ["strata", "prepare", ".", "run"]
        with patch.object(sys, "argv", argv + ["--style", "../other"]), redirect_stderr(StringIO()), \
                self.assertRaises(SystemExit):
            pipeline.main()
        with patch.object(sys, "argv", argv + ["--style", "gufeng-paper"] * 2), \
                self.assertRaisesRegex(ValueError, "不能重复"):
            pipeline.main()
        source, pack = self.root / "外部", self.root / "包"
        source.mkdir()
        (source / "README.md").write_text("Other advice")
        for name in ("gufeng-paper", "tips"):
            digest = caps.pack(source, pack / name, name, "guide", "说明", ["README.md"], [])
            opts = dict(style="gufeng-paper", packs=[(pack / name, digest)])
            run = self.root / name
            if name == "gufeng-paper":
                with self.assertRaisesRegex(ValueError, "重复的能力名称"):
                    cf.prepare(self.opts[0], run, *self.opts[2:], **opts)
                self.assertFalse(run.exists())
            else:
                cf.prepare(self.opts[0], run, *self.opts[2:], **opts)
                case = cf.load_case(run)
                self.assertEqual(len(caps.author_files(case)), 2)
                for path in caps.author_files(case):
                    self.assertIn(path, briefs.create(case, [], "", "T"))

    def test_scratch_inspection(self):
        self.run_dir = self.root / "scratch"
        extra = self.root / "delivery.txt"
        extra.write_text("Also save {eye}.")
        cf.prepare(self.opts[0], self.run_dir, *self.opts[2:4], None, *self.opts[5:], delivery=extra)
        extra.unlink()
        self.case = cf.load_case(self.run_dir)
        self.v0 = self.run_dir / "v0"
        self.assertIsNone(self.case["asset"])
        self.assertIsNone(self.case["origin"])
        self.draft()
        reviews.review(self.v0, self.case)
        for folder in ("work/v0", "v0/engineering/package", "v0/engineering/checks/1/rebuild"):
            self.assertFalse((self.run_dir / folder / "assets").exists())
        self.assertIn("{eye}", (self.v0 / "author/1/prompt.txt").read_text())
        for role in ("visual", "engineering"):
            self.assertNotIn("{eye}", (self.v0 / role / "1/prompt.txt").read_text())
        self.assertIn("from scratch", (self.v0 / "author/1/prompt.txt").read_text())
        self.assertIn("without imported models", (self.v0 / "engineering/1/prompt.txt").read_text())
        self.assertNotIn("scratch", (self.v0 / "visual/1/prompt.txt").read_text())

    def test_engineering_reference_is_opt_in_and_review_only(self):
        refs = self.opts[3]
        metadata = PngInfo()
        metadata.add_text("Author", "private")
        for k in range(1, 9):
            Image.new("RGBA", (5, 4), (k, 2, 3, 127)).save(refs / f"{k}.PNG", pnginfo=metadata)
        self.assertNotIn("engineering_reference", self.case)
        for index, base in ((8, None), (9, self.opts[4])):
            run = self.root / f"选图{index}"
            default = self.root / f"原样{index}"
            args = (*self.opts[2:4], base, *self.opts[5:])
            cf.prepare(self.opts[0], default, *args)
            cf.prepare(self.opts[0], run, *args, engineering_ref=index)
            case, old = cf.load_case(run), cf.load_case(default)
            self.assertEqual(case["inputs"], old["inputs"])
            self.assertEqual(briefs.create(case, [], "", "T"), briefs.create(old, [], "", "T"))
            for role in ("visual", "compare"):
                self.assertEqual(briefs.review(role, case, [], "T"), briefs.review(role, old, [], "T"))
            version = run / "v0"
            pipeline.author(run, case, "v0")
            reviews.review(version, case)
            reviews.verify_decision(version, case)
            direct = run / "engineering-reference.png"
            package = version / "engineering/package"
            ref = case["engineering_reference"]
            selected = package / ref["file"]
            self.assertIn(ref["file"], (version / "engineering/1/prompt.txt").read_text())
            self.assertEqual(ref["key"], "ref/008.png" if index == 8 else "ref/009.jpg")
            self.assertEqual(list((package / "ref").iterdir()), [selected])
            self.assertEqual(cf.sha(selected), cf.sha(version / "visual/package" / ref["file"]))
            with Image.open(selected) as image:
                self.assertEqual(image.info, {})
                if index == 8:
                    self.assertEqual(image.getpixel((0, 0)), (8, 2, 3, 127))
            dest = self.root / f"复现{index}"
            pipeline.reproduce(version, case, dest)
            self.assertEqual(cf.manifest(package), {**cf.manifest(dest / "package"), ref["file"]: cf.sha(selected)})
            files = inspection.verify_package(version, case)
            data = report("engineering")
            with self.assertRaisesRegex(ValueError, "指定参考图"):
                reviews.validate_report("engineering", data, files)
            reviews.validate_report("engineering", dict(data, gaps=["缺图"], evidence="incomplete"), files)
            data["inspected"].append(ref["file"])
            data["findings"].append(dict(file=ref["file"], severity="P1", detail="指向了参考图"))
            with self.assertRaisesRegex(ValueError, "发现项"):
                reviews.validate_report("engineering", data, files)
            (package / "ref/extra.png").touch()
            with self.assertRaisesRegex(ValueError, "输入变动"):
                inspection.verify_package(version, case)
            (package / "ref/extra.png").unlink()
            still(selected)
            receipt = version / "engineering/checks/1/completed.json"
            changed = cf.read(receipt)
            changed["package"][ref["file"]] = cf.sha(selected)
            receipt.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                inspection.verify_package(version, case)
            direct.unlink()
            direct.symlink_to(selected)
            with self.assertRaises(ValueError):
                cf.load_case(run)

    def test_multiple_engineering_references(self):
        refs = self.opts[3]
        for color in ("blue", "red"):
            Image.new("RGB", (5, 4), color).save(refs / f"{color}.png")
        run = self.root / "多参考"
        argv = ["strata", "prepare", str(self.opts[0]), str(run), "--engineering-ref", "3", "--engineering-ref", "1"]
        with patch.object(sys, "argv", argv), patch.object(pipeline.settings, "resolve", return_value=self.opts[2:]):
            pipeline.main()
        shutil.rmtree(refs)
        case = cf.load_case(run)
        selected = case["engineering_references"]
        self.assertNotIn("engineering_reference", case)
        self.assertEqual([r["key"] for r in selected], ["ref/003.jpg", "ref/001.png"])
        paths = ["ref/003.png", "ref/001.png"]
        self.assertEqual([r["file"] for r in selected], paths)
        self.assertEqual(case["templates"]["files"]["engineering"],
                         self.case["templates"]["files"]["engineering"] + ", plus " + ", ".join(paths))
        for role in ("visual", "compare"):
            self.assertEqual(briefs.review(role, case, [], "T"), briefs.review(role, self.case, [], "T"))
        self.assertEqual(briefs.create(case, [], "", "T"), briefs.create(self.case, [], "", "T"))
        version = run / "v0"
        pipeline.author(run, case, "v0")
        self.assertEqual(cf.manifest(run / "work/v0/ref"), cf.manifest(run / "input/ref"))
        reviews.review(version, case)
        files = reviews.verify_decision(version, case)["packages"]["engineering"]
        visual = version / "visual/package"
        self.assertEqual({p: h for p, h in files.items() if p.startswith("ref/")},
                         {p: cf.sha(visual / p) for p in paths})
        dest = self.root / "纯复现"
        pipeline.reproduce(version, case, dest)
        self.assertEqual(cf.manifest(dest / "package"), {p: h for p, h in files.items() if p not in paths})
        for path in paths:
            data = report("engineering")
            data["inspected"].append(path)
            with self.assertRaisesRegex(ValueError, "指定参考图"):
                reviews.validate_report("engineering", data, files)
        package = version / "engineering/package"
        shutil.copy2(visual / "ref/002.png", package / "ref/002.png")
        with self.assertRaisesRegex(ValueError, "输入变动"):
            inspection.verify_package(version, case)
        (package / "ref/002.png").unlink()
        shutil.copy2(package / paths[0], package / paths[1])
        with self.assertRaises(ValueError):
            inspection.verify_package(version, case)
        shutil.copy2(run / "engineering-reference-003.png", run / "engineering-reference-001.png")
        with self.assertRaises(ValueError):
            cf.load_case(run)

    def test_multiple_engineering_reference_records(self):
        run = self.root / "核对编号"
        still(self.opts[3] / "a.png")
        cf.prepare(self.opts[0], run, *self.opts[2:], engineering_ref=[1, 2])
        case = cf.load_case(run)
        first, second = case["engineering_references"]
        for records in ([first, first], [second], [first, dict(second, key=first["key"])]):
            case["engineering_references"] = records
            (run / "case.json").write_text(json.dumps(case))
            (run / "case.sha256").write_text(cf.sha(run / "case.json"))
            with self.subTest(records=records), self.assertRaises(ValueError):
                cf.load_case(run)

    def test_engineering_selection_errors(self):
        run = self.root / "未建项"
        for index in (0, -1, 2, True, 1.0, "1", [1, 1], [1, 2], [1, False], [1, "2"]):
            with self.assertRaisesRegex(ValueError, "编号"):
                cf.prepare(self.opts[0], run, *self.opts[2:], engineering_ref=index)
        with patch.object(sys, "argv", ["strata", "prepare", ".", str(run), "--engineering-ref", "1",
                                        "--engineering-ref", "1"]), self.assertRaisesRegex(ValueError, "一次"):
            pipeline.main()
        self.assertFalse(run.exists())
        cf.prepare(self.opts[0], run, *self.opts[2:], engineering_ref=1)
        shutil.rmtree(self.opts[3])
        case = cf.load_case(run)
        pipeline.author(run, case, "v0")
        folder = run / "v0/engineering"
        folder.mkdir()
        with patch.object(inspection, "metrics", side_effect=ValueError("模拟测差中断")):
            with self.assertRaisesRegex(ValueError, "测差中断"):
                inspection.build_package(run / "v0", case, time.time() + 20, threading.Event())
        self.assertFalse((folder / "package").exists())
        self.assertFalse((folder / "checks/1/completed.json").exists())

    def test_engineering_ambiguous_index_and_different_pixels(self):
        names = {f"ref/{i:03d}.png": i for i in range(1, 1001)}
        self.assertEqual(cf.engineering_key(names, 9), "ref/009.png")
        with self.assertRaisesRegex(ValueError, "编号不一致"):
            cf.engineering_key(names, 101)
        run = self.root / "错配"
        Image.new("RGB", (30, 20), "red").save(self.opts[3] / "alpha.png")
        cf.prepare(self.opts[0], run, *self.opts[2:], engineering_ref=2)
        case = cf.load_case(run)
        case["engineering_reference"].update(key="ref/001.png", file="ref/001.png",
                                             source_sha256=case["inputs"]["ref/001.png"])
        (run / "case.json").write_text(json.dumps(case))
        (run / "case.sha256").write_text(cf.sha(run / "case.json"))
        with self.assertRaisesRegex(ValueError, "像素"):
            cf.load_case(run)

    def test_review_camera_cannot_share_cli_mount(self):
        camera = self.cli / "views.py"
        camera.write_text("print('front')")
        run = self.root / "未发布"
        with self.assertRaisesRegex(ValueError, "工具挂载目录"):
            cf.prepare(self.opts[0], run, *self.opts[2:],
                       review_camera=(camera, cf.sha(camera)), review_views=["front"])
        self.assertFalse(run.exists())

    def test_blender_directory_must_be_independent(self):
        wrapped = self.root / "blender"
        wrapped.touch(mode=0o700)
        run = self.root / "未发布"
        with self.assertRaisesRegex(ValueError, "工具挂载目录"):
            cf.prepare(self.opts[0], run, *self.opts[2:6], wrapped, self.opts[-1])
        self.assertFalse(run.exists())
        nested = self.opts[6].parent / "refs"
        nested.mkdir()
        still(nested / "a.png")
        with self.assertRaisesRegex(ValueError, "工具挂载目录"):
            cf.prepare(self.opts[0], run, self.opts[2], nested, *self.opts[4:])
        self.assertFalse(run.exists())

    def test_native_scene(self):
        base = self.root / "project.blend"
        run = self.root / "native"
        base.write_bytes(b"bad")
        with self.assertRaises(ValueError):
            cf.prepare(self.opts[0], run, *self.opts[2:4], base, *self.opts[5:])
        base.write_bytes(b"BLENDER-v405")
        cf.prepare(self.opts[0], run, *self.opts[2:4], base, *self.opts[5:])
        self.assertEqual(cf.load_case(run)["asset"], "assets/base.blend")

    def test_wrong_role_and_clock(self):
        job = self.root / "future"
        job.mkdir()
        cf.save(job / "clock.json", dict(role="author", limit=3600, started=time.time() + 3600))
        with self.assertRaises(ValueError):
            jobs.new_job(job, "author", self.case)
        self.draft()
        with self.assertRaisesRegex(ValueError, "角色"):
            jobs.check_attempt(self.v0 / "author", self.v0 / "author/1", "visual", self.case)

    def test_dispatch_mount_marker_formats(self):
        self.draft()
        job = self.v0 / "author"
        request = job / "1/request.json"
        record = cf.read(request)
        marker = cf.read(job / "probe-1.json")["marker"]
        for value in (marker, marker.split()[1], "wrong"):
            args = ["STRATA_EXPECTED=" + value, *record["argv"]]
            request.write_text(json.dumps({**record, "argv": args}))
            if value == "wrong":
                with self.assertRaisesRegex(ValueError, "预期挂载"):
                    jobs._verify_request(job, job / "1", "author", self.case, record["started_at"])
            else:
                jobs._verify_request(job, job / "1", "author", self.case, record["started_at"])

    def draft(self):
        pipeline.author(self.run_dir, self.case, "v0")

    def library(self, *args, ok=True):
        result = subprocess.run([cf.REPO / "strata", "library", *args], cwd=self.root,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode == 0, ok, result.stderr or result.stdout)
        if ok and args[0] == "find":
            return json.loads(result.stdout)

    def test_library_reopens_without_run_and_keeps_choices_separate(self):
        self.draft()
        reviews.review(self.v0, self.case)
        before = cf.manifest(self.run_dir)
        lib, name = self.root / "资料 库", "晨光 半身像"
        self.library("add", lib, name, self.v0)
        self.assertEqual(set(cf.manifest(lib / name / "v0")), {"entry.json", "snapshot/render.png", "decision.json"})
        self.assertEqual(self.library("find", lib, "晨光")[0]["feedback"], [])
        text = "我更喜欢初稿的眼睛。"
        self.library("note", lib, name, "v0", text)
        self.assertEqual(cf.manifest(self.run_dir), before)

        pipeline.author(self.run_dir, self.case, "v1")
        reviews.review(self.v1, self.case)
        for role in jobs.ROLES:
            self.assertNotIn(text, (self.v1 / role / "1/prompt.txt").read_text())
        self.assertEqual(len(self.launched), 7)
        self.library("add", lib, name, self.v1)
        moved = self.run_dir.rename(self.root / "已迁移")
        first, second = self.library("find", lib, "半身像")
        self.assertEqual((first["version"], first["state"], first["feedback"]), ("v0", "revise", [{"quote": text}]))
        self.assertEqual((second["version"], second["state"], second["feedback"]), ("v1", "accepted", []))
        self.assertEqual(self.library("find", lib, "眼睛"), [first])
        for item in (first, second):
            version = item["version"]
            self.assertEqual(item["source"], str(self.run_dir / version / "decision.json"))
            for key, file in (("image", "snapshot/render.png"), ("decision", "decision.json")):
                self.assertEqual(cf.sha(Path(item[key])), cf.sha(moved / version / file))

    def test_library_append_and_preserve_attribution(self):
        self.draft()
        reviews.review(self.v0, self.case)
        lib, name = self.root / "资料库", "肖像"
        self.library("add", lib, name, self.v0)
        self.library("note", lib, name, "v0", "  ", ok=False)
        self.library("note", lib, name, "v0", "更喜欢初稿", "--paraphrase-from", " ", ok=False)
        self.library("note", lib, name, "v0", "更喜欢初稿", "--paraphrase-from", "访谈第 3 行", "--part", "发束")
        self.library("note", lib, name, "v0", "  层次好。", "--score", "8/10", "--reason", "明暗清楚",
                     "--adoption", "只采用配色")
        self.library("add", lib, name, self.v0, ok=False)
        self.assertEqual(self.library("find", lib, "发束")[0]["feedback"], [
            {"paraphrase": "更喜欢初稿", "source": "访谈第 3 行", "part": "发束"},
            {"quote": "  层次好。", "score": "8/10", "reason": "明暗清楚", "adoption": "只采用配色"}])
        self.assertEqual(self.library("find", lib, "未命中"), [])

    def test_library_shown_checks_pair_and_resolves_renamed_image(self):
        self.draft()
        reviews.review(self.v0, self.case)
        self.mode = "variant"
        pipeline.author(self.run_dir, self.case, "v1")
        reviews.review(self.v1, self.case)
        before = cf.manifest(self.run_dir)
        lib, name = self.root / "资料库", "示例"
        self.library("add", lib, name, self.v1)
        labels = cf.read(self.v1 / "decision.json")["labels"]
        png = self.root / "03.png"
        shown = ["--shown", "v1", png]
        shutil.copyfile(self.v1 / "compare/package/A.png", png)
        self.library("note", lib, name, "v1", "缺起点", *shown, ok=False)
        self.library("add", lib, name, self.v0)
        for key, version in labels.items():
            shutil.copyfile(self.v1 / f"compare/package/{key}.png", png)
            other = "v1" if version == "v0" else "v0"
            self.library("note", lib, name, other, "记错版", *shown, ok=False)
            self.library("note", lib, name, version, "错轮", "--shown", "v0", png, ok=False)
            self.library("note", lib, name, version, "重复", *shown, *shown, ok=False)
            self.library("note", lib, name, version, "图三", *shown, "--reason", "神态")
            records = self.library("find", lib, "神态")
            (row,) = next(r["feedback"] for r in records if r["version"] == version)
            self.assertEqual(row, {"quote": "图三", "reason": "神态", "shown": {
                "round": "v1", "other_version": other, "label": key, "sha256": cf.sha(png),
                "decision_sha256": cf.sha(self.v1 / "decision.json")}})
            still(png)
            self.library("note", lib, name, version, "换了图", *shown, ok=False)
        self.assertEqual(cf.manifest(self.run_dir), before)
        png.unlink()
        self.run_dir.rename(self.root / "移走")
        self.assertEqual(len(self.library("find", lib, "图三")), 2)
        entry = next((lib / name / "v0").glob("note-*.json"))
        record = cf.read(entry)
        record["shown"]["decision_sha256"] = "0" * 64
        entry.write_text(json.dumps(record))
        self.library("find", lib, "图三", ok=False)
        entry.unlink()
        (lib / name / "v1/decision.json").write_text("{}")
        self.library("find", lib, "图三", ok=False)

    def test_library_shown_rejects_ambiguous_identical_images(self):
        self.draft()
        reviews.review(self.v0, self.case)
        pipeline.author(self.run_dir, self.case, "v1")
        reviews.review(self.v1, self.case)
        lib = self.root / "资料库"
        for version in (self.v0, self.v1):
            self.library("add", lib, "相同", version)
        self.library("note", lib, "相同", "v0", "A", "--shown", "v1",
                     self.v1 / "compare/package/A.png", ok=False)
        self.assertFalse(list(lib.rglob("note-*.json")))

    def test_library_rejects_unsafe_paths_and_changed_files(self):
        self.draft()
        reviews.review(self.v0, self.case)
        lib = self.root / "资料库"
        link = self.root / "链接"
        link.symlink_to(cf.REPO)
        before = cf.manifest(self.run_dir)
        for target in (self.run_dir, self.v0 / "visual/package", link / "资料库"):
            self.library("add", target, "肖像", self.v0, ok=False)
        self.library("add", lib, "../肖像", self.v0, ok=False)
        self.library("note", lib, "肖像", "v1", "未存入", ok=False)
        self.assertFalse(lib.exists())
        self.library("add", lib, "肖像", self.v0)
        (lib / "肖像/v0/decision.json").write_text("{}")
        self.library("find", lib, "肖像", ok=False)
        self.assertEqual(cf.manifest(self.run_dir), before)
        (self.v0 / "snapshot/render.png").write_bytes(b"changed")
        self.library("add", lib, "其他作品", self.v0, ok=False)
        self.assertFalse((lib / "其他作品").exists())

    def test_frozen_prompts_and_local_studies(self):
        with patch.object(briefs, "templates", side_effect=AssertionError("读取了新版模板")):
            self.draft()
            reviews.review(self.v0, self.case)
            reviews.verify_decision(self.v0, cf.load_case(self.run_dir))
        self.assertTrue((self.run_dir / "work/v0/studies/check.py").is_file())
        for folder in ("snapshot", "visual/package", "engineering/package"):
            self.assertFalse((self.v0 / folder / "studies").exists())
        request = cf.read(self.v0 / "author/1/request.json")
        self.assertEqual((request["model"], request["effort"]), ("test-model", "medium"))
        self.assertEqual(cf.read(self.v0 / "visual/clock.json")["limit"], 1200)

    def source_stage(self, *, trial=False):
        work = self.root / "修改稿"
        (work / "src").mkdir(parents=True, exist_ok=True)
        (work / "src/build.py").write_text("before editing")
        (work / "HANDOFF.md").write_text("初稿只给作者")
        (work / "run.events.jsonl").write_text("not part of the checkpoint")
        stage = self.root / ("试渲" if trial else "源码")
        parser = ArgumentParser()
        checkpoint.configure(parser)
        args = ["run" if trial else "save", str(self.run_dir), str(work), str(stage), "--note", "不作为裁决"]

        def sample(cwd, blender, argv, log, *_):
            self.assertEqual(argv, ["run", "src/build.py"])
            self.assertEqual(cf.manifest(cwd), {**self.case["inputs"], "src/build.py": cf.sha(work / "src/build.py")})
            (cwd / "scene.blend").write_text("试稿场景")
            log.write_text("试渲")
        with patch.object(inspection, "local", sample):
            checkpoint.run(parser.parse_args(args + (["--output", "scene.blend"] if trial else [])))
        return stage

    def preview(self, *argv):
        before = cf.manifest(self.run_dir)
        with patch.object(sys, "argv", ["strata", *map(str, argv), "--dry-run"]), redirect_stdout(StringIO()) as output:
            pipeline.main()
        self.assertEqual(cf.manifest(self.run_dir), before)
        return json.loads(output.getvalue())

    def test_checkpoint_to_draft_and_repair_isolation(self):
        stage = self.source_stage(trial=True)
        self.mode = "handoff"
        plan = self.preview("draft", self.run_dir, "--checkpoint", stage)
        self.assertEqual(self.launched, [])
        self.assertFalse(self.v0.exists())
        self.assertNotIn("scene.blend", plan["author_files"])
        self.assertEqual(plan["checkpoint"], cf.sha(stage / "input.json"))
        self.assertEqual(plan["author_files"]["src/build.py"], cf.sha(stage / "input/src/build.py"))
        pipeline.author(self.run_dir, self.case, "v0", stage=stage)
        self.assertEqual(self.received["v0"], "初稿只给作者")
        self.assertEqual(plan["author_marker"], cf.read(self.v0 / "author/probe-1.json")["marker"])
        self.assertEqual(plan["checkpoint"], cf.read(self.v0 / "snapshot.json")["checkpoint"])
        self.assertEqual((self.v0 / "seed/src/build.py").read_text(), "before editing")
        self.assertEqual((self.v0 / "snapshot/src/build.py").read_text(), "test")
        self.assertEqual(set(cf.manifest(self.v0 / "seed")), {"src/build.py", "HANDOFF.md", "input.json"})
        with self.assertRaisesRegex(ValueError, "版本已分配"):
            pipeline.author(self.run_dir, self.case, "v0", stage=self.source_stage())
        stage.rename(self.root / "外部已迁移")
        self.draft()
        self.assertEqual(len(self.launched), 1)
        reviews.review(self.v0, self.case)
        for path in ("seed/HANDOFF.md", "handoff/HANDOFF.md"):
            with self.assertRaisesRegex(ValueError, "作者专属"):
                self.preview("repair", self.run_dir, "--from", "v0", "--change", self.v0 / path)
        repair = self.preview("repair", self.run_dir, "--from", "v0")
        self.assertEqual(repair["from"], "v0")
        self.assertIsNone(repair["checkpoint"])
        self.assertEqual(repair["author_files"]["HANDOFF.md"], cf.sha(self.v0 / "handoff/HANDOFF.md"))
        pipeline.author(self.run_dir, self.case, "v1")
        self.assertEqual(repair["author_marker"], cf.read(self.v1 / "author/probe-1.json")["marker"])
        self.assertEqual(self.received["v1"], "私有交接 v0")
        reviews.review(self.v1, self.case)
        for version in (self.v0, self.v1):
            for role in reviews.roles(version):
                self.assertFalse(any("seed" in k or "HANDOFF" in k for k in cf.manifest(version / role / "package")))
                text = (version / role / "1/prompt.txt").read_text()
                self.assertNotIn("draft source", text)
                self.assertNotIn("初稿只给作者", text)
        (self.v0 / "seed/src/build.py").write_text("different")
        with self.assertRaisesRegex(ValueError, "初稿源码"):
            reviews.verify_decision(self.v1, self.case)

    def test_preview_shows_only_the_visual_goal_including_changes(self):
        self.mode = "handoff"
        self.assertEqual(self.preview("draft", self.run_dir)["review_goal"], "30x20 px. 画面目标")
        self.draft()
        reviews.review(self.v0, self.case)
        change = self.root / "变更.md"
        plans = []
        for goal in ("背景浅灰", "背景深灰"):
            change.write_text(goal)
            plan = self.preview("repair", self.run_dir, "--from", "v0", "--change", change)
            self.assertEqual(plan["review_goal"], "30x20 px. 画面目标\n" + goal)
            self.assertNotIn("额发遮眼", str(plan))
            self.assertNotIn("私有交接", str(plan))
            plans.append(plan)
        self.assertEqual(plans[0]["author_marker"], plans[1]["author_marker"])
        self.assertFalse(self.v1.exists())
        pipeline.author(self.run_dir, self.case, "v1", change)
        reviews.review(self.v1, self.case)
        for role in reviews.roles(self.v1):
            text = (self.v1 / role / "1/prompt.txt").read_text()
            self.assertIn(plans[1]["review_goal"], text)
            self.assertNotIn("背景浅灰", text)

    def test_author_note_stays_in_one_revision_and_preserves_blind_inputs(self):
        self.mode = "handoff"
        self.draft()
        reviews.review(self.v0, self.case)
        note, change = self.root / "看稿意见", self.root / "画面变更"
        text = "正面神态很好。\n转过来时整条轮廓有点僵硬。{goal}"
        note.write_text(text)
        change.write_text("背景浅灰")
        args = ["repair", self.run_dir, "--from", "v0", "--change", change]
        baseline = self.preview(*args)
        args += ["--author-note", note]
        plan = self.preview(*args)
        self.assertEqual(plan.pop("author_note_sha256"), cf.sha(note))
        self.assertEqual(plan, baseline)
        self.assertNotIn(text, str(plan))
        with patch.object(sys, "argv", ["strata", *map(str, args)]):
            pipeline.main()
        task = cf.read(self.v1 / "task.json")
        self.assertEqual(task["author_note"], text)
        self.assertEqual(task["changes"], ["背景浅灰"])
        self.assertEqual(self.received["v1"], "私有交接 v0")
        prompt = (self.v1 / "author/1/prompt.txt").read_text()
        self.assertEqual(prompt.count(text), 1)
        self.assertIn("额发遮眼", prompt)
        self.assertIn(plan["review_goal"], prompt)
        note.write_text("换个方向")
        with self.assertRaisesRegex(ValueError, "不同需求"):
            pipeline.author(self.run_dir, self.case, "v1", change, author_note=note)
        note.unlink()
        reviews.review(self.v1, self.case)
        for role in reviews.roles(self.v1):
            job = self.v1 / role
            expected = briefs.review(role, self.case, ["背景浅灰"], jobs.utc(jobs.deadline_for(job, role, self.case)))
            self.assertEqual((job / "1/prompt.txt").read_text(), expected)
            self.assertFalse(any(text.encode() in (job / "package" / k).read_bytes()
                                 for k in cf.manifest(job / "package")))
        self.assertNotIn("正面神态", (self.v1 / "decision.json").read_text())
        self.assertNotIn("正面神态", (self.v1 / "result.md").read_text())
        change.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode() + b"\r\n")
        with self.assertRaisesRegex(ValueError, "作者反馈"):
            pipeline.author(self.run_dir, self.case, "v2", change)
        with self.assertRaisesRegex(ValueError, "已通过"):
            pipeline.author(self.run_dir, self.case, "v2", author_note=change)
        change.write_text("增加树影")
        pipeline.author(self.run_dir, self.case, "v2", change)
        self.assertNotIn("正面神态", (self.run_dir / "v2/author/1/prompt.txt").read_text())
        self.assertNotIn("author_note", cf.read(self.run_dir / "v2/task.json"))
        (self.v1 / "task.json").write_text(json.dumps(dict(task, author_note="事后补写")))
        with self.assertRaisesRegex(ValueError, "交接"):
            reviews.verify_decision(self.v1, self.case)

    def test_author_note_can_accompany_a_repair_without_changing_the_brief(self):
        self.draft()
        reviews.review(self.v0, self.case)
        note = self.root / "本轮反馈"
        note.write_bytes(b"\xef\xbb\xbf  Keep the smile.\r\nCheck the pose.\r\n")
        pipeline.author(self.run_dir, self.case, "v1", author_note=note)
        prompt = (self.v1 / "author/1/prompt.txt").read_text()
        self.assertIn("Keep the smile.\nCheck the pose.", prompt)
        self.assertIn("Repair the following reproducible issues", prompt)
        self.assertEqual(cf.read(self.v1 / "task.json")["changes"], [])
        with self.assertRaisesRegex(ValueError, "不同需求"):
            pipeline.author(self.run_dir, self.case, "v1")
        pipeline.author(self.run_dir, self.case, "v1", author_note=note)
        self.assertEqual(self.launched.count(("author", "v1")), 1)
        reviews.review(self.v1, self.case)
        self.assertEqual(reviews.verify_decision(self.v1, self.case)["state"], "accepted")

    def test_author_note_rejected_before_assignment(self):
        self.draft()
        reviews.review(self.v0, self.case)
        note, copy = self.root / "反馈", self.root / "复制"
        args = ["repair", self.run_dir, "--from", "v0", "--author-note", note]
        for data in (b"\n ", b"abc\0", b"\xff", "画面目标".encode()):
            note.write_bytes(data)
            with self.assertRaises(ValueError):
                self.preview(*args)
        note.write_text("保持微笑")
        shutil.copyfile(note, copy)
        with self.assertRaisesRegex(ValueError, "作者反馈"):
            self.preview(*args, "--change", copy)
        with self.assertRaisesRegex(ValueError, "重复"):
            self.preview(*args, "--author-note", copy)
        note.unlink()
        note.symlink_to(copy)
        with self.assertRaisesRegex(ValueError, "独立"):
            self.preview(*args)
        self.assertFalse(self.v1.exists())
        self.assertEqual(len(self.launched), 3)

    def test_wrong_checkpoint_rejected_before_version_or_clock(self):
        stage = self.source_stage()
        other = self.root / "不同工单"
        cf.prepare(self.opts[0], other, *self.opts[2:5], "60x40", *self.opts[6:])
        with self.assertRaisesRegex(ValueError, "其他工单"):
            pipeline.author(other, cf.load_case(other), "v0", stage=stage)
        self.assertFalse((other / "v0").exists())
        (stage / "input/HANDOFF.md").unlink()
        for preview in (True, False):
            with self.assertRaisesRegex(ValueError, "阶段输入"):
                pipeline.author(self.run_dir, self.case, "v0", stage=stage, dry_run=preview)
        self.assertFalse(self.v0.exists())
        self.assertEqual(self.launched, [])

    def test_preview_rejects_double_start_and_dispatch_lock(self):
        stage = self.source_stage()
        with self.assertRaisesRegex(ValueError, "不能重复"):
            self.preview("draft", self.run_dir, "--checkpoint", stage, "--checkpoint", stage)
        with pipeline.exclusive(self.run_dir), self.assertRaisesRegex(ValueError, "预览"):
            self.preview("draft", self.run_dir, "--checkpoint", stage)
        self.assertFalse(self.v0.exists())
        self.assertEqual(self.launched, [])

    def test_checkpoint_cannot_change_during_dispatch(self):
        stage = self.source_stage()
        launch = jobs.launch

        def change_seed(*args, **kwargs):
            result = launch(*args, **kwargs)
            (self.v0 / "seed/HANDOFF.md").unlink()
            return result

        with patch.object(jobs, "launch", change_seed), self.assertRaisesRegex(ValueError, "初稿源码"):
            pipeline.author(self.run_dir, self.case, "v0", stage=stage)
        self.assertFalse((self.v0 / "snapshot").exists())
        self.assertFalse((self.v0 / "snapshot.json").exists())
        self.assertEqual(self.launched, [("author", "v0")])

    def test_draft_rejects_unlisted_checkpoint_material(self):
        stage = self.source_stage()
        extra = stage / "input/notes.md"
        extra.write_text("not a handoff")
        record = cf.read(stage / "input.json")
        record["files"]["notes.md"] = cf.sha(extra)
        (stage / "input.json").write_text(json.dumps(record))
        digest = cf.sha(stage / "input.json")
        (stage / "input.sha256").write_text(digest)
        (stage / "result.json").write_text(json.dumps({"kind": "source", "input": digest}))
        with self.assertRaisesRegex(ValueError, "初稿源码"):
            pipeline.author(self.run_dir, self.case, "v0", stage=stage)
        self.assertFalse(self.v0.exists())

    def test_draft_seed_survives_interruption(self):
        stage = self.source_stage()
        job = self.interrupted_author("v0", stage=stage)
        before = cf.manifest(job / "1")
        stage.rename(self.root / "已迁移")
        pipeline.author(self.run_dir, self.case, "v0", recover=True)
        self.assertEqual(before, cf.manifest(job / "1"))
        self.assertEqual(caps.report(self.run_dir, "v0")["attempt"], "2")
        reviews.review(self.v0, self.case)
        reviews.verify_decision(self.v0, self.case)

    def test_retry_cannot_replace_checkpoint_note(self):
        self.mode = "transient"
        stage = self.source_stage()
        original = dispatch.run

        def change(*args, **kwargs):
            result = original(*args, **kwargs)
            (self.run_dir / "work/v0/HANDOFF.md").write_text("unapproved")
            return result

        with patch.object(dispatch, "run", change), self.assertRaisesRegex(ValueError, "停止自动重试"):
            pipeline.author(self.run_dir, self.case, "v0", stage=stage)
        self.assertFalse((self.v0 / "author/2").exists())
        self.assertFalse(caps.report(self.run_dir, "v0", unfinished=True)["delivered"])

    def test_private_delivery_cannot_be_a_visual_change(self):
        delivery = self.root / "交付要求"
        delivery.write_bytes("只给作者\r\n再一行\r\n".encode())
        run = self.root / "另一工单"
        with self.assertRaisesRegex(ValueError, "作者专属"):
            cf.prepare(self.opts[0], run, delivery, *self.opts[3:], delivery=delivery)
        cf.prepare(self.opts[0], run, *self.opts[2:], delivery=delivery)
        case = cf.load_case(run)
        self.assertIn("只给作者\n再一行", case["templates"]["author"])
        self.assertEqual(self.preview("draft", run)["delivery_sha256"], cf.sha(delivery))
        pipeline.author(run, case, "v0")
        reviews.review(run / "v0", case)
        renamed = self.root / "改名"
        delivery.rename(renamed)
        with self.assertRaisesRegex(ValueError, "作者专属"):
            pipeline.author(run, case, "v1", change=renamed)
        self.assertFalse((run / "v1").exists())

    def test_private_author_handoff(self):
        self.mode = "handoff"
        self.draft()
        modified = self.run_dir / "work/v0/HANDOFF.md"
        modified.write_text("改动工作区")
        with self.assertRaisesRegex(ValueError, "作者专属"):
            cf.visual_text(modified)
        self.draft()
        reviews.review(self.v0, self.case)
        pipeline.author(self.run_dir, self.case, "v1")
        reviews.review(self.v1, self.case)
        change = self.root / "change"
        change.write_text("暖色")
        pipeline.author(self.run_dir, self.case, "v2", change)
        self.assertEqual(self.received, {"v0": None, "v1": "私有交接 v0", "v2": "私有交接 v1"})
        for version in (self.v0, self.v1):
            note = version / "handoff/HANDOFF.md"
            self.assertEqual(cf.read(version / "snapshot.json")["handoff"], cf.sha(note))
            self.assertNotIn("HANDOFF.md", cf.manifest(version / "snapshot"))
            for role in reviews.roles(version):
                self.assertNotIn("HANDOFF.md", cf.manifest(version / role / "package"))
                self.assertNotIn("私有交接", (version / role / "1/prompt.txt").read_text())
        (self.v0 / "handoff/HANDOFF.md").unlink()
        with self.assertRaises(ValueError):
            reviews.verify_decision(self.v1, self.case)

    def test_handoff_fails_before_dispatch(self):
        self.mode = "handoff"
        self.draft()
        reviews.review(self.v0, self.case)
        with patch.object(isolation, "probe", return_value={"marker": "wrong"}):
            with self.assertRaisesRegex(ValueError, "实际挂载"):
                pipeline.author(self.run_dir, self.case, "v1")
        (self.run_dir / "work/v1/HANDOFF.md").unlink()
        with self.assertRaisesRegex(ValueError, "起始文件"):
            pipeline.author(self.run_dir, self.case, "v1")
        (self.v0 / "handoff/HANDOFF.md").write_text("调换")
        with self.assertRaisesRegex(ValueError, "快照"):
            pipeline.author(self.run_dir, self.case, "v1")
        self.assertEqual(len(self.launched), 3)

    def test_complete_and_repeat(self):
        self.draft()
        self.draft()
        reviews.review(self.v0, self.case)
        reviews.review(self.v0, self.case)
        self.assertEqual(len(self.launched), 3)
        self.assertEqual(reviews.verify_decision(self.v0, self.case)["state"], "revise")
        pipeline.author(self.run_dir, self.case, "v1")
        reviews.review(self.v1, self.case)
        current = reviews.verify_decision(self.v1, self.case)
        self.assertEqual(current["state"], "accepted")
        self.assertEqual(len(set(current["threads"])), 7)
        self.assertIn("额发遮眼", (self.v1 / "author/1/prompt.txt").read_text())
        self.assertNotIn("额发遮眼", (self.v1 / "compare/1/prompt.txt").read_text())
        self.assertFalse((self.v1 / "compare/package/scene.blend").exists())
        self.assertEqual(current["losses"][0]["version"], current["labels"]["B"])
        pipeline.show(self.run_dir, self.case)
        with self.assertRaises(ValueError):
            pipeline.author(self.run_dir, self.case, "v2")
        change = self.root / "新增需求.txt"
        change.write_text("给背景加一片叶子。")
        pipeline.author(self.run_dir, self.case, "v2", change)
        self.assertIn("explicit requirement change", (self.run_dir / "v2/author/1/prompt.txt").read_text())
        self.assertEqual(len(self.launched), 8)

    def test_evidence_loss(self):
        self.draft()
        reviews.review(self.v0, self.case)
        for rel in ("snapshot/render.png", "author/1/stderr.log", "visual/1/run.events.jsonl",
                    "visual/private.json", "engineering/package/proof.png", "engineering/checks/1/rebuild/rebuilt.png",
                    "engineering/checks/1/geometry.log", "visual/1/answer.txt", "visual/probe-1.json"):
            path = self.v0 / rel
            saved = path.read_bytes()
            path.unlink()
            with self.assertRaises((OSError, ValueError), msg=rel):
                reviews.verify_decision(self.v0, self.case)
            path.write_bytes(saved)
        stale = self.v0 / "engineering/package/旧笔记.md"
        stale.touch()
        with self.assertRaises(ValueError):
            reviews.verify_decision(self.v0, self.case)
        self.assertEqual(len(self.launched), 3)

    def test_session_archive_is_required_and_private(self):
        self.draft()
        reviews.review(self.v0, self.case)
        for role in ("author", "visual", "engineering"):
            folder = self.v0 / role
            thread = cf.read(folder / "1/status.json")["thread_id"]
            sessions = folder / "session-1/sessions"
            saved = isolation.session_file(sessions, thread)
            self.assertNotIn("--ephemeral", cf.read(folder / "1/request.json")["argv"])
            original = saved.read_bytes()
            saved.write_bytes(original + b"{}\n")
            with self.assertRaisesRegex(ValueError, "会话摘要"):
                reviews.verify_decision(self.v0, self.case)
            saved.unlink()
            with self.assertRaisesRegex(ValueError, "会话"):
                reviews.verify_decision(self.v0, self.case)
            saved.symlink_to(folder / "1/run.events.jsonl")
            with self.assertRaisesRegex(ValueError, "链接"):
                reviews.verify_decision(self.v0, self.case)
            saved.unlink()
            saved.write_bytes(original)
        for path in (self.v0 / "snapshot", self.v0 / "visual/package", self.v0 / "engineering/package",
                     self.run_dir / "work/v0"):
            self.assertFalse(list(path.rglob("*.jsonl")))
        self.assertEqual(len(self.launched), 3)

    def test_old_ephemeral_request_is_readable_only_for_legacy_clocks(self):
        self.draft()
        folder = self.v0 / "author"
        path = folder / "1/request.json"
        record = cf.read(path)
        flags = [arg for arg in record["argv"] if not arg.startswith("STRATA_SESSION=")]
        flags.insert(flags.index("--skip-git-repo-check"), "--ephemeral")
        path.write_text(json.dumps({**record, "argv": flags}))
        with self.assertRaisesRegex(ValueError, "会话"):
            jobs._verify_request(folder, folder / "1", "author", self.case, record["started_at"])
        clock = cf.read(folder / "clock.json")
        del clock["retain_session"]
        (folder / "clock.json").write_text(json.dumps(clock))
        self.assertFalse(jobs._verify_request(folder, folder / "1", "author", self.case, record["started_at"]))

    def test_rebuild_mismatch_requires_revision(self):
        self.draft()
        reviews.review(self.v0, self.case)
        pipeline.author(self.run_dir, self.case, "v1")

        def mismatch(work, blender, args, log, *rest):
            self.native(work, blender, args, log, *rest)
            if args[-1] == "rebuilt.png":
                image = Image.new("RGB", (30, 20), (255, 255, 255))
                image.putpixel((0, 0), (0, 0, 0))
                image.save(work / "rebuilt.png")

        with patch.object(inspection, "local", mismatch):
            reviews.review(self.v1, self.case)
        decision = reviews.verify_decision(self.v1, self.case)
        self.assertEqual(decision["reproduction"]["rebuilt.png"]["changed_pixels"], 600)
        self.assertEqual(decision["state"], "revise")
        self.assertEqual(decision["reports"]["engineering"]["findings"], [])
        self.assertIn("247", reviews.feedback(decision, False))
        self.assertIn("超限", (self.v1 / "result.md").read_text())

    def test_reproduction_boundary_and_legacy(self):
        metrics = {"proof.png": {"max_channel_delta": 1}, "rebuilt.png": {"max_channel_delta": 0}}
        reports = {"engineering": report("engineering")}
        self.assertEqual(self.case["runtime"]["max_channel_delta"], 1)
        for limit, expected in ((None, "accepted"), (1, "accepted"), (0, "revise")):
            result = reviews.assess(reports, {}, "v0", reproduction=metrics, limit=limit)
            self.assertEqual(result["state"], expected)
        self.assertEqual(result["issues"][0]["file"], "proof.png")
        reports["engineering"]["gaps"] = ["缺证"]
        result = reviews.assess(reports, {}, "v0", reproduction=metrics, limit=0)
        self.assertEqual(result["state"], "incomplete")

    def test_prelaunch_failure_keeps_deadline_and_allows_retry(self):
        folder = self.v0 / "author"
        with patch.object(isolation, "command", side_effect=ValueError("组装失败")):
            with self.assertRaisesRegex(ValueError, "组装失败"):
                self.draft()
        clock = cf.read(folder / "clock.json")
        self.assertFalse((folder / "1").exists())
        self.assertEqual(self.launched, [])
        self.draft()
        self.assertEqual(self.launched, [("author", "v0")])
        self.assertEqual(cf.read(folder / "clock.json"), clock)

    def test_private_attempts(self):
        self.draft()
        reviews.review(self.v0, self.case)
        for role in ("author", "visual", "engineering"):
            job = self.v0 / role
            self.assertNotIn("--ephemeral", cf.read(job / "1/request.json")["argv"])
            thread = cf.read(job / "1/status.json")["thread_id"]
            session = isolation.session_file(job / "session-1/sessions", thread)
            session.rename(job / "detached")
            with self.assertRaisesRegex(ValueError, "会话"):
                jobs.check_attempt(job, job / "1", role, self.case)

    def test_offline_reproduction(self):
        self.draft()
        dest = self.root / "新复现 目录"
        before = cf.manifest(self.run_dir)
        pipeline.reproduce(self.v0, self.case, dest)
        self.assertTrue((dest / "package/geometry.json").is_file())
        self.assertEqual(cf.read(dest / "package/comparison.json")["proof.png"]["changed_pixels"], 0)
        self.assertEqual(before, cf.manifest(self.run_dir))
        self.assertEqual(len(self.launched), 1)
        with self.assertRaises(FileExistsError):
            pipeline.reproduce(self.v0, self.case, dest)
        with self.assertRaises(ValueError):
            pipeline.reproduce(self.v0, self.case, self.v0 / "copy")

    def test_no_repeat_on_partial_or_stale(self):
        for path in ("v0/author/2", "v0/author/probe-1.json", "v0/snapshot.json", "work/v0/notes.md"):
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                run = Path(tmp) / "证据"
                shutil.copytree(self.run_dir, run)
                target = run / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
                with self.assertRaises((ValueError, OSError)):
                    pipeline.author(run, self.case, "v0")
        self.assertEqual(self.launched, [])

    def test_review_retry_refuses_changed_materials_before_launch(self):
        self.draft()
        self.mode = "transient"
        original = dispatch.run

        def change(*a, **kw):
            outcome = original(*a, **kw)
            (self.v0 / "visual/package/extra.md").touch()
            return outcome

        with patch.object(dispatch, "run", change), self.assertRaisesRegex(ValueError, "授权清单|首审"):
            reviews.send_review(self.v0, "visual", self.case, threading.Event())
        self.assertFalse((self.v0 / "visual/2").exists())

    def test_retry_cannot_introduce_unselected_skill(self):
        self.mode = "transient"
        original = dispatch.run

        def change(*a, **kw):
            outcome = original(*a, **kw)
            path = self.run_dir / "work/v0/.agents/skills/extra/SKILL.md"
            path.parent.mkdir(parents=True)
            path.touch()
            return outcome

        with patch.object(dispatch, "run", change), self.assertRaisesRegex(ValueError, "重试时"):
            self.draft()
        self.assertFalse((self.v0 / "author/2").exists())

    def test_quota_overrides_transient_service_error_before_retry(self):
        self.mode = "transient"
        for i, message in enumerate(("stream disconnected before completion: usage_limit_reached",
                                     "rate-limit exceeded, server overloaded")):
            run = self.root / f"quota-{i}"
            cf.prepare(self.opts[0], run, *self.opts[2:])
            case = cf.load_case(run)

            def mixed_error(*args, **kwargs):
                argv = self.command(*args, **kwargs)
                argv[2] = argv[2].replace("HTTP 503 Service unavailable", message)
                return argv

            with self.subTest(message=message), patch.object(isolation, "command", mixed_error):
                for _ in range(2):
                    with self.assertRaisesRegex(ValueError, "限流"):
                        pipeline.author(run, case, "v0")
                job = run / "v0/author"
                # 保留旧收据的暂态判定，派发策略优先采信已核验的额度错误。
                self.assertTrue(dispatch.verify(job / "1")["transient"])
                self.assertTrue(jobs.quota_blocked([job]))
                self.assertFalse((job / "probe-2.json").exists())
                self.assertFalse((job / "2").exists())

    def test_single_transient_retry_and_stop(self):
        self.mode = "transient"
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.draft()
        self.assertEqual(len(self.launched), 2)
        first, second = [cf.read(self.v0 / f"author/{n}/request.json") for n in (1, 2)]
        self.assertGreater(first["timeout"], second["timeout"])

        job = self.v0 / "author"
        for n in ("1", "2"):
            thread = cf.read(job / n / "status.json")["thread_id"]
            session = isolation.session_file(job / f"session-{n}/sessions", thread)
            session.rename(job / f"detached-{n}")
            with self.assertRaisesRegex(ValueError, "会话"):
                jobs.check_attempt(job, job / n, "author", self.case)

        with self.assertRaisesRegex(ValueError, "会话"):
            pipeline.show(self.run_dir, self.case)

    def interrupted_author(self, version, *, stage=None):
        with patch.object(pipeline, "snapshot"):
            pipeline.author(self.run_dir, self.case, version, stage=stage)
        job = self.run_dir / version / "author"
        first = job / "1"
        for file in ("process.json", "answer.txt"):
            (first / file).unlink()
        stream = first / "run.events.jsonl"
        stream.write_bytes(b"".join(stream.read_bytes().splitlines(keepends=True)[:2]))
        (first / "status.json").write_text(json.dumps({
            "state": "running", "ok": False, "exit_code": None, "pid": 99999999, "start_ticks": 1
        }))
        return job

    def stop_dispatch(self):
        from strata.dispatch import runner
        execute = runner._execute
        def stop(*args):
            result = execute(*args)
            stream = args[1] / "run.events.jsonl"
            stream.write_bytes(b"".join(stream.read_bytes().splitlines(keepends=True)[:2]))
            result.update(exit_code=-9, interrupted=True, gpu_lock_released=True)
            result.pop("stdout_arrivals")
            return result

        return patch.object(runner, "_execute", stop)

    def test_explicit_resume_requires_exact_thread_and_fresh_copy(self):
        from strata import usage
        original_probe = self.probe
        def probe(*args):
            return {**original_probe(*args), "harness_sha256": "a" * 64}
        self.enterContext(patch.object(isolation, "probe", probe))
        with self.stop_dispatch(), self.assertRaisesRegex(ValueError, "未完成"):
            self.draft()
        job = self.v0 / "author"
        thread = dispatch.verify(job / "1")["thread_id"]
        original = cf.manifest(job / "1")
        sessions = job / "session-1/sessions"
        saved = isolation.session_file(sessions, thread)
        content = saved.read_bytes()
        def resume(selected=thread):
            pipeline.author(self.run_dir, self.case, "v0", resume_thread=selected)
        with self.assertRaisesRegex(ValueError, "原作者线程"):
            resume(str(uuid4()))
        saved.write_bytes(content + b"{}\n")
        with self.assertRaisesRegex(ValueError, "会话摘要"):
            resume()
        saved.write_bytes(content)
        self.assertFalse((job / "interruption.json").exists())
        with patch.object(isolation, "command", side_effect=ValueError("预派发失败")), self.assertRaises(ValueError):
            resume()
        self.assertTrue((job / "interruption.json").is_file())
        self.assertFalse((job / "2").exists())
        with self.assertRaisesRegex(ValueError, "恢复方式"):
            pipeline.author(self.run_dir, self.case, "v0", recover=True)
        with self.assertRaisesRegex(ValueError, "明确选择"):
            self.draft()
        resume()
        second = isolation.session_file(job / "session-2/sessions", thread)
        self.assertFalse(second.samefile(saved))
        self.assertEqual(saved.read_bytes(), content)
        self.assertEqual(second.read_bytes(), content + b"{}\n")
        self.assertEqual(original, cf.manifest(job / "1"))
        flags = cf.read(job / "2/request.json")["argv"]
        self.assertEqual(flags[-3:], ["resume", thread, "-"])
        self.assertNotIn("--no-subagents", flags)
        self.assertIn("multi_agent", flags)
        self.assertEqual(jobs.thread_ids(job), [thread])
        counts = usage.collect(job, "author", self.case)
        self.assertEqual(len(counts["attempts"]), 2)
        self.assertIsNone(counts["totals"]["total_tokens"])
        self.assertGreater(counts["totals"]["elapsed_seconds"], 0)
        reviews.review(self.v0, self.case)
        self.assertEqual(len(reviews.verify_decision(self.v0, self.case)["threads"]), 3)

    def test_resume_cli_rejected_before_thread_start(self):
        from strata import usage
        original_probe = self.probe
        def probe(*args):
            return {**original_probe(*args), "harness_sha256": "a" * 64}
        self.enterContext(patch.object(isolation, "probe", probe))
        with self.stop_dispatch(), self.assertRaises(ValueError):
            self.draft()
        job = self.v0 / "author"
        tid = dispatch.verify(job / "1")["thread_id"]
        def rejected(*args, **kw):
            session = isolation.session_file(kw["session"], tid)
            before = session.read_bytes()
            argv = self.command(*args, **kw)
            session.write_bytes(before)
            marker = kw["expected_marker"]
            argv[2] = f"import sys; print({marker!r}, file=sys.stderr); sys.exit(2)"
            return argv
        with patch.object(isolation, "command", rejected), self.assertRaisesRegex(ValueError, "未完成"):
            pipeline.author(self.run_dir, self.case, "v0", resume_thread=tid)
        self.assertFalse((self.v0 / "snapshot.json").exists())
        self.assertEqual((job / "2/run.events.jsonl").stat().st_size, 0)
        self.assertFalse(dispatch.verify(job / "2")["thread_id"])
        result = usage.collect(job, "author", self.case)
        self.assertEqual([a["state"] for a in result["attempts"]], ["interrupted", "failed"])
        self.assertIsNone(result["totals"]["total_tokens"])
        self.assertFalse((job / "3").exists())

    def test_author_recovery_keeps_studies_with_original_deadline_and_evidence(self):
        for version in ("v0", "v1"):
            job = self.interrupted_author(version)
            files = cf.manifest(job / "1")
            clock = cf.read(job / "clock.json")
            with self.assertRaisesRegex(ValueError, "未收齐"):
                pipeline.author(self.run_dir, self.case, version)
            pipeline.author(self.run_dir, self.case, version, recover=True)
            self.assertEqual(cf.manifest(job / "1"), files)
            self.assertEqual(cf.read(job / "clock.json"), clock)
            self.assertLess(cf.read(job / "2/request.json")["timeout"], cf.read(job / "1/request.json")["timeout"])
            self.assertIn("studies/check.py", cf.read(job / "probe-2.json")["retry_files"])
            trace = caps.report(self.run_dir, version)
            self.assertEqual(trace["attempt"], "2")
            self.assertEqual(trace["prior_attempt"], dict(attempt="1", state="interrupted", resources=[]))
            reviews.review(job.parent, self.case)
            reviews.verify_decision(job.parent, self.case)
            with self.assertRaises(ValueError):
                pipeline.author(self.run_dir, self.case, version, recover=True)
            self.assertEqual(self.launched.count(("author", version)), 2)
        (job / "1/stderr.log").write_text("changed")
        with self.assertRaisesRegex(ValueError, "中断证据"):
            reviews.verify_decision(self.v1, self.case)

    def test_resource_mentions_are_separate_for_interrupted_authors(self):
        source = self.root / "tips"
        source.mkdir()
        (source / "README.md").write_text("Local tip")
        pack = self.root / "registered"
        digest = caps.pack(source, pack, "tips", "guide", "经验", ["README.md"], [])
        self.run_dir = self.root / "with_pack"
        cf.prepare(self.opts[0], self.run_dir, *self.opts[2:], packs=[(pack, digest)])
        self.case = cf.load_case(self.run_dir)
        job = self.interrupted_author("v0")
        event = dict(type="item.completed", item=dict(type="command_execution",
                     command="cat tools/capabilities/tips/README.md", exit_code=0))
        with (job / "1/run.events.jsonl").open("a") as stream:
            stream.write(json.dumps(event) + "\n")
        pipeline.author(self.run_dir, self.case, "v0", recover=True)
        trace = caps.report(self.run_dir, "v0")
        self.assertEqual(trace["resources"][0]["command_mentions"], [])
        self.assertEqual(trace["prior_attempt"]["resources"][0]["command_mentions"], [dict(line=3, exit_code=0)])

    def test_author_recovery_requires_original_and_unmodified_inputs(self):
        def recover():
            pipeline.author(self.run_dir, self.case, "v0", recover=True)
        with self.assertRaises(ValueError):
            recover()
        self.assertFalse(self.v0.exists())
        job = self.interrupted_author("v0")
        with patch.object(dispatch, "active", return_value=True), self.assertRaisesRegex(ValueError, "退出"):
            recover()
        with patch.object(time, "time", return_value=time.time() + 3601), self.assertRaisesRegex(ValueError, "窗口"):
            recover()
        record = job / "1/status.json"
        data = cf.read(record)
        for field, value in (("pid", 0), ("pid", -1), ("start_ticks", "1"), ("start_ticks", -1)):
            record.write_text(json.dumps({**data, field: value}))
            self.assertIsNone(dispatch.active(job / "1"))
            with self.assertRaisesRegex(ValueError, "退出"):
                recover()
        record.write_text(json.dumps(data))
        request = job / "1/request.json"
        data = cf.read(request)
        for value in (-1, 0, False, True, "600"):
            request.write_text(json.dumps({**data, "timeout": value}))
            with self.assertRaisesRegex(ValueError, "不在本轮时限"):
                recover()
        request.write_text(json.dumps(data))
        (self.run_dir / "work/v0/assets/unlisted").touch()
        with self.assertRaisesRegex(ValueError, "重试时作者材料"):
            recover()
        self.assertFalse((job / "interruption.json").exists())
        self.assertFalse((job / "2").exists())

    def orphan(self):
        self.draft()
        reviews.send_review(self.v0, "visual", self.case, threading.Event())
        folder = self.v0 / "visual"
        attempt = folder / "1"
        for file in ("process.json", "answer.txt"):
            (attempt / file).unlink()
        stream = attempt / "run.events.jsonl"
        stream.write_bytes(b"".join(stream.read_bytes().splitlines(keepends=True)[:2]))
        (attempt / "status.json").write_text(json.dumps({
            "state": "running", "ok": False, "exit_code": None, "pid": 99999999, "start_ticks": 1
        }))
        return folder

    def test_explicit_recovery_reuses_clock_and_keeps_interrupted_stream(self):
        folder = self.orphan()
        original = cf.manifest(folder / "1")
        clock = cf.read(folder / "clock.json")
        with self.assertRaisesRegex(ValueError, "未收齐"):
            reviews.send_review(self.v0, "visual", self.case, threading.Event())
        self.assertFalse((folder / "2").exists())
        jobs.interrupted_review(folder, self.case, record=True)
        with self.assertRaises(ValueError):
            jobs.result(folder, "visual", self.case)
        reviews.review(self.v0, self.case)
        reviews.review(self.v0, self.case)
        pipeline.show(self.run_dir, self.case)
        self.assertEqual(reviews.verify_decision(self.v0, self.case)["state"], "revise")
        self.assertEqual(self.launched.count(("visual", "v0")), 2)
        self.assertEqual(original, cf.manifest(folder / "1"))
        self.assertEqual(clock, cf.read(folder / "clock.json"))
        self.assertLess(cf.read(folder / "2/request.json")["timeout"], cf.read(folder / "1/request.json")["timeout"])
        with self.assertRaises(ValueError):
            jobs.interrupted_review(folder, self.case, record=True)
        (folder / "1/stderr.log").write_text("改写")
        with self.assertRaisesRegex(ValueError, "中断证据"):
            reviews.verify_decision(self.v0, self.case)

    def test_recovered_review_cannot_drop_session_digest(self):
        folder = self.orphan()
        jobs.interrupted_review(folder, self.case, record=True)
        reviews.review(self.v0, self.case)
        path = folder / "interruption.json"
        info = cf.read(path)
        info.pop("session_sha256")
        for changed in (info, dict(info, session_sha256=None)):
            path.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "中断会话摘要"):
                reviews.verify_decision(self.v0, self.case)

    def test_thread_alias_is_not_an_independent_session(self):
        key = "abcdef00-0000-0000-0000-000000000042"
        path = self.root / f"rollout-test-{key}.jsonl"
        path.write_text(json.dumps({"type": "session_meta", "payload": {"id": key.upper()}}) + "\n")
        with self.assertRaisesRegex(ValueError, "线程"):
            isolation.check_rollout(path, key.upper())

    def test_no_recovery_for_live_expired_or_inconsistent_reviews(self):
        folder = self.orphan()
        with patch.object(dispatch, "active", return_value=True), self.assertRaisesRegex(ValueError, "退出"):
            jobs.interrupted_review(folder, self.case, record=True)
        with patch.object(time, "time", return_value=time.time() + 1201), self.assertRaisesRegex(ValueError, "窗口"):
            jobs.interrupted_review(folder, self.case, record=True)
        stream = folder / "1/run.events.jsonl"
        raw = stream.read_bytes()
        for tail in (b'{"type":"turn.completed"}', b'{"type":"item.completed","item":{"type":"error"}}',
                     b'{"type":"item.started","model":"other"}', b'{',
                     b'{"type":"item.completed","item":{"type":"agent_message","text":"done"}}'):
            stream.write_bytes(raw + tail)
            with self.assertRaisesRegex(ValueError, "非单纯中断"):
                jobs.interrupted_review(folder, self.case, record=True)
        self.assertFalse((folder / "interruption.json").exists())
        self.assertFalse((folder / "2").exists())

    def test_gap_never_passes(self):
        self.draft()
        self.mode = "gap"
        with self.assertRaises(ValueError):
            reviews.review(self.v0, self.case)
        self.assertEqual(reviews.verify_decision(self.v0, self.case)["state"], "incomplete")
        with self.assertRaises(ValueError):
            pipeline.author(self.run_dir, self.case, "v1", self.opts[2])

    def test_no_still(self):
        self.mode = "no-still"
        for _ in range(2):
            with self.assertRaises((ValueError, OSError)):
                self.draft()
        self.assertEqual(len(self.launched), 1)
        self.assertFalse((self.v0 / "snapshot.json").exists())

    def test_invalid_report(self):
        self.draft()
        self.mode = "bad-json"
        with self.assertRaises(ValueError):
            reviews.review(self.v0, self.case)
        self.assertFalse((self.v0 / "decision.json").exists())

    def test_no_view(self):
        self.draft()
        self.mode = "no-view"
        with self.assertRaises(ValueError):
            reviews.review(self.v0, self.case)
        self.assertFalse((self.v0 / "decision.json").exists())

    def test_old_loss_does_not_count(self):
        pair = report("compare")
        pair["findings"] = [dict(file="A.png", severity="P1", detail="远眼留白不足")]
        for current, state in (("v0", "revise"), ("v1", "accepted")):
            decision = reviews.assess({"compare": pair}, {"A": "v0", "B": "v1"}, current)
            self.assertEqual(decision["state"], state)

    def test_only_current_losses_reach_second_repair_and_no_third_round(self):
        self.draft()
        reviews.review(self.v0, self.case)
        pipeline.author(self.run_dir, self.case, "v1")
        self.mode = "both-sides"
        reviews.review(self.v1, self.case)
        decision = reviews.verify_decision(self.v1, self.case)
        self.assertEqual(decision["state"], "revise")
        self.assertEqual(len(decision["losses"]), 2)
        self.assertEqual([i["version"] for i in decision["issues"]], ["v1"])
        self.mode = None
        pipeline.author(self.run_dir, self.case, "v2")
        v2 = self.run_dir / "v2"
        task = cf.read(v2 / "task.json")
        self.assertEqual(task["changes"], [])
        for loss in decision["losses"]:
            self.assertEqual(loss["version"] == "v1", loss["detail"] in task["handoff"])
        reviews.review(v2, self.case)
        last = reviews.verify_decision(v2, self.case)
        self.assertEqual(last["state"], "accepted")
        self.assertEqual(len(set(last["threads"])), 11)
        with patch.object(sys, "argv", ["strata", "repair", str(self.run_dir), "--from", "v2"]), \
                redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stop:
            pipeline.main()
        self.assertEqual(stop.exception.code, 2)
        self.assertFalse((self.run_dir / "v3").exists())
        self.assertEqual(len(self.launched), 11)

    def test_base_freeze_includes_local_modules_and_excludes_private_files(self):
        dest = self.root / "独立副本"
        digest = base.freeze(dest)
        self.assertEqual(digest, self.case["base_sha256"])
        files = cf.manifest(dest)
        self.assertEqual(set(files), {*base.RUNTIME, *base.EXTRAS, "SHA256SUMS"})
        self.assertIn("src/strata/checkpoint.py", files)
        self.assertIn("src/strata/library.py", files)
        self.assertIn("docs/creative-review.md", files)
        for name in caps.STYLES:
            self.assertIn(f"src/strata/styles/{name}/README.md", files)
        self.assertIn("src/strata/capabilities.py", base.RUNTIME)
        self.assertIn("src/strata/review_views.py", base.RUNTIME)
        result = subprocess.run([dest / "strata", "base"], cwd=self.root, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), digest)
        self.assertFalse(any(name.startswith("private/") for name in files))
        with self.assertRaises(ValueError):
            base.freeze(dest)
        with self.assertRaises(ValueError):
            base.freeze(self.run_dir / "copy")
        with patch.object(base, "REPO", dest):
            self.assertEqual(digest, base.identity())
            (dest / "src/strata/checkpoint.py").write_text("# changed")
            self.assertNotEqual(digest, base.identity())
            with redirect_stdout(StringIO()) as text:
                pipeline.show(self.run_dir, self.case)
            self.assertIn("建项基座与当前不同", text.getvalue())

    def test_brief_and_whitelist(self):
        self.assertEqual(self.case["asset"], "assets/base.fbx")
        self.assertEqual(len(self.case["references"]), 1)
        self.assertEqual(set(self.case["inputs"]), {"AGENTS.md", "TOOLS.md", "assets/base.fbx",
                         "ref/001.jpg", *["tools/" + name for name in cf.TOOLS]})
        with self.assertRaises(ValueError):
            cf.prepare(*self.opts)
        for goal in ("角色由Codex绘制", "返修稿", "参考文件是scene.blend的渲染", "/root/path", ""):
            self.opts[2].write_text(goal)
            with self.assertRaises(ValueError):
                cf.visual_text(self.opts[2])

    def test_lock_and_invalid_input(self):
        with pipeline.exclusive(self.run_dir):
            with self.assertRaises(ValueError):
                with pipeline.exclusive(self.run_dir):
                    self.fail("重复锁不应成功")
        (self.run_dir / "input/AGENTS.md").write_text("stale")
        with self.assertRaises(ValueError):
            cf.load_case(self.run_dir)

    def test_status_tracks_lock_and_existing_clock_without_changing_evidence(self):
        self.draft()
        deadline = jobs.new_job(self.v0 / "engineering", "engineering", self.case)
        with pipeline.exclusive(self.run_dir):
            self.assertTrue(pipeline.dispatch_busy(self.run_dir))
            before = cf.manifest(self.run_dir)
            with redirect_stdout(StringIO()) as text:
                pipeline.show(self.run_dir, self.case)
            self.assertIn("仍持有锁", text.getvalue())
            self.assertIn("engineering 已开始计时", text.getvalue())
            self.assertIn(jobs.utc(deadline), text.getvalue())
            self.assertEqual(cf.manifest(self.run_dir), before)
        self.assertFalse(pipeline.dispatch_busy(self.run_dir))
        self.assertEqual(len(self.launched), 1)
