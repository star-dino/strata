"""Local Linux mount and PID isolation for an individual dispatch."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import PIL

from .settings import DEFAULT_LOCK

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
LOCK = Path(DEFAULT_LOCK)
NAMESPACE = ["unshare", "--mount", "--propagation", "private", "--pid", "--fork",
             "--kill-child", "--mount-proc", "--ipc"]
CODEX = ["/opt/cli/bin/codex", "exec", "--json", "--ignore-user-config",
         "--ephemeral", "--skip-git-repo-check", "--disable", "multi_agent",
         "--disable", "plugins", "--disable", "memories", "--no-subagents",
         "-s", "danger-full-access"]


def binary(name):
    found = shutil.which(name)
    if not found:
        raise ValueError(f"找不到 {name}")
    return Path(found).resolve()


def runtime(cli_path="codex"):
    cli = binary(cli_path)
    if cli.name == "codex.js":
        cli = (cli.parents[1] / "node_modules/@openai/codex-linux-x64/vendor"
               / "x86_64-unknown-linux-musl/bin/codex")
    if cli.name != "codex" or not cli.is_file() or cli.parent.name != "bin":
        raise ValueError("需要本机 Linux x64 Codex CLI 安装目录")
    if not (cli.parents[1] / "codex-path/rg").is_file():
        raise ValueError("无法确定 Codex 独立运行目录")
    return cli.parents[1]


def fingerprint(work):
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


def shared_roots(cli):
    """所有隔离角色均可见的安装目录。"""
    return [cli, sys.base_prefix, Path(PIL.__file__).parent.parent,
            "/usr/bin", "/usr/sbin", "/usr/lib", "/usr/lib64", "/usr/share"]


def command(work, role, blender, args, config=None, *, login=True, expected_marker=None, gate=None):
    if not sys.platform.startswith("linux") or os.geteuid() != 0:
        raise ValueError("需要 Linux root 和私有挂载命名空间")
    auth = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "auth.json"
    if login and not auth.is_file():
        raise ValueError("请先运行 codex login")
    lock = lock_path(config)
    if not lock.exists():
        try:
            lock.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
    if lock.is_symlink() or not lock.is_file() or lock.stat().st_size or lock.stat().st_nlink != 1:
        raise ValueError("GPU 锁路径无效")
    packages = Path(PIL.__file__).parent.parent
    if not (packages / "PIL").is_dir() or not (packages / "numpy").is_dir():
        raise ValueError("请通过 strata 入口调用专用的 uv 脚本环境")
    cli = runtime(config["codex"] if config else "codex")
    roots = shared_roots(cli)
    if role in ("author", "engineering", "controller"):
        roots.append(blender)
    separate_mounts(roots, [work, auth])
    if gate and role != "author":
        raise ValueError("逐工具快照只支持独立作者")
    return list(map(str, [
        "env", "-i", "PATH=/usr/bin:/usr/sbin", "LANG=C.UTF-8",
        *([f"STRATA_GATE={gate}"] if gate else []),
        f"STRATA_HOST_MNT={os.readlink('/proc/self/ns/mnt')}",
        f"STRATA_HOST_LOCK={lock}", f"STRATA_EXPECTED={expected_marker or ''}",
        "setpriv", "--pdeathsig", "KILL",
        *NAMESPACE, *([] if login else ["--net"]), "bash", ROOT / "sandbox.sh",
        work, role, blender, cli, sys.base_prefix, packages, binary("uv"),
        auth if login else "-", *args,
    ]))


def probe(work, role, blender, config=None, *, login=True):
    expected = fingerprint(work)
    script = """
    set -eu
    pwd
    codex --version
    uv run python -c 'import PIL,numpy; print(PIL.__version__,numpy.__version__)'
    if test -n "${BLENDER_BIN:-}"; then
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
    if role in ("author", "engineering", "controller"):
        st = lock_path(config).stat()
        if f"{st.st_dev}:{st.st_ino}" not in result.stdout.splitlines():
            raise ValueError("未共享宿主 GPU 锁")
    return {"marker": marker, "observed": result.stdout.splitlines()}
