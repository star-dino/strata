"""本机试渲。先封存输入，再用临时副本执行，不改变正式版本。"""
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time

from PIL import Image

from . import base, inspection
from .capabilities import SinglePath, study_folder, verify_study
from .casefiles import (REPO, VERSIONS, copy_files, handoff_files, load_case, manifest, read, require,
                        save, sha, staging)


def configure(parser):
    sub = parser.add_subparsers(dest="operation", required=True)
    trial = sub.add_parser("run", help="工单目录、含 src 的工作目录、全新快照目录")
    source = sub.add_parser("save", help="仅冻结当前源码和输入，不渲染")
    for command in (trial, source):
        command.add_argument("run", type=Path)
        command.add_argument("work", help="工作目录。save 也可用 v0、v1、v2 指定工单内作者版本")
        command.add_argument("stage", type=Path)
        command.add_argument("--note", required=True, help="本轮要验证什么")
        command.add_argument("--parent", type=Path)
    source.add_argument("--study", action=SinglePath, help="从指定版本下 studies/ 内的对照取源码")
    source.add_argument("--study-root", action=SinglePath, help="另支在 studies/ 下的相对目录，与 --study 合用")
    trial.add_argument("--script", default="src/build.py")
    trial.add_argument("--output", action="append", required=True)
    trial.add_argument("--seconds", type=int, default=900)
    check = sub.add_parser("verify", help="核验快照，可指定父阶段核对关系")
    restore = sub.add_parser("restore", help="核验后恢复，已有目录不覆盖")
    for command in (check, restore):
        command.add_argument("stage", type=Path)
        command.add_argument("--parent", type=Path)
        command.add_argument("--inputs-only", action="store_true")
    restore.add_argument("destination", type=Path)


def changed(old, new):
    return sorted(k for k in old.keys() | new.keys()
                  if k.startswith("src/") and old.get(k) != new.get(k))


def parent_record(stage):
    source = read(stage / "input.json").get("kind") == "source"
    record, _ = verify(stage, source)
    return record, sha(stage / "result.json")


def verify(stage, inputs_only=False, parent=None):
    require(stage.is_dir() and not stage.is_symlink(), "快照目录无效")
    record = read(stage / "input.json")
    digest = sha(stage / "input.json")
    seal = stage / "input.sha256"
    if record.get("format") == 2 or seal.exists():
        require(seal.is_file() and not seal.is_symlink() and seal.read_text() == digest,
                "源码快照记录或输入记录已变动")
    require(manifest(stage / "input") == record["files"], "阶段输入已变动")
    if parent is not None:
        previous, result_hash = parent_record(parent)
        require(record.get("parent", {}).get("result") == result_hash
                and record["case"] == previous["case"]
                and record["changed"] == changed(previous["files"], record["files"]),
                "父快照摘要、工单或改动清单不符")
    result_path = stage / "result.json"
    if inputs_only and not result_path.exists() and not result_path.is_symlink():
        if "format" not in record:
            print("旧快照缺少结果，仅核对文件和输入清单，无法验证清单本身", file=sys.stderr)
        else:
            require(record.get("format") == 2 and record.get("kind") == "trial",
                    "缺少结果和可核验的试渲输入封签")
        return record, {}
    result = read(result_path)
    require(result["input"] == digest, "输入记录已变动")
    if record.get("kind") == "source":
        names = {"input", "input.json", "result.json"}
        if seal.is_file():
            names.add("input.sha256")
        require(result == {"kind": "source", "input": digest} and {p.name for p in stage.iterdir()} == names,
                "源码快照记录不符")
        require(inputs_only, "仅有源码，请使用 --inputs-only")
    if inputs_only:
        return record, {}
    require(result["ok"] is True and result["log"] == sha(stage / "run.log")
            and manifest(stage / "output") == result["files"]
            and sorted(result["files"]) == record["outputs"]
            and not (result["files"].keys() & record["files"].keys()), "阶段未完成或产物已变动")
    return record, result["files"]


