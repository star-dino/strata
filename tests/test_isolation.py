"""真实私有挂载测试，不登录、不调用模型。"""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from strata import isolation


class Namespaces(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="隔离 试验 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(isolation, "LOCK", self.root / "test.lock"))
        self.work = self.root / "项目 α"
        self.work.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "blender").touch(mode=0o755)
        (self.root / "AGENTS.md").write_text("parent")
        (self.root / "旧稿.events.jsonl").touch()
        (self.work / "A.png").write_bytes(b"sample")
        (self.work / "ref").mkdir()
        (self.work / "ref/001.png").write_bytes(b"ref")

    def inside(self, role, script):
        cmd = isolation.command(self.work, role, self.bin, ["bash", "-ec", script], login=False)
        return subprocess.run(cmd, cwd="/", capture_output=True, text=True, timeout=20, check=True)

    def test_tool_mount_cannot_include_work_or_login(self):
        for tool in (self.root, self.work, self.work / "bin"):
            with self.assertRaisesRegex(ValueError, "工具挂载目录"):
                isolation.command(self.work, "engineering", tool, ["true"], login=False)
        alias = self.root / "tool-alias"
        alias.symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "工具挂载目录"):
            isolation.command(self.work, "author", alias, ["true"], login=False)
        with patch.object(isolation, "runtime", return_value=self.root):
            with self.assertRaisesRegex(ValueError, "工具挂载目录"):
                isolation.command(self.work, "visual", self.bin, ["true"], login=False)
        with patch.dict(os.environ, {"CODEX_HOME": str(self.bin / "profile")}):
            with self.assertRaisesRegex(ValueError, "工具挂载目录"):
                isolation.command(self.work, "engineering", self.bin, ["true"], login=False)
        # 视觉包不挂载 Blender。
        isolation.command(self.work, "visual", self.root, ["true"], login=False)

    def test_blind(self):
        for role in ("visual", "compare"):
            info = isolation.probe(self.work, role, self.bin, login=False)
            self.assertEqual(info["observed"][-2:], ["./A.png", "./ref/001.png"])
        res = self.inside("visual", """
            test ! -e /root/.codex/auth.json
            test ! -e /home
            test ! -e ../AGENTS.md
            test ! -e ../旧稿.events.jsonl
            test ! -w A.png
            test ! -e /mnt
            test ! -e /opt/strata-blender
            test ! -e /tmp/base_gpu.lock
            test "$(cat A.png)" = sample
            cat /proc/self/mountinfo
            env
        """)
        self.assertNotIn(str(self.root), res.stdout)
        self.assertNotIn("CODEX_THREAD_ID", res.stdout)

    def test_configured_host_lock(self):
        lock = self.root / "shared lock"
        config = {"gpu_lock": str(lock), "codex": str(isolation.binary("codex"))}
        isolation.probe(self.work, "author", self.bin, config, login=False)
        self.assertEqual(lock.read_bytes(), b"")
        lock.write_text("occupied")
        with self.assertRaisesRegex(ValueError, "GPU"):
            isolation.probe(self.work, "author", self.bin, config, login=False)
        self.assertEqual(lock.read_text(), "occupied")

    def test_private_sessions_survive_sandbox_exit(self):
        thread = "00000000-0000-0000-0000-000000000042"
        for role in ("visual", "compare", "author", "engineering"):
            home = self.root / role
            with isolation.session_directory(home, role) as session:
                script = """
                    test -z "$(ls -A /root/.codex/sessions)"
                    test -z "${STRATA_SESSION:-}"
                    test ! -e /root/.codex/auth.json
                    echo '{"type":"session_meta","payload":{"id":"THREAD"}}' > /root/.codex/sessions/rollout-test-THREAD.jsonl
                    cat /proc/self/mountinfo
                """.replace("THREAD", thread)
                cmd = isolation.command(self.work, role, self.bin, ["bash", "-ec", script],
                                        login=False, session=session)
                result = subprocess.run(cmd, cwd="/", capture_output=True, text=True, timeout=20, check=True)
                if role in ("visual", "compare"):
                    self.assertNotIn(str(self.root), result.stdout)
                self.assertEqual(subprocess.run(cmd, cwd="/", capture_output=True, timeout=20).returncode, 125)
                isolation.command(self.work, role, self.bin, [*isolation.CODEX, "resume", thread, "-"],
                                  login=False, session=session)
                with self.assertRaises(ValueError):
                    isolation.command(self.work, role, self.bin, [*isolation.CODEX, "resume", thread[:-1]+"3", "-"],
                                      login=False, session=session)
            path = isolation.session_file(home / "sessions", thread)
            isolation.check_rollout(path, thread)
            path.write_bytes(path.read_bytes().rstrip())
            with self.assertRaisesRegex(ValueError, "末行"):
                isolation.check_rollout(path, thread)
            self.assertFalse((home / "auth.json").exists())
        with self.assertRaisesRegex(ValueError, "留存"):
            isolation.command(self.work, "author", self.bin, isolation.CODEX, login=False)

    def test_anonymous_session_survives_exception(self):
        home = self.root / "session"
        with self.assertRaises(InterruptedError):
            with isolation.session_directory(home, "visual") as session:
                (session / "partial").write_text("partial")
                raise InterruptedError()
        self.assertEqual((home / "sessions/partial").read_text(), "partial")
        self.assertFalse(session.exists())

    def test_launch_rechecks_in_sandbox_before_command(self):
        marker = isolation.probe(self.work, "visual", self.bin, login=False)["marker"]
        cmd = isolation.command(self.work, "visual", self.bin, ["echo", "STARTED"],
                                login=False, expected_marker=marker)
        self.assertEqual(subprocess.check_output(cmd, cwd="/", stderr=subprocess.PIPE), b"STARTED\n")
        (self.work / "extra.md").touch()
        result = subprocess.run(cmd, cwd="/", capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 125)
        self.assertNotIn(b"STARTED", result.stdout)

    def test_readonly_author_resources(self):
        for key in ("tools/capabilities/one/README.md", ".agents/skills/two/SKILL.md"):
            path = self.work / key
            path.parent.mkdir(parents=True)
            path.write_text("visible")
        self.inside("author", """
            for path in tools/capabilities/one/README.md .agents/skills/two/SKILL.md; do
                test "$(cat "$path")" = visible
                test ! -w "$path"
            done
            touch writable
        """)

    def test_changed_mount_stops_before_command(self):
        note = self.work / "HANDOFF.md"
        note.write_text("prior")
        command = isolation.command(self.work, "author", self.bin, ["touch", "launched"],
                                    login=False, expected_marker="STRATA_ISOLATED " + isolation.fingerprint(self.work))
        note.unlink()
        result = subprocess.run(command, cwd="/", capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 125)
        self.assertIn("Workspace changed", result.stderr)
        self.assertFalse((self.work / "launched").exists())

    def test_author_lock(self):
        (self.work / "AGENTS.md").write_text("local")
        isolation.probe(self.work, "author", self.bin, login=False)
        with isolation.LOCK.open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.inside("engineering", """
                test "$(cat AGENTS.md)" = local
                test ! -w ref/001.png
                test ! -e /root/.codex/AGENTS.md
                test ! -e /root/.codex/sessions
                if flock -n /tmp/base_gpu.lock true; then exit 2; fi
                echo ok > proof
            """)
        self.assertEqual((self.work / "proof").read_text(), "ok\n")

    def test_readonly_engineering(self):
        home = self.root / "mock"
        home.mkdir()
        (home / "auth.json").write_text("{}")
        (home / "AGENTS.md").write_text("hidden")
        with patch.dict(os.environ, {"CODEX_HOME": str(home)}):
            command = isolation.command(self.work, "engineering", self.bin, ["bash", "-ec", """
                test ! -w A.png
                test ! -w /work
                test ! -e /root/.codex/AGENTS.md
                test ! -w /root/.codex/auth.json
                touch /tmp/proof
            """])
            subprocess.run(command, cwd="/", timeout=15, check=True, capture_output=True)

    def test_parent_kill_releases_descendant_lock(self):
        # 只终止本用例的临时父进程。内部会话脱离进程组，仍在同一 PID 空间。
        cmd = isolation.command(self.work, "author", self.bin, ["bash", "-ec", """
            setsid flock trial.lock bash -c 'touch ready; sleep 12' &
            wait
        """], login=False)
        parent = [sys.executable, "-c",
                  "import subprocess,sys; subprocess.run(sys.argv[1:], check=True)", *cmd]
        with subprocess.Popen(parent, cwd="/", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as p:
            try:
                deadline = time.monotonic() + 6
                while not (self.work / "ready").exists():
                    self.assertLess(time.monotonic(), deadline)
                    self.assertIsNone(p.poll())
                    time.sleep(0.02)
            finally:
                p.kill()
                p.wait(timeout=2)
        with (self.work / "trial.lock").open() as f:
            deadline = time.monotonic() + 3
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)

    def test_link_and_instructions(self):
        (self.work / "A.png").unlink()
        (self.work / "A.png").symlink_to(self.root / "AGENTS.md")
        with self.assertRaises(ValueError):
            isolation.fingerprint(self.work)
        (self.work / "A.png").unlink()
        (self.work / "AGENTS.md").touch()
        with self.assertRaises(ValueError):
            isolation.probe(self.work, "visual", self.bin, login=False)
