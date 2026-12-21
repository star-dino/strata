"""在没有 CLI 登录和外网的独立副本里复渲、求值、从零重建。"""
import fcntl
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

from . import isolation
from .casefiles import copy_files, engineering_copies, manifest, read, require, save, sha, staging
from .dispatch.package import verify_reference
from .tools.image import compare, read_still

CHECKS = ("geometry.json", "proof.png", "rebuilt.png", "comparison.json")


def local(work, blender, args, log, deadline, cancel, config):
    require(not cancel.is_set() and time.time() < deadline, "工程取证已停止")
    argv = isolation.command(work, "engineering", blender, ["bash", "tools/blender.sh", *args],
                             config, login=False)
    with log.open("xb") as stream:
        process = subprocess.Popen(argv, cwd="/", stdin=subprocess.DEVNULL, stdout=stream,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            while process.poll() is None:
                if cancel.wait(0.1) or time.time() >= deadline:
                    raise ValueError(f"工程取证中断或已超时 {log}")
            require(process.returncode == 0, f"独立工程检查失败 {log}")
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)
                with isolation.lock_path(config).open("rb") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        reason = "超时" if time.time() >= deadline else "中断"
                        raise ValueError(f"工程取证{reason}，共享 GPU 锁正忙，不能确认持有者。见 {log}") from exc


def metrics(work, size):
    delivered = read_still(work / "render.png", tuple(size))
    return {name: compare(delivered, read_still(work / name, tuple(size)))
            for name in ("proof.png", "rebuilt.png")}


def inputs(case, version):
    # 不向工程审提供视觉审的指令、意见和任何调度日志。
    selected = {name: digest for name, digest in case["inputs"].items()
                if name.startswith(("tools/", "assets/"))}
    return {**selected, **read(version / "snapshot.json")["files"]}


def build_package(version, case, deadline, cancel, *, destination=None):
    job = destination or version / "engineering"
    package = job / "package"
    if package.exists():
        return verify_package(version, case, destination=destination)
    require(not (job / "1").exists(), "已派发的工程包丢失")
    blender = Path(case["blender"])
    require(sha(blender / "blender") == case["blender_sha256"], "Blender 已变动")
    checks = job / "checks"
    checks.mkdir(exist_ok=True)
    # 失败时保留每步日志。新调用不会覆盖上次的错误证据。
    attempt = checks / str(len(list(checks.iterdir())) + 1)
    attempt.mkdir()
    files = inputs(case, version)
    with staging(package) as work:
        copy_files(version.parent / "input", work, [s for s in files if s.startswith(("tools/", "assets/"))])
        copy_files(version / "snapshot", work, read(version / "snapshot.json")["files"])
        require(manifest(work) == files, "工程副本文件不一致")
        for label, args in (
            ("geometry", ["check", "scene.blend", "--json", "geometry.json", "--self-intersections", "bvh"]),
            ("render", ["render", "scene.blend", "proof.png"]),
        ):
            local(work, blender, args, attempt / f"{label}.log", deadline, cancel, case["runtime"])
        scratch = attempt / "rebuild"
        copy_files(work, scratch, [s for s in files if s.startswith(("src/", "assets/", "tools/"))])
        local(scratch, blender, ["run", "src/build.py"], attempt / "build.log", deadline, cancel, case["runtime"])
        require(not (scratch / "scene.blend").is_symlink() and (scratch / "scene.blend").is_file(),
                "重建未交付独立场景")
        isolation.fingerprint(scratch)
        local(scratch, blender, ["render", "scene.blend", "rebuilt.png"],
              attempt / "rebuilt.log", deadline, cancel, case["runtime"])
        sha(scratch / "rebuilt.png")
        copy_files(scratch, work, ["rebuilt.png"])
        save(work / "comparison.json", metrics(work, case["size"]))
        # 仅在工程检查全部完成后加图，纯复现与干净重建不接触任何参考。
        if destination is None and (copies := engineering_copies(case)):
            (work / "ref").mkdir()
            for name, ref in copies.items():
                target = work / ref["file"]
                shutil.copy2(version.parent / name, target)
                verify_reference(target, ref)
        save(attempt / "completed.json", {"package": manifest(work),
             "logs": {p.name: sha(p) for p in attempt.glob("*.log")},
             "rebuilt_scene": sha(scratch / "scene.blend")})
    return verify_package(version, case, destination=destination)


def verify_package(version, case, *, destination=None):
    job = destination or version / "engineering"
    work = job / "package"
    attempts = sorted((job / "checks").glob("*/completed.json"), key=lambda p: int(p.parent.name))
    require(attempts, "缺少工程检查记录")
    # 先前在原子发布前中断的暂存结果不属于本包。
    attempt = attempts[-1].parent
    receipt = read(attempts[-1])
    require(receipt["logs"] == {f"{k}.log": sha(attempt / f"{k}.log")
                               for k in ("geometry", "render", "build", "rebuilt")}, "工程日志不一致")
    require(receipt["rebuilt_scene"] == sha(attempt / "rebuild/scene.blend"), "重建场景有变化")
    expected = {**inputs(case, version), **{name: sha(work / name) for name in CHECKS}}
    if destination is None:
        for ref in engineering_copies(case).values():
            verify_reference(work / ref["file"], ref)
            expected[ref["file"]] = ref["sha256"]
    require(expected == receipt["package"], "工程包摘要不一致")
    require(manifest(work) == expected, "工程审输入变动")
    require(sha(attempt / "rebuild/rebuilt.png") == expected["rebuilt.png"], "重建原图不一致")
    geometry = read(work / "geometry.json")
    require(geometry.get("mode") == "VIEWPORT" and geometry.get("objects"), "几何未有效求值")
    require(read(work / "comparison.json") == metrics(work, case["size"]), "复渲证据不符")
    return expected
