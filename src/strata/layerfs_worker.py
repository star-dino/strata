"""仅处理宿主发送的文件与命令。作者不挂载存储库或通信端点。"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

PROJECT = "strata/author"
ROOT = Path.cwd() / "tree"


def call(*args):
    proc = subprocess.run(["layerfs", *args, "--json"], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=60)
    if proc.returncode:
        raise ValueError((proc.stdout or proc.stderr).decode(errors="replace")[:800])
    return json.loads(proc.stdout)


def commit(request, base):
    for name in request["deleted"]:
        path = ROOT / name
        path.unlink()
        while path.parent != ROOT and not any(path.parent.iterdir()):
            path = path.parent
            path.rmdir()
    for name, length, digest in request["writes"]:
        path = ROOT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        check = hashlib.sha256()
        with path.open("wb") as target:
            while length:
                chunk = sys.stdin.buffer.read(min(length, 1024 * 1024))
                if not chunk:
                    raise EOFError("Incomplete file")
                check.update(chunk)
                target.write(chunk)
                length -= len(chunk)
        if check.hexdigest() != digest:
            raise ValueError(f"Source changed: {name}")
    # A concurrent advance must not merge files absent from the host manifest.
    return call("workspace", "commit", "host:writer", "-m", request["note"],
                "--expected", request["expected"] or base)


def main():
    mounted = False
    try:
        for line in sys.stdin.buffer:
            msg = json.loads(line)
            op = msg["op"]
            if op == "open":
                ROOT.mkdir()
                base = None
                if msg["new"]:
                    call("home", "init")
                    call("store", "create", "strata")
                    call("project", "init", PROJECT, ROOT)
                    base = call("branch", "fork", PROJECT, "writer", "main")["commit"]
                result = call("workspace", "mount", PROJECT, msg["branch"],
                              "--host", "--name", "writer", "--path", str(ROOT))
                mounted = True
            elif op == "commit":
                result = commit(msg, base)
            elif op == "close":
                result = call("workspace", "unmount", "host:writer")
                mounted = False
            elif op == "admin":
                result = call(*msg["args"])
            else:
                raise ValueError(op)
            print(json.dumps(result), flush=True)
    except Exception as exc:
        print(json.dumps({"failure": str(exc)}), flush=True)
        raise
    finally:
        if mounted:
            call("workspace", "unmount", "host:writer")


if __name__ == "__main__":
    main()