def sources(work):
    src = {"src/" + k: v for k, v in manifest(work / "src").items()
           if "__pycache__" not in Path(k).parts}
    require(src and all(Path(k).suffix in (".py", ".json") and (work / k).stat().st_nlink == 1 and
                not any(s.startswith(".") for s in Path(k).parts) for k in src), "仅收录源码和 JSON")
    return src


def draft_files(run, case, stage, *, frozen=None):
    """试稿只提供源码和作者备注。工单输入始终由 prepare 提供。"""
    digest = sha(stage / "input.json")
    if frozen is None:
        record, _ = verify(stage, inputs_only=True)
        require((stage / "input.sha256").is_file() or (stage / "result.json").is_file(),
                "未封签且无结果的旧快照不能作为初稿起点")
        origin = stage / "input"
    else:
        require(digest == frozen, "初稿起点的输入记录已变动")
        record = read(stage / "input.json")
        origin = stage
    require(record["case"] == sha(run / "case.json"), "初稿快照属于其他工单")
    files = {**sources(origin), **handoff_files(origin)}
    require(record["files"] == {**case["inputs"], **files}
            and sha(stage / "input.json") == digest, "初稿源码、交接或工单输入不符")
    if frozen is not None:
        require(manifest(stage) == {"input.json": digest, **files}, "初稿起点清单不符")
    return digest, files


def _outside_stages(path):
    for parent in path.resolve().parents:
        require(not (parent / "case.json").is_file(), "新目录不能写入已有工单")
        require(not ((parent / "input.json").is_file() and (parent / "input").is_dir()),
                "新目录不能写入已有快照")


