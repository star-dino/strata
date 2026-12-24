"""Local Linux mount and PID isolation for an individual dispatch."""
import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import UUID

from .settings import DEFAULT_LOCK

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
LOCK = Path(DEFAULT_LOCK)
NAMESPACE = ["unshare", "--mount", "--propagation", "private", "--pid", "--fork",
             "--kill-child", "--mount-proc", "--ipc"]


def __getattr__(name):
    # 兼容旧实验参数读取，纯脚本步骤不加载模型适配代码。
    if name == "CODEX":
        from .codex import JOB
        return JOB
    raise AttributeError(name)


def binary(name):
    found = shutil.which(name)
    if not found:
        raise ValueError(f"找不到 {name}")
    return Path(found).resolve()


def runtime(cli_path="codex"):
    from . import codex
    return codex.runtime(binary(cli_path))


def fingerprint(work):
    if work.is_symlink() or not work.is_dir():
        raise ValueError(f"隔离目录缺失或使用链接 {work}")
    files = {}
    for path in work.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"隔离包中有链接或特殊文件 {path}")
        if path.is_file():
            with path.open("rb") as f:
                files[path.relative_to(work).as_posix()] = hashlib.file_digest(f, "sha256").hexdigest()
    return digest_files(files)


def digest_files(files):
    digest = hashlib.sha256()
    for name in sorted(files, key=str.encode):
        digest.update(f"{files[name]}  ./{name}\0".encode())
    return digest.hexdigest()


def lock_path(config=None):
    return Path(config["gpu_lock"]) if config else LOCK


def separate_mounts(roots, paths):
    """整个运行目录会挂进隔离空间。阻止目录重叠绕开工作副本的文件清单。"""
    private = [Path(p).resolve() for p in paths if p is not None]
    for root in roots:
        tool = Path(root).resolve()
        if any(p.is_relative_to(tool) or tool.is_relative_to(p) for p in private):
            raise ValueError("工具挂载目录与项目、工单或登录文件重叠，请使用独立安装目录")


def system_roots():
    return [sys.base_prefix, "/usr/bin", "/usr/sbin", "/usr/lib", "/usr/lib64", "/usr/share"]


def image_packages():
    import PIL
    packages = Path(PIL.__file__).parent.parent
    if not (packages / "PIL").is_dir() or not (packages / "numpy").is_dir():
        raise ValueError("请通过 strata 入口调用专用的 uv 脚本环境")
    return packages


def shared_roots(cli):
    return [cli, image_packages(), *system_roots()]


def _gpu_lock(config):
    lock = lock_path(config)
    if not lock.exists():
        try:
            lock.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
    if lock.is_symlink() or not lock.is_file() or lock.stat().st_size or lock.stat().st_nlink != 1:
        raise ValueError("GPU 锁路径无效")
    return lock


@contextmanager
def session_directory(home, role):
    """只挂本次的 sessions。盲审的 mountinfo 不能出现项目名或版本。"""
    if home.resolve() != home.absolute() or home.resolve().is_relative_to(REPO):
        raise ValueError("会话必须保存在仓外的独立目录中")
    home.mkdir(mode=0o700)
    archive = home / "sessions"
    blind = role in ("visual", "compare")
    try:
        if blind:
            stage = Path(tempfile.mkdtemp(prefix="strata-", dir="/tmp"))
        else:
            archive.mkdir(mode=0o700)
            stage = archive
        try:
            yield stage
        finally:
            if blind:
                shutil.move(stage, archive)
    except BaseException:
        # 命令组装失败时只移除本次新建的空目录。保留任何已产生的会话。
        if archive.is_dir() and not any(archive.iterdir()):
            archive.rmdir()
        if not any(home.iterdir()):
            home.rmdir()
        raise


def check_rollout(path, thread):
    """仅校对首行标识和末行边界，私有会话正文不用于提取用量或重建事件。"""
    if (path.resolve() != path.absolute() or not path.is_file() or path.stat().st_nlink != 1
            or thread != str(UUID(thread)) or not path.match(f"rollout-*-{thread}.jsonl") or not path.stat().st_size):
        raise ValueError("会话文件路径或线程无效")
    with path.open("rb") as stream:
        try:
            header = json.loads(stream.readline(4 * 1024 * 1024))
            stream.seek(-1, os.SEEK_END)
            if (header["type"] == "session_meta" and header["payload"]["id"] == thread
                    and stream.read(1) == b"\n"):
                return
        except (ValueError, TypeError, KeyError):
            pass
    raise ValueError("会话线程与首行不符或末行残缺")


def session_file(directory, thread, *, digest=None):
    """验证 CLI 留下了指定线程的独立文件，不解析对话内容。"""
    if (directory.resolve() != directory.absolute() or not directory.is_dir()
            or directory.stat().st_mode & 0o077):
        raise ValueError(f"会话目录缺失、使用链接或权限过宽 {directory}")
    files = []
    for path in directory.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"会话目录中存在链接或特殊文件 {path}")
        if path.is_file():
            files.append(path)
    if (len(files) != 1 or not files[0].match(f"rollout-*-{UUID(thread)}.jsonl")
            or files[0].stat().st_nlink != 1 or not files[0].stat().st_size):
        raise ValueError(f"未留存与线程 {thread} 对应的独立会话文件 {directory}")
    if digest is not None:
        check_rollout(files[0], thread)
        if fingerprint(directory) != digest:
            raise ValueError("会话摘要不符")
    return files[0]


