"""按工单显式选取的作者材料。只校验和复制，不在宿主导入包内代码。"""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re

from .casefiles import VERSIONS, copy_files, load_case, manifest, read, require, save, sha, staging
from .isolation import REPO, ROOT

KINDS = {"tool": ("tools/capabilities", "README.md"),
         "skill": (".agents/skills", "SKILL.md"),
         "guide": ("tools/capabilities", "README.md")}
STYLES = {"gufeng-paper": "古风动画风格（画纸风格）"}
DOCS = {".md", ".png", ".jpg", ".jpeg"}
CODE = {".py", ".json", ".yaml", ".yml"}


def _ordinary(path):
    require(path.resolve() == Path(os.path.abspath(path)) and path.is_dir(),
            f"需要不经链接的独立目录 {path}")


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False).encode()).hexdigest()


def _file(name, kind):
    p = Path(name)
    require(p.parts and not p.is_absolute() and name == p.as_posix()
            and all(not s.startswith(".") and re.fullmatch(r"[\w -][\w .-]*", s) for s in p.parts)
            and p.suffix.lower() in (DOCS if kind == "guide" else DOCS | CODE)
            and p.name.lower() not in {"agents.md", "auth.json", "case.json", "private.json",
                                       "request.json", "decision.json", "status.json", "snapshot.json"}
            and not re.search(r"credentials|secrets?", name, re.I),
            f"能力文件越界或类型不支持 {name}")


def validate(record):
    require(isinstance(record, dict) and set(record) == {"name", "kind", "files", "bind", "purpose"},
            "能力清单字段不符")
    name, kind, files = record["name"], record["kind"], record["files"]
    require(isinstance(name, str) and re.fullmatch("[a-z][a-z0-9-]{0,62}", name), "能力名称无效")
    require(kind in KINDS and isinstance(record["purpose"], str) and record["purpose"].strip(),
            "请说明能力类型和适用场景")
    require(isinstance(files, dict) and KINDS[kind][1] in files, f"缺少入口 {KINDS[kind][1]}")
    for key in files:
        _file(key, kind)
    require(isinstance(record["bind"], dict) and all(
        re.fullmatch(r"(?:assets/base\.(?:blend|fbx|glb)|ref/[0-9]{3,}\.(?:png|jpe?g))", k)
        for k in record["bind"]), "仅能绑定已命名的底模或参考图")
    for value in (*files.values(), *record["bind"].values()):
        require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "需要 SHA-256 摘要")


def pack(source, dest, name, kind, purpose, names, bindings):
    _ordinary(source)
    require(not dest.resolve().is_relative_to(REPO) and not dest.resolve().is_relative_to(source.resolve()),
            "能力包请放在仓库和来源目录外")
    require(len(names) == len(set(names)) and len(dict(bindings)) == len(bindings), "重复文件或绑定")
    files = {}
    for key in sorted(names):
        _file(key, kind)
        p = source / key
        require(p.resolve() == source.resolve() / key and p.is_file() and p.stat().st_nlink == 1,
                f"不接受链接或特殊文件 {key}")
        files[key] = sha(p)
    record = dict(name=name, kind=kind, purpose=purpose, files=files, bind=dict(bindings))
    validate(record)
    with staging(dest) as temp:
        copy_files(source, temp / "payload", files)
        save(temp / "manifest.json", record)
        require(inspect(temp) == record, "打包期间有变化")
    return _digest(record)


def inspect(folder):
    _ordinary(folder)
    record = read(folder / "manifest.json")
    validate(record)
    expected = {"manifest.json": sha(folder / "manifest.json"),
                **{"payload/" + k: v for k, v in record["files"].items()}}
    require(manifest(folder) == expected and all((folder / k).stat().st_nlink == 1 for k in expected),
            f"包内有额外、缺失或变动的文件 {folder}")
    return record


def prefix(record):
    return KINDS[record["kind"]][0] + "/" + record["name"] + "/"


def mismatches(record, inputs):
    return [key for key, digest in record["bind"].items() if inputs.get(key) != digest]


def selected(records, inputs):
    """重新计算作者可见的路径和摘要，不直接信任目标路径。"""
    files = {}
    seen = set()
    for record in records:
        validate(record)
        name = record["name"]
        require(name not in seen, f"重复的能力名称 {name}")
        seen.add(name)
        if missing := mismatches(record, inputs):
            raise ValueError(f"{name} 不适用，工单输入缺失或版本不符 {missing}")
        files.update({prefix(record) + k: v for k, v in record["files"].items()})
    require(files.keys().isdisjoint(inputs), "能力路径与工单冲突")
    return files


