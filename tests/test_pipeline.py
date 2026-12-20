"""本地全链路仿真。使用小图、模拟命令与隔离记录，不连接模型。"""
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

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from strata import briefs
from strata import casefiles as cf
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
        self.run_dir = self.root / "证据"
        self.opts = (project, self.run_dir, brief, refs, mesh, "30x20", blender)
        self.stdout = redirect_stdout(StringIO())
        self.enterContext(self.stdout)
        self.opts += (dict(model="test-model", effort="medium", author_seconds=3600, review_seconds=1200,
                           gpu_lock=str(self.root / "gpu.lock"), codex="codex"),)
        cf.prepare(*self.opts)
        self.case = cf.load_case(self.run_dir)
        self.v0 = self.run_dir / "v0"
        self.v1 = self.run_dir / "v1"
        self.launched = []
        self.mode = None
        self.enterContext(patch.object(isolation, "command", self.command))
        self.enterContext(patch.object(isolation, "probe", self.probe))
        lock = self.root / "gpu.lock"
        lock.touch()
        self.enterContext(patch.object(isolation, "LOCK", lock))
        self.enterContext(patch.object(inspection, "local", self.native))

    def probe(self, work, *unused):
        return {"marker": "STRATA_ISOLATED " + isolation.fingerprint(work)}

    def native(self, work, blender, args, log, *unused):
        self.assertFalse((work / "ref").exists())
        self.assertFalse((work / "engineering-reference.png").exists())
        log.write_text("模拟本机检查")
        if args[0] == "check":
            cf.save(work / "geometry.json", {"mode": "VIEWPORT", "objects": {"test": {}}})
        elif args[0] == "run":
            (work / "scene.blend").write_text("重建")
        else:
            still(work / args[-1])

    def command(self, work, role, blender, args, config):
        version = work.name if role == "author" else work.parent.parent.name
        marker = self.probe(work)["marker"]
        self.launched.append((role, version))
        key = f"{role}/{version}/{len(self.launched)}"
        events = [{"type": "thread.started", "thread_id": key}, {"type": "turn.started"}]
        if self.mode == "transient":
            events.append({"type": "turn.failed", "error": {"message": "HTTP 503 Service unavailable"}})
        else:
            if role == "author":
                (work / "src").mkdir(exist_ok=True)
                (work / "src/build.py").write_text("test")
                (work / "scene.blend").write_text("模拟场景")
                if self.mode != "no-still":
                    still(work / "render.png")
                (work / "studies").mkdir(exist_ok=True)
                (work / "studies/check.py").write_text("# local study")
                answer = "模拟交付"
            else:
                data = report(role)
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
                *isolation.NAMESPACE, "bash", str(cf.ROOT / "sandbox.sh"), str(work), role,
                str(blender), "runtime", "python", "packages", "uv", "mock", *args]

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

    def test_engineering_selection_errors(self):
        run = self.root / "未建项"
        for index in (0, -1, 2, True):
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

    def test_single_transient_retry_and_stop(self):
        self.mode = "transient"
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.draft()
        self.assertEqual(len(self.launched), 2)
        first, second = [cf.read(self.v0 / f"author/{n}/request.json") for n in (1, 2)]
        self.assertGreater(first["timeout"], second["timeout"])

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
