"""环境、模型与 Harness 标记采集、脱敏复现声明与过期核验。"""
from functools import lru_cache
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess

from . import base, capabilities, isolation, layerfs
from .casefiles import read, require, sha

FORMAT = 1
KIND = "strata-experiment-provenance"
CODEX_LINE = re.compile(r"^codex(?:-cli)?\s+[0-9A-Za-z._+-]+$")


def _run_line(argv, *, cwd="/", timeout=5):
    try:
        proc = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        text = line.strip()
        if text:
            return text
    return None


@lru_cache(maxsize=32)
def _cached_version(path_text, digest):
    return _run_line([path_text, "--version"])


def binary_version(path):
    """安全采集可执行文件的 --version 首行，占位/不可执行文件返回 None。"""
    if not path:
        return None
    target = Path(path)
    try:
        resolved = target.resolve(strict=True)
        info = resolved.stat()
    except OSError:
        return None
    if not resolved.is_file() or info.st_size == 0 or not os.access(resolved, os.X_OK):
        return None
    return _cached_version(str(resolved), sha(resolved))


@lru_cache(maxsize=1)
def host_gpu():
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name,driver_version", "--format=csv,noheader"],
            cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    gpus = []
    for line in proc.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[0]:
            gpus.append(f"{parts[0]} (driver {parts[1]})")
        elif parts and parts[0]:
            gpus.append(parts[0])
    return "; ".join(gpus) if gpus else None


@lru_cache(maxsize=4)
def strata_repo(base_sha256):
    """记录当前 Strata 仓的 git commit 与脏状态（不暴露本地路径）。"""
    del base_sha256
    git = shutil.which("git")
    if not git or not (isolation.REPO / ".git").exists():
        return {"commit": None, "dirty": None}
    commit = _run_line([git, "-C", str(isolation.REPO), "rev-parse", "HEAD"], timeout=3)
    if not commit or not re.fullmatch("[0-9a-f]{40}", commit):
        return {"commit": None, "dirty": None}
    try:
        status = subprocess.run(
            [git, "-C", str(isolation.REPO), "status", "--porcelain", "--untracked-files=no"],
            cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=3,
        )
        dirty = bool(status.stdout.strip()) if status.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        dirty = None
    return {"commit": commit, "dirty": dirty}


def case_environment(blender, runtime, base_sha256):
    """建单时采集的无路径、可复核环境标记。"""
    history = runtime.get("layerfs")
    layerfs_version = (binary_version(Path(history["binary"]))
                       if isinstance(history, dict) and history.get("binary") else None)
    return {
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "python": platform.python_version(),
        "gpu": host_gpu(),
        "blender_version": binary_version(blender),
        "layerfs_version": layerfs_version,
        "strata": strata_repo(base_sha256),
    }


def _pair_value(left, right):
    return left if left == right else {"baseline": left, "candidate": right}


def _probe_codex_version(run):
    if not run:
        return None
    probe = Path(run) / "v0/author/probe-1.json"
    if not probe.is_file() or probe.is_symlink():
        return None
    try:
        observed = read(probe).get("observed", [])
    except Exception:
        return None
    for line in observed:
        if isinstance(line, str) and CODEX_LINE.fullmatch(line.strip()):
            return line.strip()
    return None


def _pack_rows(case):
    rows = []
    for record in case.get("capabilities", []):
        rows.append({
            "name": record["name"],
            "kind": record["kind"],
            "purpose": record["purpose"],
            "digest": capabilities._digest(record),
            "files": dict(record["files"]),
            "bind": dict(record["bind"]),
        })
    return rows


