"""环境、模型与 Harness 标记采集、脱敏复现声明与过期核验。"""
from functools import lru_cache
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess

from . import base, capabilities, isolation, layerfs
from .casefiles import read, require, sha
from .codex import observed_version

FORMAT = 1
KIND = "strata-experiment-provenance"


def _run_line(argv, *, cwd="/", timeout=5):
    try:
        proc = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError, UnicodeError):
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
    except (OSError, subprocess.SubprocessError, UnicodeError):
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
    except (OSError, subprocess.SubprocessError, UnicodeError):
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
    return observed_version(observed)


def _pack_rows(case):
    rows = []
    for record in case.get("capabilities", []):
        rows.append({
            "name": record["name"],
            "kind": record["kind"],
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


def _label(value):
    # 工具输出可能含构建路径、线程或其他自由文本，仅允许短环境标记。
    if (isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9 ._()+,;-]{1,200}", value)
            and not re.search(r"(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", value)):
        return value
    return None


def _version(value):
    if isinstance(value, dict):
        return {s: _version(value.get(s)) for s in _SIDES}
    if _label(value) and re.fullmatch(r"(?:Blender|codex(?:-cli)?|layerfs) [0-9][A-Za-z0-9._+-]*(?: LTS)?", value):
        return value
    return None


def _layerfs_info(case):
    env = case.get("environment") or {}
    history = case["runtime"].get("layerfs")
    if not isinstance(history, dict):
        return {"enabled": False, "version": None, "cli_sha256": None, "daemon_sha256": None}
    return {
        "enabled": True,
        "version": _version(env.get("layerfs_version")),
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
        "os": _label(env.get("os")),
        "arch": _label(env.get("arch")),
        "python": _label(env.get("python")),
        "gpu": _label(env.get("gpu")),
        "blender_version": _version(env.get("blender_version")),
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
    totals = None
    if usage:
        totals = dict(usage["totals"])
        tools = totals.get("tools", {})
        counts = {"view_image": tools.get("view_image", 0),
                  "other": sum(n for name, n in tools.items() if name != "view_image")}
        totals["tools"] = {name: n for name, n in counts.items() if n}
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
        "totals": totals,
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
        "record_sha256": capabilities._digest(latest),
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
                "version": _version(codex_version),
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
            "retain_session": _pair_value(data["baseline"].get("retain_session"),
                                          data["candidate"].get("retain_session")),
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
            "identical_view_count": len(data["identical_views"]) if "identical_views" in data else None,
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


_SIDES = ("baseline", "candidate")


def _side(value, side):
    """格式 1 只对不相同的值拆侧。Codex 的版本还会嵌在共享的 harness 对象内。"""
    if isinstance(value, dict) and set(value) == set(_SIDES):
        return value[side]
    return value


def _context(card, side):
    harness = {k: _side(v, side) for k, v in card["harness"].items()}
    harness["codex"] = {k: _side(v, side) for k, v in harness["codex"].items()}
    return {
        **harness,
        "environment": _side(card["environment"], side),
        "configured": _side(card["model"]["configured"], side),
        "packs": {p["name"]: p for p in card["capabilities"][side]},
    }


def _status(mismatches, unverified):
    if any(m["severity"] == "breaking" for m in mismatches):
        return "stale"
    if unverified:
        return "incomplete"
    return "env_changed" if mismatches else "verified"


def verify(card, *, pack=None, model=None, effort=None, blender=None, codex=None,
           layerfs_bin=None, no_layerfs=False, check_host=True):
    """分别核对两侧。关键摘要或实测值缺失时保留缺证，工具版本文字仅作补充。"""
    validate_card(card)
    records = {side: _context(card, side) for side in _SIDES}
    checks = {side: {} for side in _SIDES}
    missing = {side: set(card["experiment"].get("unverified", ())) for side in _SIDES}
    mismatches = []

    def check(scope, field, recorded, current, *, severity="breaking", optional=False, applies=None):
        # 同一项两侧完全相同的漂移只报一次，保留旧客户端使用的字段和计数。
        changes = []
        for side, record in records.items():
            old = recorded(record)
            if applies is not None and side not in applies:
                state = "not_applicable"
            elif old is None or current is None:
                state = "unknown"
                if not optional:
                    missing[side].add(field)
            elif old == current:
                state = "match"
            else:
                state = "drift"
                changes.append({"scope": scope, "field": field, "severity": severity,
                                "recorded": old, "current": current, "side": side})
            checks[side][field] = state
        if len(changes) == 2 and changes[0]["recorded"] == changes[1]["recorded"]:
            changes.pop()
            changes[0].pop("side")
        mismatches.extend(changes)

    check("harness", "strata.base_sha256", lambda r: r["strata"].get("base_sha256"), base.identity())

    live_packs = {}
    paths = [pack] if isinstance(pack, (str, Path)) else pack or ()
    for path in paths:
        live = capabilities.inspect(Path(path))
        name = live["name"]
        require(name not in live_packs, f"重复指定能力包 {name}")
        live_packs[name] = live
    names = set(live_packs).union(*(record["packs"] for record in records.values()))
    subject = card["capabilities"].get("subject")
    for name in sorted(names):
        live = live_packs.get(name)
        prefix = f"pack:{name}"
        targets = [side for side, record in records.items() if name in record["packs"]]
        # 受控替换的唯一变量只核对候选版，删除实验则只核对基线版。
        if subject and subject["name"] == name:
            targets = targets[-1:]
        if not targets:
            check("capability", prefix, lambda r: name in r["packs"], True)
            continue

        def pack_field(key, value):
            check("capability", f"{prefix}.{key}", lambda r: r["packs"].get(name, {}).get(key),
                  value, applies=targets)

        pack_field("digest", capabilities._digest(live) if live else None)
        if not live:
            continue
        for key in ("files", "kind", "bind"):
            pack_field(key, live[key])
        for change in mismatches:
            if change["field"] == f"{prefix}.files":
                old, new = change["recorded"], change["current"]
                changed = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
                change.update(recorded={k: old.get(k) for k in changed},
                              current={k: new.get(k) for k in changed})

    check("model", "model", lambda r: r["configured"].get("model"), model)
    check("model", "effort", lambda r: r["configured"].get("effort"), effort)

    cli = isolation.runtime(codex) / "bin/codex" if codex is not None else None
    check("harness", "codex.sha256", lambda r: r["codex"].get("sha256"), sha(cli) if cli else None)
    if cli:
        check("harness", "codex.version", lambda r: r["codex"].get("version"), binary_version(cli), optional=True)

    binary = None
    if blender is not None:
        binary = Path(blender).resolve() if Path(blender).is_file() else isolation.binary(str(blender))
    check("environment", "blender_sha256", lambda r: r["environment"].get("blender_sha256"),
          sha(binary) if binary else None)
    if binary:
        check("environment", "blender_version", lambda r: r["environment"].get("blender_version"),
              binary_version(binary), optional=True)

    enabled = None if layerfs_bin is None and not no_layerfs else not no_layerfs
    check("harness", "layerfs.enabled", lambda r: r["layerfs"]["enabled"], enabled)
    if enabled:
        live_lfs = layerfs.release(layerfs_bin)
        targets = [side for side, record in records.items() if record["layerfs"]["enabled"]]
        for key in ("cli_sha256", "daemon_sha256"):
            check("harness", f"layerfs.{key}", lambda r: r["layerfs"].get(key),
                  live_lfs.get(key), applies=targets)

    if check_host:
        current_host = {
            "os": f"{platform.system()} {platform.release()}",
            "arch": platform.machine(),
            "python": platform.python_version(),
            "gpu": host_gpu(),
        }
        for key, value in current_host.items():
            check("environment", key, lambda r: r["environment"].get(key), value,
                  severity="env_diff", optional=key == "gpu")
    else:
        for side in _SIDES:
            missing[side].add("host")

    sides = {}
    for side in _SIDES:
        relevant = [m for m in mismatches if m.get("side", side) == side]
        sides[side] = {"status": _status(relevant, missing[side]), "checks": checks[side],
                       "unverified": sorted(missing[side])}
    unverified = sorted(set().union(*missing.values()))
    latest = card["outcome"].get("latest_record")
    return {
        "status": _status(mismatches, unverified),
        "unverified": unverified,
        "fingerprint": card["fingerprint"],
        "mode": card["experiment"]["mode"],
        "variable": card["experiment"]["variable"],
        "latest_decision": latest["decision"] if latest else None,
        "mismatches": mismatches,
        "sides": sides,
    }


def _short(value):
    return f"`{value[:12]}`" if isinstance(value, str) and len(value) >= 12 else (str(value) if value is not None else "未知")


def _details(record):
    env, model = record["environment"], record["configured"]
    strata, cli = record["strata"], record["codex"]
    lfs, budgets = record["layerfs"], record["budgets"]
    layer = "已关闭"
    if lfs["enabled"]:
        layer = (f"已开启（{lfs.get('version') or '未知'}，cli {_short(lfs.get('cli_sha256'))}，"
                 f"daemon {_short(lfs.get('daemon_sha256'))}）")
    return {
        "OS / 架构": f"{env.get('os') or '未知'} / {env.get('arch') or '未知'}",
        "Python": _label(env.get("python")) or "未知",
        "GPU": _label(env.get("gpu")) or "未知",
        "Blender": f"{env.get('blender_version') or '未知'}（`{env.get('blender_sha256') or '未知'}`）",
        "分辨率": "×".join(map(str, env["size"])),
        "重建容差": _short(env.get("max_channel_delta")) + "/255",
        "模型 / 推理强度": f"`{model.get('model') or '未知'}` / `{model.get('effort') or '未知'}`",
        "Strata": f"commit {_short(strata.get('commit'))}" + ("（dirty）" if strata.get("dirty") else ""),
        "基座指纹": f"`{strata.get('base_sha256') or '未知'}`",
        "Codex CLI": cli.get("version") or "未知",
        "Codex 摘要": f"`{cli.get('sha256') or '未知'}`",
        "Codex 参数": f"`{' '.join(cli.get('flags', []))}`",
        "LayerFS": layer,
        "时限": f"作者 {budgets['author_seconds']} 秒，审核 {budgets['review_seconds']} 秒",
        "brief / delivery 摘要": f"{_short(record.get('brief_sha256'))} / {_short(record.get('delivery_sha256'))}",
        "能力包": "、".join(f"`{name}` {_short(pack['digest'])}" for name, pack in record["packs"].items()) or "无",
    }


def markdown(card):
    """渲染脱敏的中文复现声明卡片，可直接附入能力文档或 PR。"""
    validate_card(card)
    exp = card["experiment"]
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
        lines.append(f"- **最新取舍**：`{latest['decision']}`（人工选稿 `{latest['preference']}`）")

    lines += ["", "## 环境、模型与 Harness", "", "| 项目 | 基线 baseline | 候选 candidate |", "| --- | --- | --- |"]
    left, right = (_details(_context(card, side)) for side in _SIDES)
    for label in left:
        cells = [v.replace("|", r"\|").replace("\n", " ") for v in (left[label], right[label])]
        lines.append(f"| {label} | {cells[0]} | {cells[1]} |")
    observed = ", ".join(f"`{m}`" for m in card["model"]["observed"])
    lines += ["", f"模型实证回报（两侧及盲评合并） {observed or '未知'}"]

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
        lines.append(f"- **跨工单盲评** `{comp.get('state')}`")
        if "findings_by_side" in comp:
            for side, counts in comp["findings_by_side"].items():
                lines.append(f"  - {side} " + "，".join(f"{k} {v}" for k, v in counts.items()))
            lines.append(f"  - 缺证 {comp['gaps_count']}")
        if outcome.get("identical_view_count"):
            lines.append(f"  - 两版像素相同的视角有 {outcome['identical_view_count']} 个，不能据此区分版本")
    if latest and latest.get("record_sha256"):
        lines.append(f"- 取舍原文留在主持端，记录摘要 `{latest['record_sha256']}`")
    return "\n".join(lines) + "\n"


def verify_summary(result):
    labels = {"verified": "已验证匹配", "env_changed": "核心匹配，但宿主环境不同（跨机复现需注意）",
              "incomplete": "核验不完整（缺少原始证据或本次核验参数）",
              "stale": "已过期（工具/模型/Harness 已变化，需重新复验）"}
    lines = [
        f"状态：{labels[result['status']]}（{result['status']}）",
        f"声明指纹：{result['fingerprint']}　模式：{result['mode']}　变量：{result['variable'] or '无'}",
    ]
    if result["latest_decision"]:
        lines.append(f"原记录结论：{result['latest_decision']}")
    if result.get("unverified"):
        lines.append("未核验项：" + "、".join(result["unverified"]))
    for side, report in result.get("sides", {}).items():
        missing = [key for key, state in report["checks"].items() if state == "unknown"]
        lines.append(f"- {side} {report['status']}" + (f"（缺证 {', '.join(missing)}）" if missing else ""))
    for m in result["mismatches"]:
        tag = "核心变化" if m["severity"] == "breaking" else "环境差异"
        old, new = (json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v
                    for v in (m["recorded"], m["current"]))
        lines.append(f"- [{tag}] {m.get('side', '两侧')} {m['scope']}.{m['field']} {old} -> {new}")
    return "\n".join(lines) + "\n"