def author_suffix(records, style):
    """生成唯一允许随选包变化的任务文字。"""
    if not records:
        return ""
    text = ""
    if style:
        guide, *records = records
        require(style in STYLES and guide["name"] == style and guide["kind"] == "guide",
                "风格与作者清单不符")
        text = f"\nRead {prefix(guide)}README.md before choosing materials and linework."
    entries = [prefix(r) + KINDS[r["kind"]][1] for r in records]
    if entries:
        text += "\nAuthor resources for this task: " + ", ".join(entries) + "."
    return text + " Keep studies separate. The clean build has no author resources."


def freeze(packs, root, inputs, templates, *, style=None):
    resources = []
    if style is not None:
        require(style in STYLES, "未知的作者风格")
        source = ROOT / "styles" / style
        _ordinary(source)
        guide = dict(name=style, kind="guide", purpose=STYLES[style],
                     files={"README.md": sha(source / "README.md")}, bind={})
        resources.append((source, guide))
    for folder, digest in packs:
        record = inspect(Path(folder))
        require(_digest(record) == digest, f"所选能力的摘要不符 {folder}")
        resources.append((Path(folder) / "payload", record))
    records = [record for _, record in resources]
    expected = selected(records, inputs)
    for source, record in resources:
        copy_files(source, root / prefix(record), record["files"])
    require(manifest(root) == expected, "能力副本不符")
    templates["author"] += author_suffix(records, style)
    return records


def author_files(case):
    return selected(case.get("capabilities", []), case["inputs"])


def verify_retry(case, probe):
    """重试允许沿用编辑中的源码与草稿，但不能更换工具、参考或底模。"""
    from .isolation import digest_files
    files = probe.get("retry_files")
    require(isinstance(files, dict) and probe["marker"] == "STRATA_ISOLATED " + digest_files(files),
            "重试前的作者挂载记录不符")
    fixed = {**case["inputs"], **author_files(case)}
    require(all(files.get(k) == h for k, h in fixed.items())
            and not any(k.startswith(("ref/", "assets/", "tools/", ".agents/"))
                        for k in files.keys() - fixed.keys()), "重试时作者材料不符")


class SinglePath(argparse.Action):
    """同一次操作只允许一个工作区、一个保存目标。"""
    def __call__(self, parser, namespace, values, option_string=None):
        require(getattr(namespace, self.dest, None) is None, f"{option_string} 不能重复")
        setattr(namespace, self.dest, values)


def study_folder(work, directory):
    """先确认对照目录不经链接，后续只读核验。"""
    sub = Path(directory)
    require(len(sub.parts) > 1 and sub.parts[0] == "studies" and directory == sub.as_posix()
            and not any(k.startswith(".") for k in sub.parts), "需要 studies 下的相对目录")
    folder = work / sub
    _ordinary(folder)
    return folder