def _subject(plan, left_packs, right_packs):
    variable = plan.get("variable")
    if not variable or variable == "repeat":
        return None
    kind, _, target = variable.partition(":")
    name, _, filename = target.partition("/")
    left = next((p for p in left_packs if p["name"] == name), None)
    right = next((p for p in right_packs if p["name"] == name), None)
    changed = {}
    if left or right:
        prefix = capabilities.KINDS[(right or left)["kind"]][0] + "/" + name + "/"
        lfiles = {prefix + k: v for k, v in (left["files"] if left else {}).items()}
        rfiles = {prefix + k: v for k, v in (right["files"] if right else {}).items()}
        for key in sorted(lfiles.keys() | rfiles.keys()):
            if lfiles.get(key) != rfiles.get(key):
                changed[key] = {"baseline": lfiles.get(key), "candidate": rfiles.get(key)}
    return {
        "variable_kind": kind,
        "name": name,
        "file": filename or None,
        "kind": (right or left)["kind"] if (right or left) else None,
        "baseline_digest": left["digest"] if left else None,
        "candidate_digest": right["digest"] if right else None,
        "changed_files": changed,
    }


def _layerfs_info(case):
    env = case.get("environment") or {}
    history = case["runtime"].get("layerfs")
    if not isinstance(history, dict):
        return {"enabled": False, "version": None, "cli_sha256": None, "daemon_sha256": None}
    return {
        "enabled": True,
        "version": env.get("layerfs_version"),
        "cli_sha256": history.get("cli_sha256"),
        "daemon_sha256": history.get("daemon_sha256"),
    }


def _strata_info(case):
    env = case.get("environment") or {}
    repo = env.get("strata") or {}
    return {
        "base_sha256": case.get("base_sha256"),
        "commit": repo.get("commit"),
        "dirty": repo.get("dirty"),
    }


def _side_env(case):
    env = case.get("environment") or {}
    return {
        "os": env.get("os"),
        "arch": env.get("arch"),
        "python": env.get("python"),
        "gpu": env.get("gpu"),
        "blender_version": env.get("blender_version"),
        "blender_sha256": case.get("blender_sha256"),
        "size": list(case["size"]),
        "max_channel_delta": case["runtime"].get("max_channel_delta"),
    }


def _side_outcome(item):
    usage = item.get("usage")
    review = item.get("review")
    reproduction = None
    if review and review.get("reproduction"):
        reproduction = {
            name: {
                "changed_pixels": stats["changed_pixels"],
                "max_channel_delta": stats["max_channel_delta"],
            }
            for name, stats in review["reproduction"].items()
        }
    cap_usage = []
    if usage:
        for attempt in usage.get("attempts", []):
            for pack in attempt.get("capabilities", []):
                cap_usage.append({
                    "attempt": attempt["attempt"],
                    "name": pack["name"],
                    "command_mentions": len(pack["command_mentions"]),
                    "direct_calls": len(pack["direct_calls"]),
                    "direct_call_exit_codes": [c["exit_code"] for c in pack["direct_calls"]],
                })
    return {
        "has_snapshot": bool(item.get("snapshot")),
        "snapshot_sha256": item.get("snapshot"),
        "render_sha256": item.get("render"),
        "review_state": review["state"] if review else None,
        "reproduction": reproduction,
        "attempts": len(usage["attempts"]) if usage else 0,
        "totals": usage["totals"] if usage else None,
        "capability_usage": cap_usage,
    }


def _comparison_outcome(comparison):
    if not comparison:
        return None
    if "report" not in comparison:
        return {"state": comparison.get("state")}
    counts = {side: {"P0": 0, "P1": 0, "P2": 0} for side in ("baseline", "candidate")}
    for finding in comparison.get("findings", []):
        side = finding.get("version")
        sev = finding.get("severity")
        if side in counts and sev in counts[side]:
            counts[side][sev] += 1
    return {
        "state": comparison["state"],
        "findings_by_side": counts,
        "gaps_count": len(comparison["report"].get("gaps", [])),
    }


