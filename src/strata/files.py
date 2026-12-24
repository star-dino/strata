"""与静帧格式无关的文件、清单与原子发布。"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import tempfile


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    require(path.is_file() and not path.is_symlink(), f"缺少独立文件 {path}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest(folder):
    require(folder.is_dir() and not folder.is_symlink(), f"无效目录 {folder}")
    files = {}
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), f"不接受链接 {path}")
        if not path.is_dir():
            files[path.relative_to(folder).as_posix()] = sha(path)
    return files


def read(path):
    require(path.is_file() and not path.is_symlink(), f"缺少记录 {path}")
    return json.loads(path.read_bytes())


def save(path, data):
    # 对整份记录一次性发布。已存在的证据不能原地替换。
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        path.hardlink_to(f.name)


@contextmanager
def staging(dest):
    require(not dest.exists() and not dest.is_symlink(), f"已存在，未覆盖 {dest}")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        temp = Path(folder) / "data"
        temp.mkdir(mode=0o700)
        yield temp
        require(not dest.exists(), f"已存在，未覆盖 {dest}")
        temp.rename(dest)


def copy_files(origin, dest, files):
    for name in files:
        require(name and not Path(name).is_absolute() and ".." not in Path(name).parts,
                f"清单路径越界 {name}")
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin / name, path)
