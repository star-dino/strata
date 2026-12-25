"""仅用本地模拟派发复核计量，不连接模型。"""
import json
import unittest
from unittest.mock import patch

import test_pipeline
from strata import capabilities, casefiles, pipeline, reviews, usage
from strata.dispatch import runner


RATES = {"input": 2, "cached_input": .5, "output": 8}


def simulated_usage(cached, items=()):
    """在模拟派发形成正式收据之前追加公开事件。"""
    execute = runner._execute

    def emit(*args, **kw):
        result = execute(*args, **kw)
        path = args[1] / "run.events.jsonl"
        events = [json.loads(s) for s in path.read_bytes().splitlines()]
        events[-1]["usage"] = dict(input_tokens=100, cached_input_tokens=cached, output_tokens=20,
                                   reasoning_output_tokens=10)
        if items:
            events[2:2] = [dict(type="item.completed", item=i) for i in items]
            events.insert(2, dict(type="item.started", item=items[0]))
        path.write_text("".join(json.dumps(e) + "\n" for e in events))
        result.pop("stdout_arrivals", None)  # 改写了模拟流，按无接收时间的旧收据测试。
        return result

    return patch.object(runner, "_execute", emit)


class Usage(unittest.TestCase):
    def setUp(self):
        self.trial = test_pipeline.Trial()
        self.addCleanup(self.trial.doCleanups)
        self.trial.setUp()

    def test_official_evidence_and_direct_commands(self):
        t = self.trial
        package = t.root / "kit"
        src = t.root / "tool"
        src.mkdir()
        (src / "README.md").write_text("Test tool")
        (src / "measure.py").write_text("raise RuntimeError('should not be imported')")
        digest = capabilities.pack(src, package, "kit", "tool", "test", ["README.md", "measure.py"], [])
        run = t.root / "with-kit"
        casefiles.prepare(t.opts[0], run, *t.opts[2:], packs=[(package, digest)])
        case = casefiles.load_case(run)
        script = "tools/capabilities/kit/measure.py"
        commands = [f"cat {script}", f"echo 'python {script}'", f"cp {script} src/m.py",
                    f"/bin/bash -lc 'uv run --no-project python {script} --value private-argument'",
                    f"bash tools/blender.sh run {script}", f"python {script}.old",
                    f"cat file; python {script}", "python src/m.py"]
        items = [dict(type="command_execution", command=cmd, exit_code=int(i == 4))
                 for i, cmd in enumerate(commands)]
        items += [dict(type="tool_call", tool="view_image"), dict(type="tool_call", tool="exec")]
        with simulated_usage(80, items):
            pipeline.author(run, case, "v0")
        job = run / "v0/author"
        before = casefiles.manifest(job)
        result = usage.collect(job, "author", case, RATES)
        self.assertEqual(before, casefiles.manifest(job))
        self.assertEqual(result["rates"], RATES)
        totals = result["totals"]
        self.assertEqual(totals["uncached_input_tokens"], 20)
        self.assertEqual(totals["total_tokens"], 120)
        self.assertEqual(totals["estimated_cost"], 0.00024)
        self.assertEqual(totals["tools"], {"exec": 1, "view_image": 1})
        self.assertEqual((totals["commands"], totals["successful_commands"]), (8, 7))
        pack, = result["attempts"][0]["capabilities"]
        self.assertEqual(pack["sha256"], digest)
        self.assertEqual(pack["command_mentions"], list(range(4, 11)))
        self.assertEqual(pack["direct_calls"], [{"line": 7, "exit_code": 0}, {"line": 8, "exit_code": 1}])
        self.assertNotIn("private-argument", json.dumps(result))
        self.assertNotIn("thread_id", json.dumps(result))
        self.assertIsNone(usage.collect(job, "author", case)["totals"]["estimated_cost"])
        reviews.review(run / "v0", case)
        visual = usage.collect(run / "v0/visual", "visual", case)
        self.assertEqual(visual["attempts"][0]["capabilities"], [])
        self.assertEqual(visual["totals"]["tools"]["view_image"], 1)

    def test_failure_and_retries_not_silently_lost(self):
        t = self.trial
        t.mode = "transient"
        with self.assertRaises(ValueError):
            pipeline.author(t.run_dir, t.case, "v0")
        job = t.v0 / "author"
        result = usage.collect(job, "author", t.case, RATES)
        self.assertEqual([row["state"] for row in result["attempts"]], ["failed", "failed"])
        self.assertIsNone(result["totals"]["total_tokens"])
        self.assertIsNone(result["totals"]["estimated_cost"])
        self.assertEqual(result["totals"]["elapsed_seconds"],
                         sum(row["elapsed_seconds"] for row in result["attempts"]))
        with (job / "1/run.events.jsonl").open("a") as stream:
            stream.write("{}\n")
        with self.assertRaisesRegex(ValueError, "摘要不一致"):
            usage.collect(job, "author", t.case)

    def test_interrupted_elapsed_unknown(self):
        t = self.trial
        job = t.interrupted_author("v0")
        with simulated_usage(0):
            pipeline.author(t.run_dir, t.case, "v0", recover=True)
        result = usage.collect(job, "author", t.case, RATES)
        first, second = result["attempts"]
        self.assertEqual(first["state"], "interrupted")
        self.assertEqual(first["events_sha256"], casefiles.sha(job / "1/run.events.jsonl"))
        self.assertTrue(second["ok"])
        self.assertEqual(second["input_tokens"], 100)
        self.assertEqual(second["estimated_cost"], .00036)
        self.assertIsNone(result["totals"]["elapsed_seconds"])
        self.assertIsNone(result["totals"]["input_tokens"])
        self.assertIsNone(result["totals"]["estimated_cost"])
        (job / "2").rename(job / "missing")
        with self.assertRaisesRegex(ValueError, "尝试目录"):
            usage.collect(job, "author", t.case)

    def test_partial_usage_and_invalid_inputs(self):
        receipt = {"usage": {"input_tokens": 100, "output_tokens": 6}, "event_counts": {"turn.completed": 1}}
        counts = usage._tokens(receipt, RATES)
        self.assertEqual(counts["total_tokens"], 106)
        self.assertIsNone(counts["uncached_input_tokens"])
        self.assertIsNone(counts["estimated_cost"])
        for invalid in (101, -1, 2.5, True, "80"):
            receipt["usage"]["cached_input_tokens"] = invalid
            with self.subTest(cached=invalid), self.assertRaises(ValueError):
                usage._tokens(receipt, RATES)
        for invalid in ({}, [1, 2, 3], dict(RATES, output=-1), dict(RATES, input=float("inf")),
                        dict(RATES, input=float("nan")), dict(RATES, cached_input=True)):
            with self.subTest(rates=invalid), self.assertRaises(ValueError):
                usage.validate_rates(invalid)