def build(data, cases, runs=None):
    """从已核验的实验报告构造脱敏、无本地路径的公开复现声明。"""
    plan = data["plan"]
    left_case, right_case = cases["baseline"], cases["candidate"]
    left_packs, right_packs = _pack_rows(left_case), _pack_rows(right_case)

    observed_models = []
    for key in ("baseline", "candidate"):
        usage = (data[key] or {}).get("usage") or {}
        for attempt in usage.get("attempts", []):
            if attempt.get("model_evidence") and attempt["model_evidence"] not in observed_models:
                observed_models.append(attempt["model_evidence"])
    compare_usage = data.get("comparison_usage") or {}
    for attempt in compare_usage.get("attempts", []):
        if attempt.get("model_evidence") and attempt["model_evidence"] not in observed_models:
            observed_models.append(attempt["model_evidence"])

    codex_version = plan.get("codex_version")
    if codex_version is None and runs:
        versions = [_probe_codex_version(runs[s]) for s in ("baseline", "candidate")]
        if versions[0] and versions[0] == versions[1]:
            codex_version = versions[0]
        elif any(versions):
            codex_version = {"baseline": versions[0], "candidate": versions[1]}

    latest = data["records"][-1] if data.get("records") else None
    latest_record = ({
        "decision": latest["decision"],
        "preference": latest["preference"],
        "scope": latest["scope"],
        "reason": latest["reason"],
        "limitations": latest["limitations"],
        "created_ns": latest["created_ns"],
    } if latest else None)

    checkpoints = [plan[s].get("checkpoint") for s in ("baseline", "candidate")]
    body = {
        "format": FORMAT,
        "kind": KIND,
        "experiment": {
            "mode": plan["mode"],
            "variable": plan.get("variable"),
            "plan_sha256": data["plan_sha256"],
            "differing_fields": list(plan.get("differing_fields", [])),
            "changed_files": list(plan.get("changed_files", [])),
            "unverified": list(plan.get("unverified", [])),
            "shared_checkpoint": bool(all(checkpoints) and plan["baseline"].get("seed") == plan["candidate"].get("seed")),
        },
        "environment": _pair_value(_side_env(left_case), _side_env(right_case)),
        "model": {
            "configured": _pair_value(
                {"model": left_case["runtime"]["model"], "effort": left_case["runtime"]["effort"]},
                {"model": right_case["runtime"]["model"], "effort": right_case["runtime"]["effort"]},
            ),
            "observed": observed_models,
        },
        "harness": {
            "strata": _pair_value(_strata_info(left_case), _strata_info(right_case)),
            "codex": {
                "version": codex_version,
                "sha256": plan.get("codex_sha256"),
                "flags": list(plan.get("codex_flags", isolation.CODEX[1:])),
            },
            "layerfs": _pair_value(_layerfs_info(left_case), _layerfs_info(right_case)),
            "budgets": _pair_value(
                {"author_seconds": left_case["runtime"]["author_seconds"],
                 "review_seconds": left_case["runtime"]["review_seconds"]},
                {"author_seconds": right_case["runtime"]["author_seconds"],
                 "review_seconds": right_case["runtime"]["review_seconds"]},
            ),
            "templates_sha256": _pair_value(plan["baseline"]["templates_sha256"], plan["candidate"]["templates_sha256"]),
            "brief_sha256": _pair_value(left_case.get("brief_sha256"), right_case.get("brief_sha256")),
            "delivery_sha256": _pair_value(left_case.get("delivery_sha256"), right_case.get("delivery_sha256")),
            "prompt_sha256": {
                "baseline": plan["baseline"]["prompt_sha256"],
                "candidate": plan["candidate"]["prompt_sha256"],
            },
            "retain_session": True,
        },
        "capabilities": {
            "subject": _subject(plan, left_packs, right_packs),
            "baseline": left_packs,
            "candidate": right_packs,
        },
        "outcome": {
            "baseline": _side_outcome(data["baseline"]),
            "candidate": _side_outcome(data["candidate"]),
            "candidate_minus_baseline": data["candidate_minus_baseline"],
            "comparison": _comparison_outcome(data.get("comparison")),
            "latest_record": latest_record,
        },
    }
    return {**body, "fingerprint": capabilities._digest(body)}