def verify_study(work, directory, case, snapshot, *, local_inputs=False):
    """核对自报的参考对照收据。只从已知工作区读取，不执行工具或解析图片。"""
    folder = study_folder(work, directory)
    actual = manifest(folder)
    require(all((folder / k).stat().st_nlink == 1 for k in actual), "对照记录不能用硬链接")
    receipt = read(folder / "receipt.json")
    require(isinstance(receipt, dict) and all(isinstance(receipt.get(k), dict) and receipt[k]
            for k in ("inputs", "outputs", "snapshots")), "对照收据不完整")
    inputs, outputs, copies = (receipt[k] for k in ("inputs", "outputs", "snapshots"))
    require(outputs == {f"{directory}/{k}": h for k, h in actual.items() if k != "receipt.json"},
            "对照目录与已登记产物不一致")
    tools = author_files(case)
    fixed = {**case["inputs"], **tools}
    if snapshot is not None and not local_inputs:
        fixed.update(snapshot)
    else:
        # 未交卷或检查另支时只接受对照中实际封存的源码。正式快照仅用于事后比较。
        fixed.update({k.removeprefix("source/"): h for k, h in actual.items()
                      if k.startswith("source/src/") and "source_files" in receipt})
        for name in ("scene.blend", "neutral.blend"):
            if name in inputs:
                fixed[name] = sha(work / name)
                require(isinstance(receipt.get("scene_sha256"), dict)
                        and fixed[name] == receipt["scene_sha256"].get(name), "固定场景与检查时不符")
    refs = {k for k in inputs if k.startswith("ref/") and k in case["inputs"]}
    used = [r for r in case.get("capabilities", []) if r["kind"] == "tool"
            and any(prefix(r) + k in inputs for k in r["files"] if Path(k).suffix.lower() == ".py")]
    require(refs and used, "缺少已发放的工具或参考")
    for record in used:
        bound = {k for k in record["bind"] if k.startswith("ref/")}
        require(not bound or not refs.isdisjoint(bound),
                f"对照未列出工具 {record['name']} 绑定的任何参考图")
    require(set(copies) == {k for k in inputs if k.startswith("views/")}, "对照副本清单不一致")
    current = {}
    for key, source in inputs.items():
        digest = source.get("sha256") if isinstance(source, dict) else source
        if key in copies:
            require(re.fullmatch(r"views/[\w-][\w.-]*\.(?:png|jpe?g)", key, re.I)
                    and copies[key] == f"{directory}/{key}" and copies[key] in outputs
                    and outputs[copies[key]] == digest, "视图与留存副本不一致")
            path = work / key
            require(not path.parent.is_symlink() and not path.is_symlink(), "视图不得经链接读取")
            current[key] = sha(path) == digest if path.exists() else None
        else:
            require(key in fixed and fixed[key] == digest, "对照输入未获准或与冻结件不符")
    result = dict(directory=directory, receipt_sha256=actual["receipt.json"], inputs=len(inputs),
                  outputs=len(outputs), current_view_matches=current)
    if "source_files" in receipt or "scene_sha256" in receipt:
        src, scenes = receipt.get("source_files"), receipt.get("scene_sha256")
        require(isinstance(src, dict) and src and all(
                k.startswith("src/") and Path(k).suffix in (".py", ".json")
                and not any(n.startswith(".") for n in Path(k).parts) for k in src)
                and src == {k.removeprefix("source/"): h for k, h in actual.items() if k.startswith("source/")},
                "对照所存源码与副本不符")
        require(isinstance(scenes, dict) and set(scenes) == {"neutral.blend", "scene.blend"}
                and all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in scenes.values()),
                "对照场景摘要不完整")
        if snapshot is None:
            result["archived_source_files"] = len(src)
        else:
            result.update(snapshot_source_matches=src == {k: h for k, h in snapshot.items() if k.startswith("src/")},
                          snapshot_scene_matches=scenes["scene.blend"] == snapshot.get("scene.blend"))
    return result


def _usage(attempt, case):
    """只读公开的已完成命令。每次派发使用自己的行号，不拼接日志。"""
    rows = []
    for record in case.get("capabilities", []):
        rows.append(dict(name=record["name"], sha256=_digest(record), path=prefix(record),
                         files=len(record["files"]), command_mentions=[]))
    in_turn = False
    with (attempt / "run.events.jsonl").open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            event = json.loads(raw)
            if event["type"] in ("turn.started", "turn.failed", "turn.completed"):
                in_turn = event["type"] == "turn.started"
            item = event.get("item", {})
            if event.get("type") != "item.completed" or item.get("type") != "command_execution":
                continue
            require(in_turn and isinstance(item.get("command", ""), str), "命令不在轮次内或命令字段无效")
            for row in rows:
                if row["path"] in item.get("command", ""):
                    row["command_mentions"].append(dict(line=line, exit_code=item.get("exit_code")))
    return rows


def _check_trace(attempt, case, receipt):
    """失败收据只能证明派发失败。还须有退出证据和可归属的单轮事件。"""
    from . import dispatch
    info, _ = dispatch.read_events(attempt / "run.events.jsonl", model=case["runtime"]["model"], open_turn=True)
    counts = info["event_counts"]
    require(info["errors"] == info["service_errors"]
            and counts.get("turn.completed", 0) + counts.get("turn.failed", 0) <= 1,
            "缺少可归属的单轮事件，或模型声明不符")
    if attempt.name == "1" and (attempt.parent / "interruption.json").is_file() and "sha256" not in receipt:
        return
    require(type(receipt["exit_code"]) is int and not receipt["launch_error"]
            and receipt["model_evidence"] in ("仅确认请求参数", "声明一致")
            and datetime.fromisoformat(receipt["started_at"]) <= datetime.fromisoformat(receipt["finished_at"])
            <= datetime.now(timezone.utc),
            "作者进程终态或请求不完整")


def _unfinished(folder, case):
    from . import jobs, reviews
    _ordinary(folder)
    job = folder / "author"
    _ordinary(job)
    jobs.check_unsubmitted(folder, case)
    receipt, attempt = jobs.checked_attempts(job, "author", case)
    require(not receipt["ok"] and receipt["state"] in ("failed", "interrupted", "timeout")
            and "sha256" in receipt, "需要可复核的失败、停止或超时终态")
    _check_trace(attempt, case, receipt)
    if attempt.name == "2":
        prior = jobs.check_attempt(job, job / "1", "author", case)
        _check_trace(job / "1", case, prior)
        if "finished_at" in prior:
            require(datetime.fromisoformat(prior["finished_at"]) <= datetime.fromisoformat(receipt["started_at"]),
                    "重试时间早于首次结束时间")
    reviews.verify_author_inputs(folder, case, attempt)
    return receipt, attempt


