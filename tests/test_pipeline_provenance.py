"""环境、模型与 Harness 标记采集、脱敏复现声明导出与过期核验测试。"""
from contextlib import redirect_stdout
from io import StringIO
import json
import sys
import unittest
from unittest.mock import patch

import test_pipeline
from strata import base, capabilities, casefiles as cf, isolation, pipeline, provenance, reviews, trials


def _script(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/usr/bin/env bash\necho {text!r}\n")
    path.chmod(0o755)
    return path


class ProbeTests(unittest.TestCase):
    def test_binary_output_from_optional_probes_is_unknown(self):
        self.assertIsNone(provenance._run_line([sys.executable, "-c",
            "import sys; print('Blender 4.3.2'); sys.stderr.buffer.write(bytes([255]))"]))
        error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")
        with patch.object(provenance.shutil, "which", return_value="tool"), \
                patch.object(provenance.subprocess, "run", side_effect=error):
            self.assertIsNone(provenance.host_gpu.__wrapped__())
            with patch.object(isolation, "REPO"), patch.object(provenance, "_run_line", return_value="a" * 40):
                self.assertEqual(provenance.strata_repo.__wrapped__("digest"), {"commit": "a" * 40, "dirty": None})


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        t = self.t = test_pipeline.Trial()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.blender = _script(t.root / "real-blender/blender", "Blender 4.3.2")
        self.cli = t.root / "real-cli"
        self.codex = _script(self.cli / "bin/codex", "codex-cli 0.180.0")
        self.enterContext(patch.object(isolation, "runtime", return_value=self.cli))
        self.enterContext(patch.object(provenance, "host_gpu", return_value="Mock GPU (driver 560.00)"))
        self.left = t.root / "baseline"
        self.right = t.root / "candidate"
        self.root = t.root / "exp"

    def prepare(self, run, *, blender=None, runtime_extra=None, **options):
        runtime = dict(self.t.opts[-1], **(runtime_extra or {}))
        cf.prepare(self.t.opts[0], run, self.t.opts[2], self.t.opts[3], self.t.opts[4],
                   self.t.opts[5], blender or self.blender, runtime, **options)

    def pack(self, label, script, doc="Read guide.", name="ink"):
        src = self.t.root / f"{label}-src"
        dst = self.t.root / label
        src.mkdir()
        (src / "README.md").write_text(doc)
        (src / "measure.py").write_text(script)
        digest = capabilities.pack(src, dst, name, "tool", "测量工具", ["README.md", "measure.py"], [])
        return (dst, digest)

    def call(self, *args):
        with patch.object(sys, "argv", ["strata", "experiment", *map(str, args)]), \
                redirect_stdout(StringIO()) as text:
            pipeline.main()
        return text.getvalue()

    def author_with_probe(self, run, version):
        pipeline.author(run, cf.load_case(run), "v0")
        path = run / "v0/author/probe-1.json"
        probe = cf.read(path)
        probe["observed"] = ["/work", version, "11.0 2.0"]
        path.write_text(json.dumps(probe))

    def test_no_private_tool_names_or_version_paths(self):
        _script(self.codex, "codex-cli 0.180.0 /private/build")
        _script(self.blender, "Blender 4.3.2 (built in /private/build)")
        self.prepare(self.left)
        self.prepare(self.right)
        self.call("plan", self.root, self.left, self.right, "--variable", "repeat")
        for run in (self.left, self.right):
            pipeline.author(run, cf.load_case(run), "v0")
        raw = self.call("provenance", self.root, "--json")
        self.assertNotIn("/private/", raw + self.call("provenance", self.root))
        card = json.loads(raw)
        self.assertIsNone(card["harness"]["codex"]["version"])
        self.assertIsNone(card["environment"]["blender_version"])
        totals = {"tools": {"private_tool": 1, "other": 3, "view_image": 2}}
        item = {"usage": {"attempts": [], "totals": totals}}
        self.assertEqual(provenance._side_outcome(item)["totals"]["tools"], {"view_image": 2, "other": 4})
        self.assertEqual(totals["tools"]["private_tool"], 1)

    def test_environment_and_sanitized_provenance_export(self):
        pack_dir, digest = self.pack("ink-v1", "print('v1')")
        self.prepare(self.left)
        self.prepare(self.right, packs=[(pack_dir, digest)])
        case = cf.load_case(self.right)
        self.assertEqual(case["environment"]["blender_version"], "Blender 4.3.2")
        self.assertEqual(case["environment"]["gpu"], "Mock GPU (driver 560.00)")
        self.assertIsNotNone(case["environment"]["python"])

        plan = json.loads(self.call("plan", self.root, self.left, self.right, "--variable", "pack:ink"))
        self.assertEqual(plan["codex_version"], "codex-cli 0.180.0")
        self.assertEqual(plan["codex_flags"], list(isolation.CODEX[1:]))

        for run in (self.left, self.right):
            pipeline.author(run, cf.load_case(run), "v0")
        reviews.review(self.right / "v0", cf.load_case(self.right))
        self.call("compare", self.root)
        self.call("record", self.root, "--decision", "keep", "--preference", "candidate",
                  "--scope", str(self.left), "--reason", str(self.cli), "--limitations", str(self.root))

        raw_json = self.call("provenance", self.root, "--json")
        raw_md = self.call("provenance", self.root)
        card = json.loads(raw_json)
        self.assertEqual(card["kind"], provenance.KIND)
        self.assertEqual(card["environment"]["blender_version"], "Blender 4.3.2")
        self.assertEqual(card["model"]["configured"], {"model": "test-model", "effort": "medium"})
        self.assertEqual(card["harness"]["codex"]["version"], "codex-cli 0.180.0")
        self.assertEqual(card["capabilities"]["subject"]["name"], "ink")
        self.assertEqual(card["capabilities"]["subject"]["candidate_digest"], digest)
        self.assertEqual(card["outcome"]["latest_record"]["decision"], "keep")
        self.assertEqual(card["outcome"]["identical_view_count"], 1)
        self.assertTrue(card["harness"]["retain_session"])
        self.assertNotIn("purpose", card["capabilities"]["candidate"][0])
        self.assertNotIn("scope", card["outcome"]["latest_record"])
        self.assertIn("Blender 4.3.2", raw_md)
        self.assertIn("codex-cli 0.180.0", raw_md)
        self.assertIn("Mock GPU (driver 560.00)", raw_md)

        # 脱敏检查：不含任何本地路径、需求原文或线程 ID。
        for secret in (str(self.t.root), str(self.left), str(self.right), str(self.root),
                       str(self.blender), str(self.cli), "画面目标"):
            self.assertNotIn(secret, raw_json)
            self.assertNotIn(secret, raw_md)

        out = self.t.root / "exported/provenance.json"
        self.call("provenance", self.root, "--json", "--out", out)
        self.assertEqual(json.loads(out.read_text()), card)
        with self.assertRaisesRegex(ValueError, "已存在"):
            self.call("provenance", self.root, "--json", "--out", out)

    def test_verify_provenance_detects_pack_model_harness_and_env_drift(self):
        pack_v1, digest_v1 = self.pack("ink-v1", "print('v1')")
        pack_v2, _ = self.pack("ink-v2", "print('v2')")
        self.prepare(self.left)
        self.prepare(self.right, packs=[(pack_v1, digest_v1)])
        self.call("plan", self.root, self.left, self.right, "--variable", "pack:ink")
        for run in (self.left, self.right):
            pipeline.author(run, cf.load_case(run), "v0")
        out = self.t.root / "provenance.json"
        self.call("provenance", self.root, "--json", "--out", out)

        # 全部匹配 -> verified
        full = ("verify-provenance", out, "--pack", pack_v1, "--model", "test-model",
                "--effort", "medium", "--blender", self.blender, "--codex", "codex", "--no-layerfs")
        ok = json.loads(self.call(*full, "--json", "--strict"))
        self.assertEqual(ok["status"], "verified")
        self.assertEqual(ok["mismatches"], [])

        # 工具脚本更新 -> stale，且 --strict 报错
        stale_pack = json.loads(self.call("verify-provenance", out, "--pack", pack_v2, "--json"))
        self.assertEqual(stale_pack["status"], "stale")
        fields = {m["field"] for m in stale_pack["mismatches"]}
        self.assertIn("pack:ink.digest", fields)
        self.assertIn("pack:ink.files", fields)
        with self.assertRaisesRegex(ValueError, "已过期"):
            self.call("verify-provenance", out, "--pack", pack_v2, "--strict")

        # 模型/推理强度/Blender/Codex/Strata 变化均标为 stale
        stale_model = json.loads(self.call("verify-provenance", out, "--model", "new-model", "--effort", "high", "--json"))
        self.assertEqual(stale_model["status"], "stale")
        self.assertEqual({m["field"] for m in stale_model["mismatches"]}, {"model", "effort"})
        self.assertEqual(len(stale_model["mismatches"]), 2)
        self.assertTrue(all("side" not in m for m in stale_model["mismatches"]))

        other_blender = _script(self.t.root / "other-blender/blender", "Blender 4.4.0")
        stale_blender = json.loads(self.call("verify-provenance", out, "--blender", other_blender, "--json"))
        self.assertEqual(stale_blender["status"], "stale")
        self.assertTrue(any(m["field"] == "blender_version" for m in stale_blender["mismatches"]))

        with patch.object(base, "identity", return_value="0" * 64):
            stale_base = json.loads(self.call("verify-provenance", out, "--json"))
            self.assertEqual(stale_base["status"], "stale")
            self.assertTrue(any(m["field"] == "strata.base_sha256" for m in stale_base["mismatches"]))

        # 仅宿主 GPU 变化（跨机复现）-> env_changed，不触发 --strict 过期错误
        with patch.object(provenance, "host_gpu", return_value="Another GPU (driver 570.00)"):
            cross = json.loads(self.call(*full, "--json", "--strict"))
            self.assertEqual(cross["status"], "env_changed")
            self.assertEqual(cross["mismatches"][0]["severity"], "env_diff")
            ignored = json.loads(self.call(*full, "--no-host", "--json"))
            self.assertEqual(ignored["status"], "incomplete")
            self.assertEqual(ignored["mismatches"], [])

        # 篡改声明文件会被指纹拦截
        tampered = json.loads(out.read_text())
        tampered["model"]["configured"]["model"] = "forged"
        bad = self.t.root / "bad.json"
        bad.write_text(json.dumps(tampered))
        with self.assertRaisesRegex(ValueError, "指纹"):
            self.call("verify-provenance", bad)

    def test_omitted_tools_never_pass_strict_check(self):
        pack = self.pack("kit", "print(1)")
        self.prepare(self.left)
        self.prepare(self.right, packs=[pack])
        self.call("plan", self.root, self.left, self.right, "--variable", "pack:ink")
        out = self.t.root / "card.json"
        self.call("provenance", self.root, "--json", "--out", out)
        _script(self.blender, "Blender 4.4.0")
        args = ("verify-provenance", out, "--pack", pack[0], "--model", "test-model", "--effort", "medium")
        partial = json.loads(self.call(*args, "--json"))
        self.assertEqual(partial["status"], "incomplete")
        self.assertEqual(set(partial["unverified"]), {"blender_sha256", "codex.sha256", "layerfs.enabled"})
        with self.assertRaisesRegex(ValueError, "未核验"):
            self.call(*args, "--strict")
        self.assertEqual(json.loads(self.call(*args, "--blender", self.blender, "--json"))["status"], "stale")

    def test_all_packs_and_model_options_required_for_verified(self):
        first = self.pack("kit", "print(1)")
        other = self.pack("brush", "print(2)", name="brush")
        self.prepare(self.left, packs=[first])
        self.prepare(self.right, packs=[first, other])
        self.call("plan", self.root, self.left, self.right, "--variable", "pack:brush")
        out = self.t.root / "card.json"
        self.call("provenance", self.root, "--json", "--out", out)
        args = ("verify-provenance", out, "--blender", self.blender, "--codex", "codex", "--no-layerfs",
                "--pack", other[0], "--json")
        partial = json.loads(self.call(*args))
        self.assertEqual(set(partial["unverified"]), {"model", "effort", "pack:ink.digest"})
        full = (*args, "--pack", first[0], "--model", "test-model", "--effort", "medium", "--strict")
        self.assertEqual(json.loads(self.call(*full))["status"], "verified")
        with self.assertRaisesRegex(ValueError, "重复"):
            self.call(*full, "--pack", first[0])

    def test_observe_verifies_both_sides_against_one_live_environment(self):
        old = self.pack("ink-v1", "print('v1')")
        new = self.pack("ink-v2", "print('v2')")
        other = self.pack("brush", "print('brush')", name="brush")
        old_blender = _script(self.t.root / "other-blender/blender", "Blender 4.2.0")
        with patch.object(provenance, "host_gpu", return_value="Legacy GPU"):
            self.prepare(self.left, blender=old_blender, packs=[old, other],
                         runtime_extra={"model": "old-model", "effort": "high"})
        self.prepare(self.right, packs=[new])
        for run, version in ((self.left, "codex-cli 0.179.0"), (self.right, "codex-cli 0.180.0")):
            self.author_with_probe(run, version)
        self.call("observe", self.root, self.left, self.right)
        out = self.t.root / "provenance.json"
        self.call("provenance", self.root, "--json", "--out", out)
        raw_md = self.call("provenance", self.root)
        self.assertIn("| Codex CLI | codex-cli 0.179.0 | codex-cli 0.180.0 |", raw_md)
        self.assertNotIn("{'baseline':", raw_md)
        for text in ("Legacy GPU", "old-model", "test-model", "Blender 4.2.0", old[1][:12], new[1][:12]):
            self.assertIn(text, raw_md)

        args = ("verify-provenance", out, "--pack", new[0], "--model", "test-model",
                "--effort", "medium", "--codex", "codex", "--blender", self.blender)
        result = json.loads(self.call(*args, "--json"))
        left, right = result["sides"]["baseline"], result["sides"]["candidate"]
        self.assertEqual((result["status"], left["status"], right["status"]), ("stale", "stale", "incomplete"))
        self.assertEqual({m["side"] for m in result["mismatches"]}, {"baseline"})
        fields = {"model", "effort", "gpu", "codex.version", "blender_version", "blender_sha256",
                  "pack:ink.digest", "pack:ink.files"}
        self.assertEqual({m["field"] for m in result["mismatches"]}, fields)
        for field in fields:
            self.assertEqual(left["checks"][field], "drift")
            self.assertEqual(right["checks"][field], "match")
        self.assertIn("baseline harness.codex.version codex-cli 0.179.0 -> codex-cli 0.180.0", self.call(*args))
        with self.assertRaisesRegex(ValueError, "已过期"):
            self.call(*args, "--strict")

        host = json.loads(self.call("verify-provenance", out, "--json"))
        self.assertEqual(host["sides"]["baseline"]["checks"]["gpu"], "drift")
        self.assertEqual(host["sides"]["candidate"]["checks"]["gpu"], "match")
        brush = json.loads(self.call("verify-provenance", out, "--pack", other[0], "--no-host", "--json"))
        self.assertEqual(brush["status"], "incomplete")
        self.assertEqual(brush["sides"]["baseline"]["checks"]["pack:brush.digest"], "match")
        self.assertEqual(brush["sides"]["candidate"]["checks"]["pack:brush.digest"], "not_applicable")

    def test_observe_partial_probe_is_unknown_and_never_compared_as_dict(self):
        for run in (self.left, self.right):
            self.prepare(run)
            self.author_with_probe(run, "" if run == self.left else "codex-cli 0.180.0")
        self.call("observe", self.root, self.left, self.right)
        card = json.loads(self.call("provenance", self.root, "--json"))
        result = provenance.verify(card, codex="codex")
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(result["sides"]["baseline"]["checks"]["codex.version"], "unknown")
        self.assertEqual(result["sides"]["candidate"]["checks"]["codex.version"], "match")
        for report in result["sides"].values():
            self.assertEqual(report["checks"]["codex.sha256"], "unknown")
        self.assertIn("缺证", provenance.verify_summary(result))
        self.assertIn("| Codex CLI | 未知 | codex-cli 0.180.0 |", provenance.markdown(card))

    def test_controlled_replacement_checks_only_the_target_package(self):
        old = self.pack("ink-v1", "print('v1')")
        new = self.pack("ink-v2", "print('v2')")
        self.prepare(self.left, packs=[old])
        self.prepare(self.right, packs=[new])
        self.call("plan", self.root, self.left, self.right, "--variable", "file:ink/measure.py")
        card = json.loads(self.call("provenance", self.root, "--json"))
        result = provenance.verify(card, pack=new[0], model="test-model", effort="medium",
                                   blender=self.blender, codex="codex", no_layerfs=True)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["sides"]["baseline"]["checks"]["pack:ink.digest"], "not_applicable")
        stale = provenance.verify(card, pack=old[0])
        self.assertEqual(stale["status"], "stale")
        self.assertEqual({m["side"] for m in stale["mismatches"]}, {"candidate"})

    def test_observe_legacy_case_without_environment_and_probe_fallback(self):
        self.prepare(self.left)
        self.prepare(self.right)
        for run in (self.left, self.right):
            case = cf.read(run / "case.json")
            case.pop("environment", None)
            (run / "case.json").write_text(json.dumps(case))
            (run / "case.sha256").write_text(cf.sha(run / "case.json"))
            self.author_with_probe(run, "codex-cli 0.175.0")

        plan = json.loads(self.call("observe", self.root, self.left, self.right))
        self.assertIn("environment", plan["unverified"])
        card = json.loads(self.call("provenance", self.root, "--json"))
        self.assertEqual(card["harness"]["codex"]["version"], "codex-cli 0.175.0")
        self.assertIsNone(card["environment"]["blender_version"])
        _script(self.codex, "codex-cli 0.175.0")
        result = provenance.verify(card, model="test-model", effort="medium", blender=self.blender,
                                   codex="codex", no_layerfs=True)
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("environment", result["unverified"])
        self.assertIn("environment", provenance.verify_summary(result))
        self.assertNotIn("已验证匹配", provenance.verify_summary(result))


if __name__ == "__main__":
    unittest.main()