def validate_card(card):
    require(isinstance(card, dict) and card.get("format") == FORMAT and card.get("kind") == KIND,
            "不是有效的 Strata 复现声明")
    fingerprint = card.get("fingerprint")
    body = {k: v for k, v in card.items() if k != "fingerprint"}
    require(isinstance(fingerprint, str) and fingerprint == capabilities._digest(body),
            "复现声明校验指纹不匹配，可能已被修改")
    return card


def _single(value):
    if isinstance(value, dict) and set(value) == {"baseline", "candidate"}:
        return value["candidate"]
    return value


def verify(card, *, pack=None, model=None, effort=None, blender=None, codex=None,
           layerfs_bin=None, no_layerfs=False, check_host=True):
    """核对一份复现声明相对当前能力包、模型、Harness 与环境是否仍然有效或已过期。"""
    validate_card(card)
    mismatches = []

    def mismatch(scope, field, severity, recorded, current):
        mismatches.append({
            "scope": scope, "field": field, "severity": severity,
            "recorded": recorded, "current": current,
        })

    # 1. Strata 基座版本
    strata = _single(card["harness"]["strata"])
    current_base = base.identity()
    if strata.get("base_sha256") != current_base:
        mismatch("harness", "strata.base_sha256", "breaking", strata.get("base_sha256"), current_base)

    # 2. 能力包核验（工具 / 提示词 / Skill）
    if pack is not None:
        live_pack = capabilities.inspect(Path(pack))
        live_digest = capabilities._digest(live_pack)
        subject = card["capabilities"].get("subject")
        recorded = None
        if subject and subject["name"] == live_pack["name"]:
            recorded = next((p for p in card["capabilities"]["candidate"] if p["name"] == live_pack["name"]), None)
            if recorded is None:
                recorded = next((p for p in card["capabilities"]["baseline"] if p["name"] == live_pack["name"]), None)
        else:
            recorded = next((p for p in card["capabilities"]["candidate"] if p["name"] == live_pack["name"]), None)
        if recorded is None:
            mismatch("capability", f"pack:{live_pack['name']}", "breaking", None, live_digest)
        else:
            if recorded["digest"] != live_digest:
                changed = sorted(k for k in recorded["files"].keys() | live_pack["files"].keys()
                                 if recorded["files"].get(k) != live_pack["files"].get(k))
                mismatch("capability", f"pack:{live_pack['name']}.digest", "breaking",
                         recorded["digest"], live_digest)
                if changed:
                    mismatch("capability", f"pack:{live_pack['name']}.files", "breaking",
                             {k: recorded["files"].get(k) for k in changed},
                             {k: live_pack["files"].get(k) for k in changed})
            if recorded["kind"] != live_pack["kind"]:
                mismatch("capability", f"pack:{live_pack['name']}.kind", "breaking",
                         recorded["kind"], live_pack["kind"])
            if recorded["bind"] != live_pack["bind"]:
                mismatch("capability", f"pack:{live_pack['name']}.bind", "breaking",
                         recorded["bind"], live_pack["bind"])

    # 3. 模型与推理强度
    configured = _single(card["model"]["configured"])
    if model is not None and configured.get("model") != model:
        mismatch("model", "model", "breaking", configured.get("model"), model)
    if effort is not None and configured.get("effort") != effort:
        mismatch("model", "effort", "breaking", configured.get("effort"), effort)

    # 4. Codex CLI Harness
    if codex is not None:
        cli_bin = isolation.runtime(codex) / "bin/codex"
        live_codex_sha = sha(cli_bin)
        live_codex_ver = binary_version(cli_bin)
        rec_codex = card["harness"]["codex"]
        if rec_codex.get("sha256") and rec_codex["sha256"] != live_codex_sha:
            mismatch("harness", "codex.sha256", "breaking", rec_codex["sha256"], live_codex_sha)
        if rec_codex.get("version") and live_codex_ver and rec_codex["version"] != live_codex_ver:
            mismatch("harness", "codex.version", "breaking", rec_codex["version"], live_codex_ver)

    # 5. Blender
    env = _single(card["environment"])
    if blender is not None:
        blender_path = isolation.binary(str(blender)) if not Path(blender).is_file() else Path(blender).resolve()
        live_blender_sha = sha(blender_path)
        live_blender_ver = binary_version(blender_path)
        if env.get("blender_sha256") != live_blender_sha:
            mismatch("environment", "blender_sha256", "breaking", env.get("blender_sha256"), live_blender_sha)
        if env.get("blender_version") and live_blender_ver and env["blender_version"] != live_blender_ver:
            mismatch("environment", "blender_version", "breaking", env["blender_version"], live_blender_ver)

    # 6. LayerFS
    rec_lfs = _single(card["harness"]["layerfs"])
    if no_layerfs:
        if rec_lfs.get("enabled"):
            mismatch("harness", "layerfs.enabled", "breaking", True, False)
    elif layerfs_bin is not None:
        live_lfs = layerfs.release(layerfs_bin)
        if not rec_lfs.get("enabled"):
            mismatch("harness", "layerfs.enabled", "breaking", False, True)
        else:
            for key in ("cli_sha256", "daemon_sha256"):
                if rec_lfs.get(key) != live_lfs.get(key):
                    mismatch("harness", f"layerfs.{key}", "breaking", rec_lfs.get(key), live_lfs.get(key))

    # 7. 宿主环境（跨机差异标记为 env_diff）
    if check_host:
        current_host = {
            "os": f"{platform.system()} {platform.release()}",
            "arch": platform.machine(),
            "python": platform.python_version(),
            "gpu": host_gpu(),
        }
        for key, value in current_host.items():
            if env.get(key) is not None and env.get(key) != value:
                mismatch("environment", key, "env_diff", env.get(key), value)

    breaking = [m for m in mismatches if m["severity"] == "breaking"]
    status = "stale" if breaking else ("env_changed" if mismatches else "verified")
    latest = card["outcome"].get("latest_record")
    return {
        "status": status,
        "fingerprint": card["fingerprint"],
        "mode": card["experiment"]["mode"],
        "variable": card["experiment"]["variable"],
        "latest_decision": latest["decision"] if latest else None,
        "mismatches": mismatches,
    }