def report(run, version, studies=(), *, unfinished=False, study_root=None):
    # 仅共享读取已有锁，不创建文件。重试间隙的首试终态不能当作最终状态。
    path = run / ".dispatch.lock"
    if unfinished and (path.exists() or path.is_symlink()):
        require(path.is_file() and not path.is_symlink(), "调度锁必须是独立文件")
        with path.open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("调度尚未结束，不能核对未交卷终态") from None
            return _report(run, version, studies, unfinished, study_root)
    return _report(run, version, studies, unfinished, study_root)


def _report(run, version, studies, unfinished, study_root):
    from . import jobs, reviews
    case = load_case(run)
    folder = run / version
    job = folder / "author"
    if unfinished:
        receipt, attempt = _unfinished(folder, case)
    else:
        reviews.verify_snapshot(folder, case)
        _, attempt = jobs.result(job, "author", case)
    result = dict(version=version, attempt=attempt.name, resources=_usage(attempt, case),
                  note="核对发放和终次作者公开命令中的路径提及，不能证明已看、采纳或带来改善。")
    if unfinished:
        result.update(delivered=False, state=receipt["state"], exit_code=receipt["exit_code"],
                      events_sha256=receipt["sha256"]["run.events.jsonl"])
        result["note"] = "未交卷，仅作本地诊断。工作区与留样不构成正式快照。" + result["note"]
    if attempt.name == "2":
        first = job / "1"
        prior = jobs.check_attempt(job, first, "author", case)
        result["prior_attempt"] = dict(attempt="1", state=prior["state"], resources=_usage(first, case))
        result["note"] += " prior_attempt 单列首次尝试，命令行号各自对应同次官方事件流。"
    work = run / "work" / version
    if study_root is not None:
        require(studies, "--study-root 需要 --study")
        work = study_folder(work, study_root)
        result["study_root"] = study_root
    if studies:
        snapshot = None if unfinished else read(folder / "snapshot.json")["files"]
        result["studies"] = [verify_study(work, s, case, snapshot, local_inputs=study_root is not None)
                             for s in studies]
        result["note"] += " 对照收据仅核文件一致性，不能证明生成过程、实际机位或创作判断。"
    return result


def configure(parser):
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("pack", help="按明确的文件名单生成独立作者包")
    add.add_argument("source", type=Path)
    add.add_argument("dest", type=Path)
    add.add_argument("--name", required=True)
    add.add_argument("--kind", choices=KINDS, required=True)
    add.add_argument("--purpose", required=True, help="供选包人查阅，不进入作者工作区")
    add.add_argument("--file", action="append", required=True, dest="names", help="包内相对路径，可重复")
    add.add_argument("--bind", action="append", nargs=2, default=[], metavar=("INPUT", "SHA256"))
    listing = sub.add_parser("list", help="检查父目录下的能力包并列出用途和摘要")
    listing.add_argument("catalog", type=Path)
    listing.add_argument("--for-run", type=Path, help="只读检查在指定工单的选取情况与输入错配")
    trace = sub.add_parser("report", help="核验作者材料发放和命令线索，默认要求正式交付")
    trace.add_argument("run", type=Path)
    trace.add_argument("version", choices=VERSIONS)
    trace.add_argument("--unfinished", action="store_true", help="只读诊断未交卷且有进程终态的尝试")
    trace.add_argument("--study-root", action=SinglePath, help="另支在工作区 studies/ 下的相对目录，与 --study 合用")
    trace.add_argument("--study", action="append", default=[], help="核对作者工作区中留存参考对照收据的相对目录，可重复")


def run(args):
    if args.action == "pack":
        print(pack(args.source, args.dest, args.name, args.kind, args.purpose, args.names, args.bind))
        return
    if args.action == "list":
        _ordinary(args.catalog)
        result = []
        case = load_case(args.for_run.resolve()) if args.for_run else None
        for p in sorted(args.catalog.glob("*/manifest.json")):
            record = inspect(p.parent)
            row = {**record, "directory": str(p.parent), "files": len(record["files"]),
                   "sha256": _digest(record)}
            if case:
                row.update(selected=record in case.get("capabilities", []),
                           mismatches=mismatches(record, case["inputs"]))
            result.append(row)
    else:
        result = report(args.run.resolve(), args.version, args.study, unfinished=args.unfinished,
                        study_root=args.study_root)
    print(json.dumps(result, indent=2, ensure_ascii=False))
