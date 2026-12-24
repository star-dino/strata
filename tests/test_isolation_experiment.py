"""真实隔离和 LayerFS，离线 CLI 替身，无网络、凭据或模型调用。"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image

from strata import casefiles as cf, isolation


STUB = r"""#!/bin/bash
set -eu
if [[ $1 == --version ]]; then echo offline; exit 0; fi
prompt=$(cat)
thread=$(cat /proc/sys/kernel/random/uuid)
echo '{"type":"session_meta","payload":{"id":"'"$thread"'"}}' >"/root/.codex/sessions/rollout-offline-$thread.jsonl"
echo '{"type":"thread.started","thread_id":"'"$thread"'"}'
echo '{"type":"turn.started"}'
if [[ -d /run/strata-gate ]]; then
    test ! -e requirements
    test ! -e experiment.json
    echo '{"tool_name":"Bash","tool_use_id":"a"}' | /opt/python/bin/python3 /opt/layerfs_gate.py
    echo '{"type":"item.started","item":{"id":"a","type":"command_execution"}}'
    mkdir src
    echo '# offline' >src/build.py
    echo 'fixture' >scene.blend
    uv run python - <<'PYCODE'
from PIL import Image
from pathlib import Path
color = "red" if Path("tools/capabilities").exists() else "green"
im = Image.new("RGB", (30, 20), color)
im.putpixel((0,0), (8,9,10))
im.save("render.png")
PYCODE
    echo '{"type":"item.completed","item":{"id":"a","type":"command_execution","exit_code":0}}'
    echo '{"type":"item.completed","item":{"type":"agent_message","text":"offline"}}'
else
    [[ "$prompt" != *gufeng* && "$prompt" != *candidate* && "$prompt" != *baseline* ]]
    [[ "$(find . -type f | sort)" == $'./A.png\n./B.png\n./ref/001.png' ]]
    for file in A.png B.png ref/001.png; do
        test -r "$file" && test ! -w "$file"
        echo '{"type":"item.completed","item":{"type":"tool_call","tool":"view_image"}}'
    done
    echo '{"type":"item.completed","item":{"type":"agent_message","text":"{\"summary\":\"offline\",\"inspected\":[\"A.png\",\"B.png\",\"ref/001.png\"],\"evidence\":\"sufficient\",\"keep\":[],\"gaps\":[],\"findings\":[]}"}}'
fi
echo '{"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":70,"output_tokens":10}}'
"""


@unittest.skipUnless(os.getenv("STRATA_TEST_LAYERFS"), "设置 STRATA_TEST_LAYERFS 可运行真实挂载测试")
class Experiment(unittest.TestCase):
    def test_two_authors_one_comparison(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = root / "project"
        cli = root / "mock/bin/codex"
        blender = root / "tools/blender"
        for path in (cli, blender, root / "mock/codex-path/rg"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(mode=0o700)
        cli.write_text(STUB)
        home = root / "empty"
        home.mkdir()
        (home / "auth.json").write_text("{}")
        env = dict(os.environ, CODEX_HOME=str(home), XDG_CONFIG_HOME=str(home))
        def command(*args):
            result = subprocess.run([isolation.REPO / "strata", *args], env=env, cwd=root,
                                    text=True, capture_output=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            return result.stdout
        command("init", project)
        (project / "refs").mkdir()
        Image.new("RGB", (30, 20), (111, 87, 55)).save(project / "refs/01.png")
        (project / "brief").write_text("Warm colors.")
        left, right, plan = root / "left", root / "right", root / "trial"
        for run in (left, right):
            extra = ["--style", "gufeng-paper"] if run == right else []
            command("prepare", project, run, "--codex", cli, "--blender", blender, "--model", "offline",
                    "--brief", project / "brief", "--ref", project / "refs", "--size", "30x20", "--from-scratch",
                    "--layerfs", os.environ["STRATA_TEST_LAYERFS"], *extra)
        command("experiment", "plan", plan, left, right, "--variable", "pack:gufeng-paper")
        for run in (left, right):
            command("draft", run)
            history = cf.read(run / "v0/author/history-1/index.json")
            self.assertEqual(len(history["steps"]), 2)
        a = json.loads(command("experiment", "compare", plan))
        self.assertEqual(a, json.loads(command("experiment", "compare", plan)))
        data = json.loads(command("experiment", "report", plan, "--json", "--rates", "2", "1", "4"))
        self.assertEqual(data["comparison"]["checks"]["view_image"], 3)
        self.assertEqual(data["comparison_usage"]["totals"]["estimated_cost"], .00017)
        self.assertNotEqual(data["candidate"]["render"], data["baseline"]["render"])
