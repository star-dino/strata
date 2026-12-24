"""离线单步，真实脚本、独立检查和按摘要交接。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from strata import isolation, steps


class ScriptSteps(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "source"
        self.src.mkdir()
        (self.src / "data.txt").write_text("ready")
        (self.src / "run.py").write_text(
            'from pathlib import Path\n'
            'assert not Path("check.py").exists()\n'
            'Path("result.txt").write_text(Path("data.txt").read_text().upper())')
        (self.src / "check.py").write_text(
            'from pathlib import Path\n'
            'assert not Path("run.py").exists()\n'
            'assert Path("result.txt").read_text() == "READY"')

    def launch(self, name, *extra, ok=True):
        cmd = [sys.executable, "-S", isolation.REPO / "src/cli.py", "step", self.src,
               self.root / name, "--layerfs", os.environ["STRATA_TEST_LAYERFS"],
               "--file", "data.txt", "--output", "result.txt", *extra]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=75)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        if ok:
            return proc.stdout.strip()
        run = self.root / name
        self.assertFalse((run / "envelope.json").exists())
        events = (run / "step.events.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(events[-1])["event"], "attempt.failed")
        return proc.stderr

    def test_no_image_or_model_dependencies(self):
        script = """
from pathlib import Path
from importlib.util import find_spec
import os
assert not any(Path(p).exists() for p in (
    '/opt/packages','/opt/cli','/opt/report.json','/opt/strata-blender',
    '/root/.codex/auth.json','/tmp/base_gpu.lock','/dev/dxg'))