def copy_session(source, target, thread, digest):
    """只取已核验线程的独立副本，不带入其他状态文件。"""
    from .files import copy_files
    if (target.resolve() != target.absolute() or target.stat().st_mode & 0o077
            or any(target.iterdir())):
        raise ValueError("复制目标须为空的独立私有目录")
    path = session_file(source, thread, digest=digest)
    copy_files(source, target, [path.relative_to(source).as_posix()])
    session_file(target, thread, digest=digest)


def command(work, role, blender, args, config=None, *, login=True, expected_marker=None, gate=None,
            session=None):
    if not sys.platform.startswith("linux") or os.geteuid() != 0:
        raise ValueError("需要 Linux root 和私有挂载命名空间")
    auth = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "auth.json"
    roots = system_roots()
    dispatch = False
    if role == "script":
        if login or blender is not None or config is not None or session or gate:
            raise ValueError("离线脚本不能携带登录、会话、工具钩子或图像运行配置")
        cli = blender = packages = lock = "-"
    else:
        from . import codex
        if role in ("author", "engineering") and blender is None:
            raise ValueError("静帧制作和工程审核需要 Blender")
        if login and not auth.is_file():
            raise ValueError("请先运行 codex login")
        cli = runtime(config["codex"] if config else "codex")
        roots.append(cli)
        dispatch = args[:2] == codex.EXEC
        if role == "controller" and blender is None:
            blender = packages = lock = "-"
        else:
            packages = image_packages()
            lock = _gpu_lock(config)
            roots.append(packages)
            if role in ("author", "engineering", "controller"):
                roots.append(blender)
    separate_mounts(roots, [work, auth, session])
    if dispatch and role != "controller" and (not session or "--ephemeral" in args):
        raise ValueError("实验派发必须留存独立会话")
    resume = False
    if session is not None:
        separate_mounts([session], [work, auth.parent, REPO, gate])
        if role == "controller" or session.resolve() != session.absolute():
            raise ValueError("会话挂载目录无效")
        if role in ("visual", "compare") and not (session.parent == Path("/tmp")
                                                  and session.name.startswith("strata-")):
            raise ValueError("盲审会话必须使用匿名暂存目录")
        if dispatch and "--last" in args:
            raise ValueError("续接必须明确指定线程")
        if dispatch and args[-3:-2] == ["resume"]:
            check_rollout(session_file(session, args[-2]), args[-2])
            resume = True
    if gate and role != "author":
        raise ValueError("逐工具快照只支持独立作者")
    return list(map(str, [
        "env", "-i", "PATH=/usr/bin:/usr/sbin", "LANG=C.UTF-8",
        *([f"STRATA_GATE={gate}"] if gate else []),
        *([f"STRATA_SESSION={session}"] if session else []),
        *(["STRATA_RESUME=1"] if resume else []),
        f"STRATA_HOST_MNT={os.readlink('/proc/self/ns/mnt')}",
        f"STRATA_HOST_LOCK={lock}", f"STRATA_EXPECTED={expected_marker or ''}",
        "setpriv", "--pdeathsig", "KILL",
        *NAMESPACE, *([] if login else ["--net"]), "bash", ROOT / "sandbox.sh",
        work, role, blender, cli, sys.base_prefix, packages, binary("uv"),
        auth if login else "-", *args,
    ]))


def probe(work, role, blender, config=None, *, login=True):
    from . import codex
    expected = fingerprint(work)
    script = f"""
    set -eu
    pwd
    {codex.PROBE}
    if test -d /opt/packages; then
        uv run python -c 'import PIL,numpy; print(PIL.__version__,numpy.__version__)'
    else
        uv run python -c 'import sys; print(sys.version)'
    fi
    if test -n "${{BLENDER_BIN:-}}"; then
        stat -c '%d:%i' /tmp/base_gpu.lock
        test -x "$BLENDER_BIN"
    fi
    find . -type f -print | sort
    """
    result = subprocess.run(command(work, role, blender, ["bash", "-c", script], config, login=login),
                            cwd="/", text=True, capture_output=True, timeout=45)
    marker = "STRATA_ISOLATED " + expected
    if result.returncode or marker not in result.stderr.splitlines():
        raise ValueError(f"隔离自检失败 {result.returncode} {result.stderr} {result.stdout}")
    if role in ("author", "engineering", "controller") and blender is not None:
        st = lock_path(config).stat()
        if f"{st.st_dev}:{st.st_ino}" not in result.stdout.splitlines():
            raise ValueError("未共享宿主 GPU 锁")
    from .files import sha
    cli = runtime(config["codex"] if config else "codex") / "bin/codex"
    return {"marker": marker, "observed": result.stdout.splitlines(), "harness_sha256": sha(cli)}