def _short(value):
    return f"`{value[:12]}`" if isinstance(value, str) and len(value) >= 12 else (str(value) if value is not None else "未知")


def markdown(card):
    """渲染脱敏的中文复现声明卡片，可直接附入能力文档或 PR。"""
    validate_card(card)
    exp = card["experiment"]
    env = _single(card["environment"])
    model = _single(card["model"]["configured"])
    harness = card["harness"]
    strata = _single(harness["strata"])
    lfs = _single(harness["layerfs"])
    budgets = _single(harness["budgets"])
    subject = card["capabilities"].get("subject")
    outcome = card["outcome"]
    latest = outcome.get("latest_record")

    mode_label = "严格单变量对照" if exp["mode"] == "controlled" else "事后回顾（不可直接归因）"
    lines = [
        "# Strata 实验复现声明",
        "",
        f"- **模式**：{mode_label}",
        f"- **唯一变量**：`{exp['variable'] or '无'}`",
        f"- **声明指纹**：`{card['fingerprint']}`",
        f"- **计划摘要**：`{exp['plan_sha256']}`",
    ]
    if latest:
        lines.append(f"- **最新取舍**：`{latest['decision']}`（人工选稿 `{latest['preference']}`）—— {latest['scope']}")

    lines += [
        "",
        "## 环境",
        "",
        f"- **OS / 架构**：{env.get('os') or '未知'} / {env.get('arch') or '未知'}",
        f"- **Python**：{env.get('python') or '未知'}",
        f"- **GPU**：{env.get('gpu') or '未知'}",
        f"- **Blender**：{env.get('blender_version') or '未知'}（`{env.get('blender_sha256')}`）",
        f"- **分辨率 / 重建容差**：{env['size'][0]}x{env['size'][1]}，最大单通道差 `{env.get('max_channel_delta')}/255`",
        "",
        "## 模型",
        "",
        f"- **配置**：`{model.get('model')}`（推理强度 `{model.get('effort')}`）",
        f"- **实证回报**：{', '.join(f'`{m}`' for m in card['model']['observed']) or '尚无派发'}",
        "",
        "## Harness",
        "",
        f"- **Strata 基座**：commit {_short(strata.get('commit'))}"
        f"{'（dirty）' if strata.get('dirty') else ''}，运行时指纹 `{strata.get('base_sha256')}`",
        f"- **Codex CLI**：{harness['codex'].get('version') or '未知'}（摘要 `{harness['codex'].get('sha256') or '未知'}`）",
        f"- **Codex 参数**：`{' '.join(harness['codex'].get('flags', []))}`",
        f"- **LayerFS**：{'已开启' if lfs.get('enabled') else '已关闭'}"
        + (f"（{lfs.get('version') or '未知'}，cli {_short(lfs.get('cli_sha256'))}，daemon {_short(lfs.get('daemon_sha256'))}）"
           if lfs.get("enabled") else ""),
        f"- **时限**：作者 {budgets['author_seconds']} 秒，审核 {budgets['review_seconds']} 秒",
        f"- **需求原文摘要**：brief `{harness.get('brief_sha256')}`，delivery `{harness.get('delivery_sha256')}`",
    ]

    if subject:
        lines += [
            "",
            "## 测试对象（工具 / 提示词 / Skill）",
            "",
            f"- **名称 / 类型**：`{subject['name']}`（`{subject.get('kind') or '未知'}`）",
            f"- **基线摘要 → 候选摘要**：{_short(subject.get('baseline_digest'))} → {_short(subject.get('candidate_digest'))}",
        ]
        for path, pair in subject.get("changed_files", {}).items():
            lines.append(f"- **变更文件** `{path}`：{_short(pair['baseline'])} → {_short(pair['candidate'])}")

    lines += ["", "## 核验摘要", ""]
    for side in ("baseline", "candidate"):
        s = outcome[side]
        rep = s.get("reproduction")
        rep_text = (f"，复渲最大差 {rep['proof.png']['max_channel_delta']}/255，"
                    f"重建最大差 {rep['rebuilt.png']['max_channel_delta']}/255" if rep else "")
        lines.append(f"- **{side}**：快照 {'有' if s['has_snapshot'] else '无'}，"
                     f"常规审核 `{s['review_state'] or '无'}`，派发 {s['attempts']} 次{rep_text}")
    comp = outcome.get("comparison")
    if comp:
        lines.append(f"- **跨工单盲评**：`{comp.get('state')}`"
                     + (f"，发现 {comp['findings_by_side']}，缺证 {comp['gaps_count']}"
                        if "findings_by_side" in comp else ""))
    if latest:
        lines += [
            f"- **取舍理由**：{latest['reason']}",
            f"- **已知局限**：{latest['limitations']}",
        ]
    return "\n".join(lines) + "\n"


def verify_summary(result):
    labels = {"verified": "已验证匹配", "env_changed": "核心匹配，但宿主环境不同（跨机复现需注意）",
              "stale": "已过期（工具/模型/Harness 已变化，需重新复验）"}
    lines = [
        f"状态：{labels[result['status']]}（{result['status']}）",
        f"声明指纹：{result['fingerprint']}　模式：{result['mode']}　变量：{result['variable'] or '无'}",
    ]
    if result["latest_decision"]:
        lines.append(f"原记录结论：{result['latest_decision']}")
    for m in result["mismatches"]:
        tag = "核心变化" if m["severity"] == "breaking" else "环境差异"
        lines.append(f"- [{tag}] {m['scope']}.{m['field']}：{m['recorded']} -> {m['current']}")
    return "\n".join(lines) + "\n"
