"""仅在本机离线副本上补渲审核视角。正式快照与审核脚本互相隔离。"""
from pathlib import Path
import shutil
import tempfile

from . import inspection
from .casefiles import copy_files, manifest, read, require, save, sha, staging
from .dispatch.package import validate_views
from .isolation import REPO
from .tools.image import read_still

TOOLS = ("tools/blender.sh", "tools/scene.py")


def _digest(path):
    require(path.absolute() == path.resolve() and path.is_file() and path.stat().st_nlink == 1,
            f"缺少独立文件或路径含链接 {path}")
    return sha(path)


def _inputs(version, case, *, live=False):
    names = case.get("review_views")
    require(isinstance(names, list) and validate_views(names) and case.get("review_camera_sha256"),
            "审核视角需要非空名单和核准的机位脚本")
    snapshot = version / "snapshot.json"
    record = {"snapshot": _digest(snapshot), "blender": case["blender_sha256"],
              "views": names.copy()}
    sources = {name: version.parent / "input" / name for name in TOOLS}
    sources["scene.blend"] = version / "snapshot/scene.blend"
    sources["src/views.py"] = version.parent / "inspection-source/views.py"
    files = {name: _digest(path) for name, path in sources.items()}
    if live:
        require(_digest(Path(case["blender"]) / "blender") == record["blender"], "Blender 已变动")
    require(files["scene.blend"] == read(snapshot)["files"]["scene.blend"]
            and files["src/views.py"] == case["review_camera_sha256"]
            and all(files[k] == case["inputs"][k] for k in TOOLS), "审核视角输入已变动")
    return sources, {**record, "inputs": files}


def _exact(folder, names):
    require(folder.absolute() == folder.resolve() and folder.is_dir()
            and {p.name for p in folder.iterdir()} == set(names), f"审核视角目录或清单不符 {folder}")


def _pictures(folder, names):
    _exact(folder, [f"{n}.png" for n in names])
    files = {}
    for name in names:
        path = folder / f"{name}.png"
        files[path.name] = _digest(path)
        read_still(path)
    return files


def _workspace(version, destination):
    if destination is None:
        return version.absolute()
    root = destination.absolute()
    require(root.resolve() == root and root.is_dir() and not root.is_relative_to(REPO)
            and not root.is_relative_to(version.parent.resolve()), "附图副本须在源码仓和工单外的独立目录")
    return root


def verify(version, case, *, destination=None):
    if not case.get("review_views") and "review_camera_sha256" not in case:
        return {}
    root = _workspace(version, destination) / "inspection-views"
    _exact(root, {"views", "views.py", "receipt.json", "run.log"})
    _, record = _inputs(version, case)
    _digest(root / "receipt.json")
    require(_digest(root / "views.py") == case["review_camera_sha256"], "审核视角脚本副本已变动")
    record.update(log=_digest(root / "run.log"), outputs=_pictures(root / "views", record["views"]))
    require(read(root / "receipt.json") == record, "审核视角凭证与原件不符")
    return {n: root / "views" / f"{n}.png" for n in record["views"]}


def build(version, case, deadline, cancel, *, destination=None):
    if not case.get("review_views") and "review_camera_sha256" not in case:
        return {}
    output = _workspace(version, destination)
    root = output / "inspection-views"
    if root.exists() or root.is_symlink():
        return verify(version, case, destination=destination)
    downstream = {"package", "private.json", "1", "2", "probe-1.json", "probe-2.json", "interruption.json"}
    for role in ("visual", "compare"):
        job = version / role
        require(not job.is_symlink() and (not job.exists() or job.is_dir()
                and downstream.isdisjoint(p.name for p in job.iterdir())), "已有审核记录，不能重建丢失的审核视角")
    sources, record = _inputs(version, case, live=True)
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        work, log = Path(scratch) / "work", Path(scratch) / "run.log"
        for key, source in sources.items():
            (work / key).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, work / key)
        require(manifest(work) == record["inputs"], "审核视角副本与输入不符")
        try:
            inspection.local(work, Path(case["blender"]), ["run", "src/views.py"], log,
                             deadline, cancel, case["runtime"])
            require(all(_digest(work / k) == h for k, h in record["inputs"].items())
                    and _inputs(version, case, live=True)[1] == record, "补渲期间输入被改写")
            outputs = _pictures(work / "views", record["views"])
            log_sha = _digest(log)
            with staging(root) as package:
                shutil.copyfile(work / "src/views.py", package / "views.py")
                shutil.copyfile(log, package / "run.log")
                copy_files(work / "views", package / "views", outputs)
                expected = {"views.py": case["review_camera_sha256"], "run.log": log_sha,
                            **{f"views/{k}": h for k, h in outputs.items()}}
                require(manifest(package) == expected, "冻结期间审核视角证据变动")
                save(package / "receipt.json", dict(record, outputs=outputs, log=log_sha))
        except (Exception, KeyboardInterrupt) as exc:
            # 已执行的失败日志单独留存，不能冒充成功包或阻挡下次显式调用。
            if log.is_file() and not log.is_symlink() and log.stat().st_nlink == 1:
                with staging(output / f"inspection-views-failed-{log.parent.name}") as failed:
                    shutil.copyfile(log, failed / "run.log")
                    save(failed / "receipt.json", dict(record, error=str(exc) or type(exc).__name__, log=sha(log)))
            raise
    return {n: root / "views" / f"{n}.png" for n in record["views"]}
