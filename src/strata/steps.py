"""离线试验。执行显式选择的 Python 脚本，在另一份副本验收，按摘要交接。"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from . import base, isolation, layerfs
from .files import copy_files, manifest, read, require, save, sha, staging

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*")
LOGS = ("run.stdout", "run.stderr", "check.stdout", "check.stderr")
FILE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*[.](?:json|md|txt|py)")


def configure(parser, *, standalone=True):
    parser.add_argument("source", type=Path, help="含 run.py 和 check.py 的目录")
    parser.add_argument("run", type=Path, help="仓外全新目录")
    parser.add_argument("--file", action="append", default=[], help="附加输入文件名")
    parser.add_argument("--output", action="append", required=True, help="预期输出文件名")
    if standalone:
        parser.add_argument("--from-envelope", nargs=3, action="append", default=[],
                            metavar=("SLOT", "RUN", "SHA256"))
    parser.add_argument("--layerfs", type=Path, required=True)


def event(run, kind, **values):
    data = dict(event=kind, host_ns=time.time_ns(), **values)
    with (run / "step.events.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(data, allow_nan=False) + "\n")
        log.flush()
        os.fsync(log.fileno())


def environment(binary):
    # 全量保留旧基座指纹。另记此次标准库脚本所用的代码和二进制。
    # 独立 step 入口只加载本步骤需要的 Python 模块。另显式登记子进程与入口。
    names = {"strata", "src/cli.py", "src/strata/sandbox.sh",
             "src/strata/layerfs-worker.sh", "src/strata/layerfs_worker.py"}
    for key, module in tuple(sys.modules.items()):
        if key == "strata" or key.startswith("strata."):
            source = getattr(module, "__file__", None)
            if source:
                names.add(Path(source).resolve().relative_to(isolation.REPO).as_posix())
    require(names <= set(base.RUNTIME), "执行路径有未纳入基座清单的代码")
    files = base.checksums(isolation.REPO, sorted(names))
    release = layerfs.release(binary)
    return {"base_sha256": base.identity(), "step_files": files,
            "step_sha256": isolation.digest_files(files),
            "python": sha(Path(sys.executable).resolve()), "uv": sha(isolation.binary("uv")),
            "layerfs": {k: v for k, v in release.items() if k != "binary"}}


def checked_copy(src, dest, files):
    copy_files(src, dest, files)
    require(manifest(dest) == files, "复制期间输入变化")


def parent(folder, expected):
    path = folder / "envelope.json"
    require(sha(path) == expected, "交接摘要不符")
    data = read(path)
    require(sha(path) == expected and data.get("format") == "script-1"
            and data["audience"] == "offline_script" and data["gate"] == "pass", "不可接续")
    files = data["files"]
    require(files and all(FILE.fullmatch(k) for k in files), "无效交接文件名")
    require(manifest(folder / "delivery") == files, "交接内容被改动")
    request = folder / "request.json"
    require(sha(request) == data["request_sha256"] and sha(folder / "step.events.jsonl") == data["events_sha256"]
            and manifest(folder / "history/steps") == data["history"]
            and {name: sha(folder / name) for name in LOGS} == data["logs"], "来源凭据已变化")
    require(manifest(folder / "frozen") == read(request)["inputs"], "冻结输入已变化")
    return files


def _events(folder):
    path = folder / "step.events.jsonl"
    digest = sha(path)
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    require(rows and sha(path) == digest and all(
        isinstance(r, dict) and type(r.get("host_ns")) is int and r["host_ns"] > 0 for r in rows
    ), "脚本事件无效")
    require(all(a["host_ns"] <= b["host_ns"] for a, b in zip(rows, rows[1:])), "脚本事件时间倒退")
    sequence = ["attempt.started", "run.started", "run.finished",
                "check.started", "check.finished", "attempt.checked"]
    kinds = [r.get("event") for r in rows]
    if kinds[-1] == "attempt.failed":
        require(len(kinds) >= 2 and kinds[:-1] == sequence[:len(kinds) - 1]
                and isinstance(rows[-1].get("error_type"), str) and rows[-1]["error_type"],
                "脚本失败事件不完整")
    else:
        require(kinds == sequence, "脚本事件未闭合或顺序错误")
    for i, row in enumerate(rows):
        if row["event"] in ("run.finished", "check.finished"):
            require(type(row.get("exit_code")) is int and
                    (row["exit_code"] == 0 or kinds[i + 1] == "attempt.failed"), "脚本退出码与后续事件冲突")
    return dict(zip(kinds, rows)), digest


def _inputs(folder, request, parents):
    frozen = manifest(folder / "frozen")
    require(request["inputs"] == frozen and request["parents"] == parents, "冻结输入或上游摘要不符")
    inherited = {slot: {} for slot in parents}
    for name, digest in frozen.items():
        if FILE.fullmatch(name):
            continue
        parts = name.split("/")
        require(len(parts) == 3 and parts[0] == "inputs" and parts[1] in parents
                and FILE.fullmatch(parts[2]), "无效的脚本输入位置")
        inherited[parts[1]][parts[2]] = digest
    require({"run.py", "check.py"} <= frozen.keys() and all(inherited.values()), "缺少脚本或上游材料")
    outputs = request["outputs"]
    require(outputs and all(FILE.fullmatch(k) and k not in frozen for k in outputs)
            and outputs == sorted(set(outputs)), "无效脚本输出名单")
    env = request["environment"]
    require(isolation.digest_files(env["step_files"]) == env["step_sha256"], "脚本执行代码摘要不符")
    return inherited


def _script_evidence(folder, events, request, files):
    # 收据只依赖冻结输入、事件、历史快照与交付，不要求保留临时工作副本。
    history = folder / "history"
    require(not history.is_symlink(), "历史目录不能是链接")
    steps = history / "steps"
    snapshots = manifest(steps) if steps.exists() or steps.is_symlink() else {}
    names = ["000000.json", "000001.json"]
    require(sorted(snapshots) == names[:len(snapshots)]
            and (not snapshots or request)
            and ("run.started" not in events or snapshots)
            and (len(snapshots) < 2 or "run.finished" in events)
            and ("check.started" not in events or len(snapshots) == 2), "脚本历史步骤不符")
    frozen = request["inputs"] if request else {}
    inputs = {"run": {k: v for k, v in frozen.items() if k != "check.py"},
              "check": {k: v for k, v in frozen.items() if k != "run.py"}}
    for i, name in enumerate(sorted(snapshots)):
        row = read(steps / name)
        require(row["step"] == i and row["kind"] == ("seed", "script")[i], "脚本历史顺序不符")
        if i == 0:
            require(row["files"] == inputs["run"], "脚本历史起点不符")
        elif "check.started" in events:
            outputs = {k: v for k, v in row["files"].items() if k in request["outputs"]}
            require(sorted(outputs) == request["outputs"] and row["files"] == {**inputs["run"], **outputs}
                    and (not files or files == outputs), "脚本历史与输出不符")
            inputs["check"].update(outputs)
    logs = {name: sha(folder / name) for name in LOGS
            if (folder / name).exists() or (folder / name).is_symlink()}
    for label in ("run", "check"):
        started = events.get(label + ".started")
        finished = events.get(label + ".finished")
        present = {name for name in logs if name.startswith(label + ".")}
        require((started or not present) and (not finished or len(present) == 2), "脚本日志与事件不符")
        if started:
            digest = isolation.digest_files(inputs[label])
            require(started["input_sha256"] == digest, "脚本启动清单不符")
            if files:
                marker = ("STRATA_ISOLATED " + digest).encode()
                require(marker in (folder / (label + ".stderr")).read_bytes().splitlines(), "隔离标识不符")
    return snapshots, logs


def receipt(folder, parents):
    """只读复核一次已闭合的脚本尝试。失败无信封，保留现存凭据摘要供后续比对。"""
    folder = Path(folder).absolute()
    require(folder.resolve() == folder and isinstance(parents, dict)
            and all(NAME.fullmatch(k) and re.fullmatch("[0-9a-f]{64}", v)
                    for k, v in parents.items()), "脚本目录或上游声明无效")
    events, digest = _events(folder)
    ok = "attempt.failed" not in events
    envelope = folder / "envelope.json"
    artifact, files = None, {}
    if ok:
        artifact = sha(envelope)
        files = parent(folder, artifact)
        require(read(envelope)["parents"] == parents, "交接信封与上游声明不符")
    else:
        require(not envelope.exists() and not envelope.is_symlink(), "失败的脚本尝试不应带有信封")
    path = folder / "request.json"
    request, request_sha, inherited = None, None, {}
    if path.exists() or path.is_symlink():
        request_sha = sha(path)
        request = read(path)
        inherited = _inputs(folder, request, parents)
        require(sha(path) == request_sha, "复核期间请求已变化")
        require(not ok or sorted(files) == request["outputs"], "脚本输出名单不符")
    else:
        require(not ok and "run.started" not in events, "缺少脚本请求")
    snapshots, logs = _script_evidence(folder, events, request, files)
    start = events["attempt.started"]["host_ns"]
    end = events["attempt.checked" if ok else "attempt.failed"]["host_ns"]
    attempt = dict(ok=ok, state="passed" if ok else "failed", started_at=start / 1e9,
                   finished_at=end / 1e9, elapsed_seconds=(end - start) / 1e9, events_sha256=digest,
                   run_exit_code=events.get("run.finished", {}).get("exit_code"),
                   check_exit_code=events.get("check.finished", {}).get("exit_code"),
                   error_type=events.get("attempt.failed", {}).get("error_type"),
                   request_sha256=request_sha, history=snapshots, logs=logs)
    return dict(artifact=artifact, files=files, inputs=parents, input_files=inherited,
                environment=request["environment"] if request else None, attempts=[attempt])


def prepare(args, frozen):
    src = args.source.resolve()
    selected = ["run.py", "check.py", *args.file]
    outputs = sorted(args.output)
    require(all(FILE.fullmatch(k) for k in selected + outputs)
            and len(set(selected + outputs)) == len(selected + outputs), "文件名无效、重复或与输入冲突")
    require(all(NAME.fullmatch(slot) for slot, _, _ in args.from_envelope), "无效输入位置")
    files = {name: sha(src / name) for name in selected}
    parents = {}
    with staging(frozen) as temp:
        checked_copy(src, temp, files)
        for slot, folder, expected in args.from_envelope:
            require(slot not in parents, "重复的上游位置")
            source = Path(folder).resolve()
            inherited = parent(source, expected)
            checked_copy(source / "delivery", temp / "inputs" / slot, inherited)
            parents[slot] = expected
    return dict(inputs=manifest(frozen), parents=parents, outputs=outputs,
                environment=environment(args.layerfs))


def execute(run, label, work, files):
    require(manifest(work) == files, "启动前工作副本发生改变")
    marker = "STRATA_ISOLATED " + isolation.digest_files(files)
    command = isolation.command(work, "script", None,
        ["uv", "run", "--no-project", "python", "-I", "-B", label + ".py"],
        login=False, expected_marker=marker)
    event(run, label + ".started", input_sha256=isolation.digest_files(files))
    with (run / (label + ".stdout")).open("xb") as out, (run / (label + ".stderr")).open("xb") as err:
        proc = subprocess.run(command, cwd="/", stdin=subprocess.DEVNULL,
                              stdout=out, stderr=err, timeout=60)
    event(run, label + ".finished", exit_code=proc.returncode)
    require(marker.encode() in (run / (label + ".stderr")).read_bytes().splitlines(), "隔离标识不符")
    return proc.returncode


def perform(args, run):
    frozen = run / "frozen"
    request = prepare(args, frozen)
    save(run / "request.json", request)
    work = run / "work"
    inputs = {k: v for k, v in request["inputs"].items() if k != "check.py"}
    checked_copy(frozen, work, inputs)
    history = run / "history"
    config = layerfs.release(args.layerfs)
    require(request["environment"] == environment(args.layerfs), "启动前执行环境变化")
    with layerfs.capture(history, config, work) as recorder:
        code = execute(run, "run", work, inputs)
        recorder.record("script")
        require(code == 0, "执行脚本失败")
        require(set(recorder.writer.files) == set(inputs) | set(request["outputs"]), "缺少输出或多出文件")
        outputs = {k: recorder.writer.files[k] for k in request["outputs"]}
        require(manifest(work) == {**inputs, **outputs}, "输入遭改动或存在额外输出")

    # 校验程序来自冻结包，执行者不能自行替换。校验的输出副本不能回写交付。
    check = run / "check"
    check_files = {k: v for k, v in request["inputs"].items() if k != "run.py"}
    checked_copy(frozen, check, check_files)
    copy_files(work, check, outputs)
    require(execute(run, "check", check, {**check_files, **outputs}) == 0, "检查脚本未通过")
    require(manifest(check) == {**check_files, **outputs}, "检查程序改动了材料")
    require(request["environment"] == environment(args.layerfs), "执行期间环境变化")
    require(manifest(frozen) == request["inputs"] and read(run / "request.json") == request,
            "执行期间冻结条件变化")
    with staging(run / "delivery") as dest:
        checked_copy(work, dest, outputs)
    return dict(format="script-1", audience="offline_script", gate="pass", files=outputs,
                parents=request["parents"], request_sha256=sha(run / "request.json"),
                history=manifest(history / "steps"),
                logs={name: sha(run / name) for name in LOGS})


def run(args):
    folder = args.run.absolute()
    require(folder.resolve() == folder and not folder.is_relative_to(isolation.REPO)
            and not folder.is_relative_to(args.source.resolve()), "运行目录需要独立于项目与仓库")
    folder.mkdir(mode=0o700, parents=True)
    event(folder, "attempt.started")
    try:
        data = perform(args, folder)
        event(folder, "attempt.checked")
        data["events_sha256"] = sha(folder / "step.events.jsonl")
        save(folder / "envelope.json", data)
    except BaseException as error:
        event(folder, "attempt.failed", error_type=type(error).__name__)
        raise
    return sha(folder / "envelope.json")
