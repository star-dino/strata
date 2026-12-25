"""Blender 静帧的输入、交付、审核与返修规则。注册命令不加载图像依赖。"""
from pathlib import Path
import re

from .files import manifest, require, sha

COMMANDS = {
    "batch": "预览、启动或继续本机对照实验批次",
    "prepare": "冻结静帧输入", "draft": "派发初稿", "review": "独立审核指定版本",
    "experiment": "锁定单变量、跨工单盲评、核算用量与记录取舍",
    "repair": "新会话返修", "status": "复核派发与结论", "reproduce": "不派发模型，独立复渲和重建",
    "library": "本地存入作品、记录人评和查找原图",
    "checkpoint": "隔离试渲并保存阶段快照，或恢复到新目录",
}
TOOLS = ("blender.sh", "geometry.py", "image.py", "scene.py", "README.md")
VERSIONS = ("v0", "v1", "v2")
STYLES = {"gufeng-paper": "古风动画风格（画纸风格）"}
BINDING = re.compile(r"(?:assets/base\.(?:blend|fbx|glb)|ref/[0-9]{3,}\.(?:png|jpe?g))")
TEMPLATES = ("AGENTS.md", "TOOLS.md")
HANDOFF = "HANDOFF.md"
REVIEWERS = ("visual", "engineering", "compare")
VISUAL_LABELS = {"visual": "A", "compare": "AB"}
SCENE = "scene.blend"
BUILD = "src/build.py"
RENDER = "render.png"
PROOF = "proof.png"
REBUILT = "rebuilt.png"
REPRODUCTIONS = (PROOF, REBUILT)
CHECKS = ("geometry.json", *REPRODUCTIONS, "comparison.json")
DEFAULT_CHANNEL_DELTA = 1


def roles(version):
    return REVIEWERS[:2] if version.name == VERSIONS[0] else REVIEWERS


def channel_limit(value):
    if type(value) is not int or not 0 <= value <= 255:
        raise ValueError("max_channel_delta 需要 0 至 255 的整数")
    return value


def outputs(work, size):
    from .tools.image import read_still
    require((work / SCENE).is_file() and (work / SCENE).stat().st_size > 0,
            "缺少 scene.blend")
    require((work / BUILD).is_file() and (work / BUILD).stat().st_size > 0,
            "缺少 src/build.py")
    for name in (RENDER, SCENE, "src"):
        require(not (work / name).is_symlink(), f"交付不能是符号链接 {name}")
    read_still(work / RENDER, tuple(size))
    paths = [SCENE, RENDER]
    for name in manifest(work / "src"):
        path = Path(name)
        if "__pycache__" in path.parts:
            continue
        require(path.suffix in (".py", ".json") and not any(
            part.startswith(".") for part in path.parts), f"未列入交付名单 src/{name}")
        paths.append("src/" + name)
    return {key: sha(work / key) for key in paths}


def _text(text):
    return isinstance(text, str) and text.strip().lower() not in ("", "...", "todo", "tbd", "n/a", "待填")


def validate_report(role, data, files):
    require(isinstance(data, dict) and set(data) == {"inspected", "summary", "evidence", "findings", "keep", "gaps"},
            "报告结构不完整")
    for name in ("inspected", "keep", "gaps"):
        require(isinstance(data[name], list) and all(_text(s) for s in data[name]), f"无效报告字段 {name}")
    require(_text(data["summary"]) and isinstance(data["findings"], list), "缺少审核结论")
    require(data["evidence"] == ("incomplete" if data["gaps"] else "sufficient"),
            "证据充分性与缺口不一致")
    required = ({SCENE, BUILD, RENDER, *CHECKS} if role == "engineering"
                else {f"{label}.png" for label in VISUAL_LABELS[role]})
    seen = set(data["inspected"])
    require(required <= seen <= set(files), f"{role} 的检查路径缺失或不属于本包 {required - seen} {seen - set(files)}")
    if role != "engineering":
        require(any(s.startswith("ref/") for s in seen), "视觉报告缺少参考图依据")
        views = {s for s in files if s.startswith(("A/", "B/"))}
        require(data["evidence"] != "sufficient" or views <= seen, "视觉报告未检查指定附图")
        required.update(views & seen)
    elif data["evidence"] == "sufficient":
        require(all(path in seen for path in files if path.startswith("ref/")), "工程报告未检查指定参考图")
    for item in data["findings"]:
        require(isinstance(item, dict) and set(item) == {"file", "severity", "detail"} and
                item["file"] in (seen if role == "engineering" else required) and
                not item["file"].startswith("ref/") and
                item["severity"] in ("P0", "P1", "P2") and _text(item["detail"]),
                f"{role} 发现项缺少有效依据")
    return data


def assess(reports, labels, current, *, reproduction=None, limit=None):
    issues, losses, keep, gaps = [], [], [], []
    for role, report in reports.items():
        keep.extend(report["keep"])
        gaps.extend(report["gaps"])
        for row in report["findings"]:
            item = {"role": role, **row}
            if role == "compare":
                item["version"] = labels[row["file"][0]]
                losses.append(item)
                if item["version"] != current:
                    continue
            issues.append(item)
    # 未记录阈值的旧工单沿用当时的裁决规则。
    if limit is not None:
        for name in REPRODUCTIONS:
            delta = reproduction[name]["max_channel_delta"]
            if delta > limit:
                issues.append({"role": "engineering", "file": name, "severity": "P1",
                               "detail": f"Max channel delta {delta}/255 exceeds the allowed {limit}/255.",
                               "source": "reproduction"})
    major = any(issue["severity"] in ("P0", "P1") for issue in issues)
    return {"state": "incomplete" if gaps else "revise" if major else "accepted",
            "issues": issues, "losses": losses, "keep": keep, "gaps": gaps}
