"""静帧约定与无图像依赖的能力目录之间的边界。"""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from strata import capabilities, catalog, still
from strata.files import manifest, save, sha


class StillBoundary(unittest.TestCase):
    def test_catalog_without_site_packages(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "source"
        source.mkdir()
        (source / "README.md").write_text("Check row counts.")
        # 先独立验证目录，再检查 CLI 的静帧命令注册不加载图片库。
        script = """
import argparse, sys
from strata import catalog
parser = argparse.ArgumentParser()
catalog.configure(parser.add_subparsers(dest="action", required=True))
catalog.run(parser.parse_args())
assert "strata.still" not in sys.modules and "strata.isolation" not in sys.modules
from strata import still
assert "prepare" in still.COMMANDS and "strata.casefiles" not in sys.modules
"""
        cmd = [sys.executable, "-S", "-c", script]
        package = root / "packages/count"
        digest = subprocess.check_output([*cmd, "pack", source, package, "--name", "count",
                                          "--kind", "guide", "--purpose", "核对行数", "--file", "README.md",
                                          "--bind", "tables/input.csv", "b" * 64], text=True).strip()
        row, = json.loads(subprocess.check_output([*cmd, "list", package.parent]))
        self.assertEqual(row["sha256"], digest)
        self.assertEqual(row["bind"], {"tables/input.csv": "b" * 64})
        self.assertNotIn("selected", row)
        self.assertFalse(catalog.mismatches(catalog.inspect(package), row["bind"]))

    def test_still_list_and_selection_agree_on_bindable_inputs(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run = root / "run"
        source = run / "input"
        source.mkdir(parents=True)
        (source / "TOOLS.md").write_text("Frozen tool list")
        inputs = manifest(source)
        save(run / "case.json", {"inputs": inputs, "templates": {}, "runtime": {}})
        (run / "case.sha256").write_text(sha(run / "case.json"))
        package_source = root / "guide"
        package_source.mkdir()
        (package_source / "README.md").write_text("Example")
        folder = root / "packages/example"
        catalog.pack(package_source, folder, "example", "guide", "示例", ["README.md"], list(inputs.items()))
        record = catalog.inspect(folder)
        self.assertFalse(catalog.mismatches(record, inputs))
        with self.assertRaisesRegex(ValueError, "静帧"):
            capabilities.selected([record], inputs)
        args = argparse.Namespace(action="list", catalog=folder.parent, for_run=run)
        with redirect_stdout(io.StringIO()) as out:
            capabilities.run(args)
        row, = json.loads(out.getvalue())
        self.assertEqual(row["mismatches"], ["TOOLS.md"])
        self.assertFalse(row["selected"])

    def test_review_contract_for_legacy_and_current_cases(self):
        self.assertEqual(still.roles(Path("v0")), ("visual", "engineering"))
        for version in ("v1", "v2"):
            self.assertEqual(still.roles(Path(version)), ("visual", "engineering", "compare"))
        metrics = {"proof.png": {"max_channel_delta": 1}, "rebuilt.png": {"max_channel_delta": 2}}
        old = still.assess({}, {}, "v0", reproduction=metrics)
        self.assertEqual(old["state"], "accepted")
        current = still.assess({}, {}, "v0", reproduction=metrics, limit=still.DEFAULT_CHANNEL_DELTA)
        self.assertEqual(current["state"], "revise")
        self.assertEqual([issue["file"] for issue in current["issues"]], ["rebuilt.png"])
