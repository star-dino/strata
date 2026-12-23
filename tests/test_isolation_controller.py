"""真实命名空间和离线 CLI 替身，验证主控与独立工单的边界。"""
import argparse
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from strata import controller, dispatch, isolation, jobs

THREAD = "00000000-0000-0000-0000-000000000024"


class ControllerTests(unittest.TestCase):
    def test_role_defaults(self):
        flags = controller.options("example", "high")
        self.assertIn("--subagents", flags)
        self.assertNotIn("--ephemeral", flags)
        self.assertNotIn("--no-subagents", flags)
        self.assertNotIn("multi_agent", flags)
        self.assertIn("Use subagents", controller.INSTRUCTIONS)
        for role in jobs.ROLES:
            flags = jobs.options(role, {"runtime": {"model": "example", "effort": "high"}})
            self.assertIn("--no-subagents", flags)
            self.assertNotIn("--subagents", flags)
            self.assertNotIn("--ephemeral", flags)

    def test_private_resume_and_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            work = base / "research"
            cli = base / "mock"
            (cli / "bin").mkdir(parents=True)
            binary = cli / "bin/codex"
            binary.write_text("""#!/bin/bash
set -eu
if [[ $1 == --version ]]; then echo offline; exit 0; fi
test -r /root/.codex/auth.json
test ! -w /root/.codex/auth.json
test ! -e /root/.codex/AGENTS.md
test ! -e /opt/report.json
cat >/dev/null
mkdir -p /root/.codex/sessions /root/.codex/skills
touch /root/.codex/sessions/rollout-THREAD.jsonl
echo '{"type":"thread.started","thread_id":"THREAD"}'
echo '{"type":"turn.started"}'
echo '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}'
echo '{"type":"turn.completed","usage":{"input_tokens":1}}'
""".replace("THREAD", THREAD))
            binary.chmod(0o700)
            (base / "auth.json").write_text("{}")
            (base / "AGENTS.md").write_text("host")
            (base / "task").write_text("Compare two approaches.")
            blender = base / "blender-bin/blender"
            blender.parent.mkdir()
            blender.touch(mode=0o700)
            parser = argparse.ArgumentParser()
            controller.configure(parser)
            args = parser.parse_args([str(work), "--task", str(base / "task"), "--model", "example",
                                      "--blender", str(blender)])
            with patch.dict(os.environ, {"CODEX_HOME": temp}), patch.object(isolation, "runtime", return_value=cli):
                controller.run(args)
                with self.assertRaises(ValueError):
                    controller.run(args)
                args.resume = True
                controller.run(args)
                for i in ("000001", "000002"):
                    turn = work / "turns" / i
                    self.assertTrue(dispatch.verify(turn)["ok"])
                    self.assertGreater((turn / "run.events.jsonl").stat().st_size, 0)
                    flags = json.loads((turn / "request.json").read_text())["argv"]
                    self.assertNotIn("--ephemeral", flags)
                    self.assertNotIn("--no-subagents", flags)
                    if i == "000001":
                        self.assertIn("--subagents", flags)
                    else:
                        self.assertNotIn("--subagents", flags)
                        self.assertEqual(flags[-3:], ["resume", THREAD, "-"])
                self.assertEqual((work / "session/auth.json").stat().st_size, 0)
                self.assertFalse((base / "sessions").exists())
                (work / "turns/000002/prompt.txt").write_text("changed")
                with self.assertRaises(ValueError):
                    controller.run(args)
