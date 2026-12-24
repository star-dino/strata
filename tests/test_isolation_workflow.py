"""无图像依赖的流程操作、失败重试、人工选择与来源复核。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from strata import base


class Workflow(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ledger = self.root / "books/test"
        self.plan = self.root / "plan.toml"
        self.plan.write_text('''name = "one"
purpose = "验证阶段间传递"
[[stage]]
id = "first"
kind = "script"
decision = true
[[stage]]
id = "next"
kind = "script"
requires = ["first"]
''')

    def call(self, *args, ok=True):
        command = [sys.executable, "-S", base.REPO / "src/cli.py", "workflow", *args]
        result = subprocess.run(command, capture_output=True, text=True, timeout=80)
        self.assertEqual(ok, result.returncode == 0, result.stderr or result.stdout)
        return json.loads(result.stdout) if ok else result.stderr

    def test_unknown_fields_and_forward_reference(self):
        self.plan.write_text(self.plan.read_text().replace('["first"]', '["next"]'))
        self.call("start", self.ledger, self.plan, ok=False)
        self.plan.write_text(self.plan.read_text() + "approve = true\n")
        self.call("start", self.ledger, self.plan, ok=False)
        self.assertFalse(self.ledger.exists())

    def test_start_seals_plan_and_mode(self):
        head = self.call("start", self.ledger, self.plan)["head"]
        self.call("add", self.ledger, "first", self.root, ok=False)
        self.call("report", self.ledger, "--head", head)
        self.call("report", self.ledger, "--head", "0" * 64, ok=False)
        self.call("collect", self.ledger, ok=False)
        self.call("start", self.ledger, self.plan, ok=False)
        with (self.ledger / "plan.json").open("a") as output:
            output.write(" ")
        self.assertIn("计划已变动", self.call("report", self.ledger, ok=False))

    @unittest.skipUnless(os.getenv("STRATA_TEST_LAYERFS"), "需要真实 LayerFS")
    def test_delivery_retry_dependency_and_decision(self):
        self.call("start", self.ledger, self.plan)
        source = self.root / "src"
        source.mkdir()
        (source / "run.py").write_text('from pathlib import Path\nPath("out.txt").write_text("ok")')
        gate = source / "check.py"
        gate.write_text("raise SystemExit(2)")

        def execute(stage, directory, ok=True):
            return self.call("step", self.ledger, stage, source, self.root / directory, "--output",
                             "out.txt", "--layerfs", os.environ["STRATA_TEST_LAYERFS"], ok=ok)

        execute("next", "blocked", ok=False)
        execute("first", "bad", ok=False)
        self.assertFalse((self.root / "bad/envelope.json").exists())
        gate.write_text('from pathlib import Path\nassert Path("out.txt").read_text() == "ok"')
        approved = execute("first", "src/../good")
        execute("next", "blocked", ok=False)
        self.assertFalse((self.root / "blocked").exists())
        self.call("decide", self.ledger, "first", approved["artifact"], "--choice", "use",
                  "--reason", "单测模拟决定", "--seconds", "0")
        with (source / "run.py").open("a") as output:
            output.write('\nassert Path("inputs/first/out.txt").read_text() == "ok"')
        last = execute("next", "finish")
        data = self.call("report", self.ledger, "--head", last["head"])
        self.assertEqual((data["state"], data["attempts"], data["failed_attempts"]), ("delivered", 3, 1))
        self.assertEqual(data["cost"]["human_seconds"]["total"], 0)
        self.assertIsNone(data["cost"]["output_tokens"]["total"])
        self.assertEqual(self.call("list", self.ledger.parent, "--name", "one")[0]["head"], last["head"])
        self.assertEqual(self.call("list", self.ledger.parent, "--model", "unknown"), [])
        self.assertNotIn("单测模拟决定", json.dumps(data, ensure_ascii=False))
        (self.root / "bad/check.stderr").write_text("changed")
        self.assertIn("来源与入账时不符", self.call("report", self.ledger, ok=False))
