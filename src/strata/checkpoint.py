"""本机试渲。先封存输入，再用临时副本执行，不改变正式版本。"""
from pathlib import Path
import re
import tempfile
import threading
import time

from PIL import Image

from . import inspection
from .casefiles import REPO, copy_files, load_case, manifest, read, require, save, sha, staging


def configure(parser):
    sub = parser.add_subparsers(dest="operation", required=True)
    trial = sub.add_parser("run", help="工单目录、含 src 的工作目录、全新快照目录")
    trial.add_argument("run", type=Path)
    trial.add_argument("work", type=Path)
    trial.add_argument("stage", type=Path)
    trial.add_argument("--script", default="src/build.py")
    trial.add_argument("--output", action="append", required=True)
    trial.add_argument("--note", required=True, help="本轮要验证什么")
    trial.add_argument("--parent", type=Path)
    trial.add_argument("--seconds", type=int, default=900)
    restore = sub.add_parser("restore", help="核验后恢复，已有目录不覆盖")
    restore.add_argument("stage", type=Path)
    restore.add_argument("destination", type=Path)
    restore.add_argument("--inputs-only", action="store_true")


def verify(stage, inputs_only=False):
    record = read(stage / "input.json")
    require(manifest(stage / "input") == record["files"], "阶段输入已变动")
    if not inputs_only or (stage / "result.json").exists():
        result = read(stage / "result.json")
        require(result["input"] == sha(stage / "input.json"), "输入记录已变动")
    if inputs_only:
        return record, {}
    require(result["ok"] and result["log"] == sha(stage / "run.log")
            and manifest(stage / "output") == result["files"]
            and sorted(result["files"]) == record["outputs"], "阶段未完成或产物已变动")
    return record, result["files"]


def sources(work):
    src = {"src/" + k: v for k, v in manifest(work / "src").items()
           if "__pycache__" not in Path(k).parts}
    require(all(Path(k).suffix in (".py", ".json") and
                not any(s.startswith(".") for s in Path(k).parts) for k in src), "仅收录源码和 JSON")
    return src


def capture(args):
    case = load_case(args.run)
    blender = Path(case["blender"])
    require(sha(blender / "blender") == case["blender_sha256"], "Blender 已变动")
    src = sources(args.work)
    require(args.script in src and args.script.endswith(".py"), "入口必须是 src 中的 Python 文件")
    outputs = sorted(set(args.output))
    require(all(re.fullmatch(r"(?:scene|neutral)\.blend|render\.png|views/[\w-]+\.png|metrics\.json", k)
                for k in outputs), "产物仅限场景、主图、单层 views/*.png 或 metrics.json")
    require(args.note.strip() and args.seconds > 0, "需要试验目的和正时限")
    stage = args.stage
    require(not any(stage.resolve().is_relative_to(p.resolve()) for p in (args.work, args.run)),
            "快照请放在工单和工作目录外")
    record = dict(case=sha(args.run / "case.json"), blender=case["blender_sha256"],
                  script=args.script, note=args.note, outputs=outputs, started=time.time(),
                  files={**case["inputs"], **src})
    if args.parent:
        previous, _ = verify(args.parent)
        require(previous["case"] == record["case"], "父快照属于其他工单")
        record["parent"] = dict(name=args.parent.name, result=sha(args.parent / "result.json"))
        old = previous["files"]
        record["changed"] = sorted(k for k in old.keys() | src.keys()
                                   if k.startswith("src/") and old.get(k) != src.get(k))
    with staging(stage) as tmp:
        copy_files(args.run / "input", tmp / "input", case["inputs"])
        copy_files(args.work, tmp / "input", src)
        require(manifest(tmp / "input") == record["files"], "冻结期间输入变动")
        save(tmp / "input.json", record)

    log = stage / "run.log"
    result = dict(ok=False, input=sha(stage / "input.json"))
    try:
        with tempfile.TemporaryDirectory(dir=stage) as scratch:
            work = Path(scratch)
            copy_files(stage / "input", work, record["files"])
            require(manifest(work) == record["files"], "工作副本与冻结输入不一致")
            inspection.local(work, blender, ["run", args.script], log,
                             time.time() + args.seconds, threading.Event(), case["runtime"])
            require(manifest(stage / "input") == record["files"] and sources(work) == src,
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
    if args.operation == "run":
        capture(args)
        print(args.stage / "result.json")
        return
    dest = args.destination
    require(not dest.resolve().is_relative_to(REPO) and not dest.resolve().is_relative_to(args.stage.resolve()),
            "请恢复到仓库和快照之外的新目录")
    record, outputs = verify(args.stage, args.inputs_only)
    with staging(dest) as tmp:
        files = dict(record["files"])
        copy_files(args.stage / "input", tmp, files)
        copy_files(args.stage / "output", tmp, outputs)
        files.update(outputs)
        require(manifest(tmp) == files, "恢复校验失败")
    print(dest)