assert not find_spec('PIL') and not find_spec('numpy')
assert not os.environ.get("BLENDER_BIN")
"""
        cmd = isolation.command(self.src, "script", None, ["uv", "run", "--no-project",
                                "python", "-I", "-c", script], login=False)
        subprocess.run(cmd, cwd="/", capture_output=True, check=True, timeout=20)
        self.assertIn("--net", cmd)
        with self.assertRaises(ValueError):
            isolation.command(self.src, "script", self.root, ["true"], login=False)
        with self.assertRaises(ValueError):
            isolation.command(self.src, "script", None, ["true"], login=False, session=self.root)

    @unittest.skipUnless(os.getenv("STRATA_TEST_LAYERFS"), "需要真实 LayerFS")
    def test_pass_forward_and_refuse_drift(self):
        key = self.launch("first")
        a = self.root / "first"
        self.assertEqual(key, steps.sha(a / "envelope.json"))
        first = steps.receipt(a, {})
        self.assertEqual(first["artifact"], key)
        self.assertEqual(first["files"], steps.manifest(a / "delivery"))
        self.assertEqual(first["environment"], steps.read(a / "request.json")["environment"])
        attempt, = first["attempts"]
        self.assertTrue(attempt["ok"])
        self.assertEqual((attempt["run_exit_code"], attempt["check_exit_code"]), (0, 0))
        self.assertEqual(attempt["events_sha256"], steps.sha(a / "step.events.jsonl"))
        self.assertAlmostEqual(attempt["finished_at"] - attempt["started_at"],
                               attempt["elapsed_seconds"], places=5)
        self.assertEqual(len(steps.read(a / "envelope.json")["history"]), 2)
        runtime = steps.read(a / "request.json")["environment"]["step_files"]
        self.assertIn("src/strata/isolation.py", runtime)
        self.assertIn("src/strata/layerfs_worker.py", runtime)
        self.assertFalse(any(k.endswith(("casefiles.py", "briefs.py", "blender.sh", "still.py", "codex.py")) for k in runtime))
        with (self.src / "run.py").open("a") as f:
            f.write('\nassert Path("inputs/upstream/result.txt").read_text() == "READY"')
        upstream = ["--from-envelope", "upstream", a, key]
        b = self.root / "next"
        next_key = self.launch("next", *upstream)
        self.assertEqual(steps.read(self.root / "next/envelope.json")["parents"]["upstream"], key)
        before = steps.manifest(b / "frozen")
        receipt = steps.receipt(b, {"upstream": key})
        self.assertEqual(receipt["artifact"], next_key)
        self.assertEqual(receipt["inputs"], {"upstream": key})
        self.assertEqual(receipt["input_files"], {"upstream": first["files"]})
        self.assertEqual(steps.manifest(b / "frozen"), before)
        with self.assertRaises(ValueError):
            steps.receipt(b, {"upstream": "0" * 64})
        (b / "frozen/inputs/upstream/result.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError, "冻结输入"):
            steps.receipt(b, {"upstream": key})
        self.assertIn("交接摘要", self.launch("other", *upstream[:-1], "0" * 64, ok=False))
        (a / "delivery/result.txt").write_text("changed")
        self.assertIn("交接内容", self.launch("drift", *upstream, ok=False))
        self.assertFalse((self.root / "drift/work").exists())
        (a / "delivery/result.txt").write_text("READY")
        (a / "check.stdout").write_text("changed")
        self.assertIn("来源凭据", self.launch("logs", *upstream, ok=False))

    @unittest.skipUnless(os.getenv("STRATA_TEST_LAYERFS"), "需要真实 LayerFS")
    def test_rejection_and_failures_have_receipts(self):
        (self.src / "check.py").write_text("raise SystemExit(7)")
        self.assertIn("检查脚本", self.launch("reject", ok=False))
        (self.src / "run.py").write_text("raise SystemExit(3)")
        self.assertIn("执行脚本", self.launch("abort", ok=False))
        self.assertTrue((self.root / "abort/history/steps/000001.json").is_file())
        self.assertIn("文件名", self.launch("invalid", "--file", "../other", ok=False))
        for name, codes in [("reject", (0, 7)), ("abort", (3, None)), ("invalid", (None, None))]:
            receipt = steps.receipt(self.root / name, {})
            self.assertIsNone(receipt["artifact"])
            self.assertEqual(receipt["environment"] is None, name == "invalid")
            attempt, = receipt["attempts"]
            self.assertFalse(attempt["ok"])
            self.assertEqual((attempt["run_exit_code"], attempt["check_exit_code"]), codes)
            self.assertEqual(len(attempt["logs"]), {"reject": 4, "abort": 2, "invalid": 0}[name])
            self.assertEqual(len(attempt["history"]), 0 if name == "invalid" else 2)
            self.assertEqual(json.loads(json.dumps(receipt)), receipt)
        (self.root / "reject/check.stderr").unlink()
        with self.assertRaisesRegex(ValueError, "日志"):
            steps.receipt(self.root / "reject", {})
        path = self.root / "abort/step.events.jsonl"
        path.write_text("".join(path.read_text().splitlines(keepends=True)[:-1]))
        with self.assertRaises(ValueError):
            steps.receipt(self.root / "abort", {})

    @unittest.skipUnless(os.getenv("STRATA_TEST_LAYERFS"), "需要真实 LayerFS")
    def test_receipt_checks_semantics_even_with_fresh_digests(self):
        self.launch("tampered")
        folder = self.root / "tampered"
        path = folder / "step.events.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        envelope = steps.read(folder / "envelope.json")
        original = path.read_text()
        for index, changes in [(4, {"exit_code": 7}), (2, {"event": "run.started"}),
                               (3, {"input_sha256": "0" * 64}), (3, {"host_ns": 1})]:
            with self.subTest(changes=changes):
                edited = rows.copy()
                edited[index] = dict(edited[index], **changes)
                path.write_text("".join(json.dumps(row) + "\n" for row in edited))
                envelope["events_sha256"] = steps.sha(path)
                (folder / "envelope.json").write_text(json.dumps(envelope))
                with self.assertRaises(ValueError):
                    steps.receipt(folder, {})
        path.write_text(original)
        request = steps.read(folder / "request.json")
        request["outputs"] = ["other.txt"]
        (folder / "request.json").write_text(json.dumps(request))
        envelope.update(events_sha256=steps.sha(path), request_sha256=steps.sha(folder / "request.json"))
        (folder / "envelope.json").write_text(json.dumps(envelope))
        with self.assertRaisesRegex(ValueError, "输出名单"):
            steps.receipt(folder, {})
