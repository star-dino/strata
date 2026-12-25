"""真实命名空间和离线 CLI 替身，验证主控与独立工单的边界。"""
import argparse
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from strata import codex, controller, dispatch, isolation, jobs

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
            schema = [] if role == "author" else ["--output-schema", "/opt/report.json"]
            self.assertEqual(flags, [*isolation.CODEX, "-m", "example", "-c",
                                     'model_reasoning_effort="high"', *schema, "-"])

    def test_controller_import_without_image_packages(self):
        subprocess.run([sys.executable, "-S", "-c", "from strata import controller"],
                       cwd=isolation.REPO / "src", check=True)

    def test_missing_blender_only_optional_for_controller(self):
        for role in ("author", "engineering"):
            with self.assertRaisesRegex(ValueError, "Blender"):
                isolation.command(Path("/"), role, None, ["true"], login=False)

    def test_generic_controller_has_no_render_mounts(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            work = base / "work"
            work.mkdir()
            (base / "session").mkdir(mode=0o700)
            with patch.object(isolation, "lock_path", side_effect=AssertionError("不应创建 GPU 锁")), \
                    patch.object(isolation, "image_packages", side_effect=AssertionError("不应加载图像依赖")):
                observed = isolation.probe(work, "controller", None, login=False)["observed"]
                self.assertTrue(codex.observed_version(observed))
                cmd = isolation.command(work, "controller", None, ["bash", "-ec", """
                    test -z "${BLENDER_BIN:-}"
                    test ! -e /opt/strata-blender
                    test ! -e /opt/packages
                    test ! -e /tmp/base_gpu.lock
                    test ! -e /dev/dxg
                    test -z "${PYTHONPATH:-}"
                    touch note
                """], login=False)
                subprocess.run(cmd, cwd="/", check=True, timeout=45, capture_output=True)
            self.assertTrue((work / "note").is_file())

    def test_private_resume_and_evidence(self):
        for render in (False, True):
            with self.subTest(render=render):
                self._private_resume_and_evidence(render)

    def _private_resume_and_evidence(self, render):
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
if [[ RENDER == yes ]]; then
    test -x "$BLENDER_BIN"
    test -d /opt/packages
    test -f /tmp/base_gpu.lock
else
    test -z "${BLENDER_BIN:-}"
    test ! -e /opt/packages
    test ! -e /tmp/base_gpu.lock
fi
cat >/dev/null
mkdir -p /root/.codex/sessions /root/.codex/skills
echo '{"type":"session_meta","payload":{"id":"THREAD"}}' >> /root/.codex/sessions/rollout-test-THREAD.jsonl
echo '{"type":"thread.started","thread_id":"THREAD"}'
echo '{"type":"turn.started"}'
echo '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}'
echo '{"type":"turn.completed","usage":{"input_tokens":1}}'
""".replace("THREAD", THREAD).replace("RENDER", "yes" if render else "no"))
            binary.chmod(0o700)
            (base / "auth.json").write_text("{}")
            (base / "AGENTS.md").write_text("host")
            (base / "task").write_text("Compare two approaches.")
            blender = base / "blender-bin/blender"
            blender.parent.mkdir()
            blender.touch(mode=0o700)
            parser = argparse.ArgumentParser()
            controller.configure(parser)
            opts = ["--blender", str(blender)] if render else []
            args = parser.parse_args([str(work), "--task", str(base / "task"), "--model", "example", *opts])
            with patch.dict(os.environ, {"CODEX_HOME": temp}), patch.object(isolation, "runtime", return_value=cli):
                controller.run(args)
                with self.assertRaises(ValueError):
                    controller.run(args)
                args.resume_thread = THREAD[:-1] + "3"
                with self.assertRaisesRegex(ValueError, "指定线程"):
                    controller.run(args)
                args.resume_thread = THREAD
                controller.run(args)
                session, = (work / "session/sessions").glob("*.jsonl")
                content = session.read_bytes()
                session.write_bytes(content + b"{}\n")
                with self.assertRaisesRegex(ValueError, "摘要"):
                    controller.run(args)
                session.write_bytes(content)
                args.resume_thread = None
                args.resume = True
                self.assertEqual(controller.previous(work), (THREAD, 3))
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
