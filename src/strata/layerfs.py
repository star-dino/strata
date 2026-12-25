"""可选的作者历史。原生工作树始终是交付和独立快照的来源。"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

from . import isolation
from .files import manifest, read, require, save, sha, staging, copy_files
from .layerfs_worker import PROJECT


def release(binary):
    cli = Path(binary).resolve()
    daemon = cli.parent.parent / "bundle/linux-x86_64/layerfs-daemon"
    require(cli.name == "layerfs" and cli.parent.name == "bin" and
            all(os.access(p, os.X_OK) for p in (cli, daemon)), "需要完整的 LayerFS Linux x64 安装目录")
    return {"binary": str(cli), "cli_sha256": sha(cli), "daemon_sha256": sha(daemon)}


@contextmanager
def worker(folder, config, *, new=False):
    require(release(config["binary"]) == config, "LayerFS 构建已变动")
    storage = folder / "store"
    if new:
        storage.mkdir(mode=0o700)
        os.chown(storage, 65534, 65534)
    require(storage.is_dir() and storage.resolve() == storage and storage.stat().st_uid == 65534,
            "LayerFS 存储目录异常")
    cmd = ["setpriv", "--pdeathsig", "KILL", *isolation.NAMESPACE, "--net", "bash",
           isolation.ROOT / "layerfs-worker.sh", config["binary"], storage, sys.base_prefix]
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "STRATA_HOST_MNT": os.readlink("/proc/self/ns/mnt")}
    host, child = socket.socketpair()
    with host, child, (folder / "worker.log").open("ab") as log:
        proc = subprocess.Popen(cmd, cwd="/", env=env, stdin=child, stdout=child, stderr=log)
        child.close()
        host.settimeout(75)
        reader = host.makefile("rb")

        def send(op, *, sources=(), **values):
            host.sendall((json.dumps({"op": op, **values}) + "\n").encode())
            for root, name, size in sources:
                with _source(root, name) as f:
                    if size:
                        require(host.sendfile(f, count=size) == size, "LayerFS 传输中断")
            line = reader.readline()
            require(line, f"LayerFS 工作进程退出，见 {folder / 'worker.log'}")
            response = json.loads(line)
            require("failure" not in response, f"LayerFS {response.get('failure')}")
            return response

        try:
            yield send
            host.shutdown(socket.SHUT_WR)
            require(proc.wait(timeout=10) == 0, "LayerFS 工作进程异常退出")
        finally:
            reader.close()
            host.close()
            if proc.poll() is None:
                try:
                    proc.wait(timeout=5)  # EOF lets the worker unmount on failure.
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


@contextmanager
def _source(work, name):
    # A background writer may replace a directory after the scan.
    parts = Path(name).parts
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    directory = os.open(work, flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "历史文件类型已改变")
            yield stream
    finally:
        os.close(directory)


def _digest(work, name):
    with _source(work, name) as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def scan(work):
    """只跟踪创作文件，排除只读输入、隐藏文件、缓存和运行日志。"""
    files = {}
    for directory, dirs, names in os.walk(work, onerror=_raise):
        here = Path(directory)
        dirs[:] = [n for n in dirs if not n.startswith(".") and n != "__pycache__"
                   and not (here == work and n in {"ref", "assets", "tools"})]
        for name in dirs + names:
            require(not (here / name).is_symlink(), "历史工作区不接受符号链接")
        for name in names:
            p = here / name
            if not name.startswith(".") and p.suffix.lower() in {
                    ".py", ".json", ".md", ".txt", ".blend", ".png", ".jpg", ".jpeg", ".exr"}:
                s = p.stat()
                require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, f"历史文件无效 {p}")
                files[p.relative_to(work).as_posix()] = (s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    return files


def _raise(error):
    raise error


class Writer:
    def __init__(self, send, work):
        self.send = send
        self.work = work
        self.stats = {}
        self.files = {}
        self.last_commit = None

    def commit(self, note):
        current = scan(self.work)
        # Two same-size writes can share both mtime and ctime on Linux.
        files = {n: _digest(self.work, n) for n in current}
        deleted = sorted(self.files.keys() - files.keys())
        writes = [(n, current[n][1], h) for n, h in files.items() if self.files.get(n) != h]
        # The first step establishes the backend revision, even for an empty tree.
        if self.last_commit is not None and not writes and not deleted:
            result = {"commit": self.last_commit, "unchanged": True}
        else:
            result = self.send("commit", note=note, writes=writes, deleted=deleted, expected=self.last_commit,
                               sources=[(self.work, n, length) for n, length, _ in writes])
        require(scan(self.work) == current, "提交期间发生并发写入，停止派发")
        require(result.get("commit") and bool(result.get("unchanged")) == (files == self.files),
                "LayerFS 提交与本地变更不一致")
        self.stats, self.files, self.last_commit = current, files, result["commit"]
        return {"commit": result["commit"], "unchanged": bool(result.get("unchanged")),
                "files": files}


MUTATIONS = {"command_execution", "file_change"}


class Recorder:
    """按官方完成事件记账。前置钩子负责排队，不能自行宣布提交成功。"""
    def __init__(self, path, send, work):
        self.path = path
        self.writer = Writer(send, work)
        self.buffer = bytearray()
        self.line = 0
        self.active = set()
        self.steps = 0
        self.busy = path / "gate/busy"
        self.record("seed")

    def record(self, kind, item=None):
        row = {"step": self.steps, "line": self.line, "kind": kind, "time": time.time()}
        if item:
            row.update(item=item["id"], status=item.get("status"), exit_code=item.get("exit_code"))
        row.update(self.writer.commit(f"step {self.steps} {kind}"))
        save(self.path / "steps" / f"{self.steps:06}.json", row)
        self.steps += 1

    def feed(self, data):
        self.buffer.extend(data)
        while (end := self.buffer.find(b"\n")) != -1:
            event = json.loads(self.buffer[:end])
            del self.buffer[:end + 1]
            self.line += 1
            item = event.get("item", {})
            kind = item.get("type")
            if kind not in MUTATIONS:
                continue
            key = item["id"]
            if event["type"] == "item.started":
                require(not self.active, "写入命令重叠，拒绝合并计入同一版本")
                self.active.add(key)
            elif event["type"] == "item.completed":
                require(self.active == {key} and self.busy.is_file(), "工具调用与历史写入锁不一致")
                self.record(kind, item)
                self.active.remove(key)
                self.busy.unlink()

    def finish(self):
        require(not self.buffer and not self.active and not self.busy.exists(), "仍有未确认的工具调用")
        require(scan(self.writer.work) == self.writer.stats, "发现没有对应完成事件的修改")
        require({n: _digest(self.writer.work, n) for n in self.writer.files} == self.writer.files,
                "最终工作树与历史不符")


@contextmanager
def capture(path, config, work):
    path.mkdir(mode=0o700)
    (path / "gate").mkdir(mode=0o700)
    (path / "steps").mkdir(mode=0o700)
    save(path / "release.json", config)
    with (path / "release.json").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with worker(path, config, new=True) as send:
            send("open", new=True, branch="writer")
            recorder = Recorder(path, send, work)
            yield recorder
            recorder.finish()
            send("close")


def _index(path, attempt, receipt):
    steps = sorted((path / "steps").glob("*.json"))
    require(steps and steps[0].name == "000000.json" and read(steps[0])["kind"] == "seed", "历史起点缺失")
    calls = []
    index = 0
    with (attempt / "run.events.jsonl").open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            event = json.loads(raw)
            item = event.get("item", {})
            kind = item.get("type")
            if event.get("type") != "item.completed" or kind in ("agent_message", "error", "reasoning"):
                continue
            if kind in MUTATIONS:
                index += 1
                require(index < len(steps), "工具完成事件缺少历史记录")
                step = read(steps[index])
                require(steps[index].name == f"{index:06}.json" and
                        (index, line, kind, item["id"], item.get("status"), item.get("exit_code")) ==
                        (step["step"], step["line"], step["kind"], step["item"], step["status"],
                         step["exit_code"]), "历史与事件不符")
            calls.append({"line": line, "item": item.get("id"), "kind": kind, "step": index})
    require(index + 1 == len(steps), "多余的历史版本")
    files = manifest(path / "steps")
    require(len(files) == len(steps), "历史步骤含多余文件")
    return {"thread": receipt["thread_id"], "author": receipt["sha256"], "steps": files, "tools": calls}


def seal(path, attempt, receipt):
    require(not receipt["launch_error"], receipt["launch_error"])
    save(path / "index.json", _index(path, attempt, receipt))


def verify(path, attempt, receipt, config):
    require(read(path / "release.json") == config, "LayerFS 配置不符")
    index = read(path / "index.json")
    require(index == _index(path, attempt, receipt), "作者历史摘要不符")
    return {"sha256": sha(path / "index.json"), "files": read(path / "steps" / max(index["steps"]))["files"]}


def confirmed_files(history, attempt, receipt, config):
    """只读核对中断前已完成的步骤，不给残缺尝试补写封签。"""
    seal_path = history / "index.json"
    if seal_path.exists() or seal_path.is_symlink():
        return verify(history, attempt, receipt, config)["files"]
    require(read(history / "release.json") == config, "LayerFS 配置不符")
    index = _index(history, attempt, receipt)
    return read(history / "steps" / max(index["steps"]))["files"]


def configure(parser):
    sub = parser.add_subparsers(dest="action", required=True)
    for name, help_text in (("list", "列出工具调用版本"), ("verify", "逐版导出核验已封存的作者历史"),
                            ("restore", "恢复到新目录"),
                            ("fork", "从某一步开分支"), ("save", "将工作副本存回实验分支"),
                            ("merge", "合并到全新分支")):
        action = sub.add_parser(name, help=help_text)
        action.add_argument("history", type=Path, help="作者 history-N 目录")
        if name == "list":
            action.add_argument("--changes-only", action="store_true", help="跳过起点和内容未变的步骤，保留原步骤号")
        if name in {"verify", "restore"}:
            action.add_argument("--layerfs", type=Path, help="另一安装路径，两个二进制摘要须与原记录相同")
        if name == "verify":
            action.add_argument("--attempt", type=Path, help="一并核对指定尝试的收据和官方事件")
        if name == "restore":
            selection = action.add_mutually_exclusive_group(required=True)
            selection.add_argument("--step", type=int)
            selection.add_argument("--branch")
            action.add_argument("destination", type=Path)
            action.add_argument("--path", action="append", help="只恢复指定相对文件，可重复")
        if name == "fork":
            action.add_argument("step", type=int)
            action.add_argument("branch")
        if name == "save":
            action.add_argument("branch")
            action.add_argument("work", type=Path)
            action.add_argument("--expected", required=True, help="工作副本对应的完整提交号")
            action.add_argument("--allow-delete", action="store_true", help="允许删除分支上缺失的文件")
        if name == "merge":
            action.add_argument("left")
            action.add_argument("right")
            action.add_argument("branch", help="新分支名")


def branch(name):
    require(name not in ("main", "writer") and re.fullmatch("[a-z][a-z0-9-]{0,47}", name),
            "请用小写字母开头的分支名，保留 main 和 writer")
    return name


@contextmanager
def exported(send, folder, commit, name, *, path=None):
    require(re.fullmatch("[0-9a-f]{32,128}", commit), "提交号不合法")
    with tempfile.TemporaryDirectory(dir=folder / "store") as temp:
        temp = Path(temp)
        os.chown(temp, 65534, 65534)
        result = send("admin", args=["project", "export", PROJECT,
                      f"/run/lock/storage/{temp.name}/files", "--branch", name, "--at", commit,
                      "--detail", *(["--path", "/" + path] if path else [])])
        require(result["commit"] == commit, "导出提交号不符")
        yield temp / "files"


def _boundaries(index):
    """无原始流时仍核对封签的结构、工具顺序及每步对应的写入事件。"""
    from .dispatch.runner import FILES
    require(isinstance(index, dict) and set(index) == {"thread", "author", "steps", "tools"}
            and isinstance(index["thread"], str) and index["thread"].strip()
            and isinstance(index["author"], dict) and set(index["author"]) == set(FILES)
            and all(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h) for h in index["author"].values())
            and isinstance(index["tools"], list), "作者历史封签格式不符")
    boundaries = [(0, "seed", None)]
    line = 0
    for tool in index["tools"]:
        require(isinstance(tool, dict) and set(tool) == {"line", "item", "kind", "step"}
                and type(tool["line"]) is int and tool["line"] > line and type(tool["step"]) is int
                and all(isinstance(tool[k], str) and tool[k] for k in ("kind", "item")), "工具索引格式不符")
        line = tool["line"]
        if tool["kind"] in MUTATIONS:
            boundaries.append((line, tool["kind"], tool["item"]))
        require(tool["step"] == len(boundaries) - 1, "工具与步骤序号不符")
    require(len(boundaries) == len(index["steps"]), "工具与历史步骤数不符")
    return boundaries


def _verify_store(send, folder, steps, boundaries):
    revisions = {}
    count = 0
    for i, name in enumerate(sorted(steps)):
        row = read(folder / "steps" / name)
        require(name == f"{i:06}.json" and isinstance(row, dict)
                and type(row["step"]) is int and row["step"] == i and type(row["line"]) is int
                and (row["line"], row["kind"], row.get("item")) == boundaries[i]
                and isinstance(row["files"], dict), f"历史步骤与工具索引不符，步骤 {i}")
        commit, files = row["commit"], row["files"]
        digest = isolation.digest_files(files)
        if commit in revisions:
            require(revisions[commit] == digest, f"同一提交的文件清单不符，步骤 {i}")
            continue
        with exported(send, folder, commit, "writer") as source:
            require(manifest(source) == files, f"恢复内容与快照摘要不一致，步骤 {i}")
        revisions[commit] = digest
        count += len(files)
    head = send("admin", args=["branch", "get", PROJECT, "writer"])["commit"]
    require(head == commit, "作者分支末版与最后一步不符")
    return {"steps": len(steps), "commits": len(revisions), "files": count}


def _admin(args, send, folder, step, *, sealed):
    def command(*args):
        return send("admin", args=list(args))

    if args.action == "fork":
        return command("branch", "fork", PROJECT, branch(args.branch), "writer", "--at", step["commit"])
    if args.action == "merge":
        return command("branch", "merge", PROJECT, branch(args.left), branch(args.right),
                       "--into", branch(args.branch))
    if args.action == "save":
        name = branch(args.branch)
        work = args.work.resolve(strict=True)
        require(work.is_dir() and not work.is_relative_to(folder) and not folder.is_relative_to(work)
                and not work.is_relative_to(isolation.REPO), "分支工作副本须位于源码和历史目录外")
        require(command("branch", "get", PROJECT, name)["commit"] == args.expected, "分支已经前移")
        writer = Writer(send, work)
        with exported(send, folder, args.expected, name) as previous:
            writer.files = manifest(previous)
            writer.last_commit = args.expected
        current = scan(work)
        require(current, "拒绝以空目录替换分支")
        require(args.allow_delete or writer.files.keys() <= current.keys(),
                "分支工作副本缺少文件，请使用完整副本，确认要删除时加 --allow-delete")
        send("open", new=False, branch=name)
        result = writer.commit("save " + name)
        send("close")
        return {"branch": name, "commit": result["commit"]}
    commit = step["commit"] if step else command("branch", "get", PROJECT, branch(args.branch))["commit"]
    dest = args.destination.absolute()
    require(not dest.resolve().is_relative_to(isolation.REPO) and not dest.resolve().is_relative_to(folder),
            "恢复目录须在源码和历史目录外")
    if sealed and step and args.path and len(args.path) == 1:
        name = args.path[0]
        require(name in step["files"] and name == Path(name).as_posix() and
                not Path(name).is_absolute() and ".." not in Path(name).parts, "恢复文件不属于所选版本")
        with exported(send, folder, commit, "writer", path=name) as source, staging(dest) as target:
            require(source.is_file() and not source.is_symlink(), "恢复文件类型无效")
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target / name)
            require(sha(target / name) == step["files"][name], "恢复后摘要不符")
        return {"commit": commit, "files": 1}
    with exported(send, folder, commit, "writer" if step else args.branch) as source, staging(dest) as target:
        files = manifest(source)
        require(step is None or files == step["files"], "恢复内容与快照摘要不一致")
        names = args.path or list(files)
        require(set(names) <= files.keys(), "恢复文件不属于所选版本")
        copy_files(source, target, names)
        require(manifest(target) == {n: files[n] for n in names}, "恢复后摘要不符")
    return {"commit": commit, "files": len(names)}


def run(args):
    folder = args.history.resolve(strict=True)
    require(not folder.is_relative_to(isolation.REPO), "历史必须位于仓外")
    with (folder / "release.json").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config = read(folder / "release.json")
        steps = manifest(folder / "steps")
        index = None
        if (folder / "index.json").exists():
            index = read(folder / "index.json")
            require(steps == index["steps"], "历史索引已变动")
        else:
            require(args.action in {"list", "restore"}, "未封存的历史仅支持查看和恢复")
            print("注意：历史未封存，仅按已有步骤的文件摘要核验。", file=sys.stderr)
        if args.action == "list":
            revisions = set()
            changed = unchanged = 0
            for name in sorted(steps):
                row = read(folder / "steps" / name)
                revisions.add(row["commit"])
                seed = row["kind"] == "seed"
                if not seed:
                    if row["unchanged"]:
                        unchanged += 1
                    else:
                        changed += 1
                if args.changes_only and (seed or row["unchanged"]):
                    continue
                print(row["step"], row["line"], row["kind"], row["commit"],
                      "未变化" if row["unchanged"] else "已保存")
            calls = len(index["tools"]) if index is not None else "未封存"
            print(f"工具记录 {calls}，起点后内容变化 {changed}，未变化 {unchanged}，"
                  f"不同提交号（含起点）{len(revisions)}", file=sys.stderr)
            return
        step = None
        if getattr(args, "step", None) is not None:
            step = read(folder / "steps" / f"{args.step:06}.json")
            require(step["step"] == args.step, "版本序号不符")
        if args.action == "verify":
            boundaries = _boundaries(index)
            if args.attempt:
                from . import dispatch
                verify(folder, args.attempt, dispatch.verify(args.attempt), config)
        if getattr(args, "layerfs", None):
            config = {**config, "binary": str(args.layerfs.resolve(strict=True))}
        with worker(folder, config) as send:
            if args.action == "verify":
                result = dict(_verify_store(send, folder, steps, boundaries), sealed=True,
                              attempt_verified=bool(args.attempt), index_sha256=sha(folder / "index.json"))
            else:
                result = _admin(args, send, folder, step, sealed=index is not None)
        print(json.dumps(result, ensure_ascii=False))