def capture(args):
    case = load_case(args.run)
    source = args.operation == "save"
    stage = args.stage
    _outside_stages(stage)
    require(args.note.strip(), "需要试验目的")
    version = args.work if source and args.work in VERSIONS else None
    work = args.run.resolve() / "work" / version if version else Path(os.path.abspath(args.work))
    require(work.is_dir() and work == work.resolve(), "需要独立的工作目录")
    require(not any(stage.resolve().is_relative_to(p.resolve()) for p in (work, args.run)),
            "快照请放在工单和工作目录外")
    study = args.study if source else None
    if source and args.study_root is not None:
        require(study is not None, "--study-root 需要 --study")
        work = study_folder(work, args.study_root)
    require(study is None or version, "--study 需要工单中的作者版本")
    origin = study_folder(work, study) / "source" if study is not None else work
    require(origin.is_dir() and not origin.is_symlink(), "该对照没有独立源码")
    src = sources(origin)
    # 历史对照只带当时的源码，不能混入工作区今天的交接。
    notes = {} if study is not None else handoff_files(work)
    record = dict(format=2, kind="source" if source else "trial",
                  base_sha256=base.identity(),
                  case=sha(args.run / "case.json"), blender=case["blender_sha256"],
                  note=args.note, started=time.time(), files={**case["inputs"], **src, **notes})
    if version:
        record["version"] = version
    if study is not None:
        report = verify_study(work, study, case, None)
        require(report.get("archived_source_files") == len(src), "无法核对留存源码")
        record.update(study=study, receipt_sha256=report["receipt_sha256"])
        if args.study_root is not None:
            record["study_root"] = args.study_root
    if not source:
        blender = Path(case["blender"])
        require(sha(blender / "blender") == case["blender_sha256"], "Blender 已变动")
        require(args.script in src and args.script.endswith(".py"), "入口必须是 src 中的 Python 文件")
        outputs = sorted(set(args.output))
        require(all(re.fullmatch(r"(?:scene|neutral)\.blend|render\.png|views/[\w-]+\.png|metrics\.json", k)
                    for k in outputs), "产物仅限场景、主图、单层 views/*.png 或 metrics.json")
        require(args.seconds > 0, "需要正时限")
        record.update(script=args.script, outputs=outputs)
    if args.parent:
        previous, result_hash = parent_record(args.parent)
        require(previous["case"] == record["case"], "父快照属于其他工单")
        record["parent"] = dict(name=args.parent.name, result=result_hash,
                                relative=os.path.relpath(args.parent.resolve(), stage.resolve()))
        record["changed"] = changed(previous["files"], record["files"])
    with staging(stage) as tmp:
        copy_files(args.run / "input", tmp / "input", case["inputs"])
        copy_files(origin, tmp / "input", {**src, **notes})
        require(manifest(tmp / "input") == record["files"] and sources(origin) == src
                and sha(args.run / "case.json") == record["case"], "冻结期间输入变动")
        if study is not None:
            check = verify_study(work, study, case, None)
            require(check["receipt_sha256"] == record["receipt_sha256"] and load_case(args.run) == case,
                    "对照收据或工单已变动")
        else:
            require(handoff_files(work) == notes, "冻结期间交接变动")
        save(tmp / "input.json", record)
        digest = sha(tmp / "input.json")
        (tmp / "input.sha256").write_text(digest)
        if source:
            save(tmp / "result.json", dict(kind="source", input=digest))
    if source:
        return

    log = stage / "run.log"
    result = dict(ok=False, input=digest)
    try:
        with tempfile.TemporaryDirectory(dir=stage) as scratch:
            work = Path(scratch)
            inputs = {**case["inputs"], **src}
            copy_files(stage / "input", work, inputs)
            require(manifest(work) == inputs, "工作副本与冻结输入不一致")
            inspection.local(work, blender, ["run", args.script], log,
                             time.time() + args.seconds, threading.Event(), case["runtime"])
            require(sha(stage / "input.json") == digest and manifest(stage / "input") == record["files"]
                    and sources(work) == src and all(sha(work / k) == v for k, v in case["inputs"].items()),
                    "试渲期间输入被改写")
            with staging(stage / "output") as out:
                for k in outputs:
                    p = work / k
                    require(not p.parent.is_symlink() and p.is_file() and not p.is_symlink()
                            and p.stat().st_size, f"缺失或无效产物 {k}")
                    if p.suffix == ".png":
                        with Image.open(p, formats=["PNG"]) as image:
                            image.load()
                    if k == "metrics.json":
                        read(p)
                copy_files(work, out, outputs)
                result["files"] = manifest(out)
        result["ok"] = True
    except (Exception, KeyboardInterrupt) as exc:
        result["error"] = str(exc) or type(exc).__name__
        raise
    finally:
        result.update(finished=time.time(), log=sha(log) if log.exists() else None)
        save(stage / "result.json", result)


def run(args):
    args.stage = args.stage.absolute()
    require(not args.stage.resolve().is_relative_to(REPO), "快照必须在仓库外")
    if args.operation in ("run", "save"):
        capture(args)
        print(args.stage / "result.json")
        return
    if args.operation == "verify":
        record, _ = verify(args.stage, args.inputs_only, args.parent)
        print("已核验输入" if args.inputs_only else "已核验输入、日志和产物")
        if args.parent:
            print("父快照及源码改动已核验")
        elif "parent" in record:
            link = record["parent"]
            print("父快照未核验，请用 --parent 指定", link.get("relative", link["name"]), link["result"])
        return
    dest = args.destination
    _outside_stages(dest)
    require(not dest.resolve().is_relative_to(REPO) and not dest.resolve().is_relative_to(args.stage.resolve()),
            "请恢复到仓库和快照之外的新目录")
    record, outputs = verify(args.stage, args.inputs_only, args.parent)
    with staging(dest) as tmp:
        files = dict(record["files"])
        copy_files(args.stage / "input", tmp, files)
        copy_files(args.stage / "output", tmp, outputs)
        files.update(outputs)
        require(manifest(tmp) == files, "恢复校验失败")
    print(dest)
