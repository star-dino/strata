"""项目输入、独立工作副本及版次清单。"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from contextlib import contextmanager

from PIL import Image

from . import briefs
from .isolation import ROOT, REPO
from .tools.image import read_still

TOOLS = ("blender.sh", "geometry.py", "image.py", "scene.py", "README.md")
TEMPLATES = ("AGENTS.md", "TOOLS.md")
VERSIONS = ("v0", "v1", "v2")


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
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin / name, path)


def visual_text(path, model=None):
    text = path.read_text().strip()
    named = model and re.search(rf"(?ia)(?<!\w){re.escape(model)}(?!\w)", text)
    require(text and not named and not re.search(
        r"(?ia)(?:/root/|/mnt/|/home/|/Users/|\.events\.jsonl|\.blend\b|\b(?:codex|repair\d*|subject-\w+)\b|"
        r"gpt-\d|https?://|作者身份|作者是|上轮评审|此前审核|上一版|上次审核|返修稿)", text),
        "视觉需求只能写画面目标，请移除身份、路径及历史审核线索")
    return text


def prepare(project, run, brief, refs, base, size, blender, runtime):
    project, run = project.resolve(), run.absolute()
    require(not run.resolve().is_relative_to(REPO) and not project.is_relative_to(REPO),
            "项目及证据请放在源码目录外")
    require(not run.resolve().is_relative_to(project), "证据目录须在项目外")
    require(re.fullmatch(r"[1-9]\d*x[1-9]\d*", size), "尺寸应为 宽x高，如 1440x1800")
    for name in TEMPLATES:
        require(sha(project / name) == sha(ROOT / "core" / name.replace(".md", ".template.md")),
                f"需要未改动的 init 模板 {name}")
    require(blender.is_file() and blender.name == "blender" and not blender.is_symlink(),
            "请指定 Linux Blender 解包目录中的 blender 可执行文件")
    goal = visual_text(brief, runtime["model"])
    require(refs.is_dir() and not refs.is_symlink(), "缺少参考目录")
    pictures = []
    for path in sorted(refs.rglob("*")):
        require(not path.is_symlink(), f"参考目录含链接 {path}")
        if any(part.startswith(".") for part in path.relative_to(refs).parts):
            continue
        if path.is_file() and path.suffix.lower() in (".jpg", ".jpeg", ".png"):
            with Image.open(path, formats=["PNG", "JPEG"]) as img:
                require(getattr(img, "n_frames", 1) == 1, "只支持静帧参考")
                if img.format == "PNG":
                    with path.open("rb") as raw:
                        require(raw.read(25)[24] <= 8, "参考 PNG 位深不能超过 8")
                img.verify()
            with Image.open(path) as img:
                require(img.getexif().get(274, 1) == 1, "请先将参考旋转为展示方向")
                img.load()
            pictures.append(path)
    require(pictures, "参考目录内没有 PNG 或 JPEG")
    require(base.is_file() and not base.is_symlink(), "请选择独立底模文件")
    with base.open("rb") as f:
        magic = f.read(23)
    suffix = "fbx" if magic.startswith(b"Kaydara FBX Binary") else "glb"
    require(suffix == "fbx" or magic.startswith(b"glTF"), "底模须为二进制 FBX 或 GLB")
    with staging(run) as temp:
        inputs = temp / "input"
        copy_files(project, inputs, TEMPLATES)
        copy_files(ROOT / "tools", inputs / "tools", TOOLS)
        (inputs / "ref").mkdir()
        (inputs / "assets").mkdir()
        asset = f"assets/base.{suffix}"
        shutil.copyfile(base, inputs / asset)
        refs_map = {}
        for i, path in enumerate(pictures, 1):
            name = f"ref/{i:03d}{path.suffix.lower()}"
            shutil.copyfile(path, inputs / name)
            refs_map[name] = str(path.resolve())
        save(temp / "case.json", {
            "runtime": runtime, "templates": briefs.templates(),
            "goal": goal, "size": list(map(int, size.split("x"))), "asset": asset,
            "origin": str(base.resolve()), "references": refs_map,
            "blender": str(blender.resolve().parent), "blender_sha256": sha(blender),
            "inputs": manifest(inputs),
        })
        (temp / "case.sha256").write_text(sha(temp / "case.json"))
    print(f"已准备 {len(pictures)} 张参考和 {asset}，尚未派发。证据在 {run}")


def load_case(run):
    require(sha(run / "case.json") == (run / "case.sha256").read_text(), "工单已变动")
    case = read(run / "case.json")
    require("runtime" in case and "templates" in case, "工单格式不匹配，请使用建项时的版本复核")
    require(case["inputs"] == manifest(run / "input"), "冻结输入有变化")
    return case


def outputs(work, size):
    require((work / "scene.blend").is_file() and (work / "scene.blend").stat().st_size > 0,
            "缺少 scene.blend")
    require((work / "src/build.py").is_file() and (work / "src/build.py").stat().st_size > 0,
            "缺少 src/build.py")
    for name in ("render.png", "scene.blend", "src"):
        require(not (work / name).is_symlink(), f"交付不能是符号链接 {name}")
    read_still(work / "render.png", tuple(size))
    paths = ["scene.blend", "render.png"]
    for name in manifest(work / "src"):
        path = Path(name)
        if "__pycache__" in path.parts:
            continue
        require(path.suffix in (".py", ".json") and not any(
            part.startswith(".") for part in path.parts), f"未列入交付名单 src/{name}")
        paths.append("src/" + name)
    return {key: sha(work / key) for key in paths}


def snapshot(version, work, size, author):
    target = version / "snapshot"
    if not target.exists():
        files = outputs(work, size)
        with staging(target) as temp:
            copy_files(work, temp, files)
            require(files == manifest(temp), "快照期间交付变动")
    files = outputs(target, size)
    require(files == manifest(target), "快照有未列入的文件")
    record = {"files": files, "thread_id": author["thread_id"],
              "author_receipt": author["sha256"], "case": sha(version.parent / "case.json")}
    path = version / "snapshot.json"
    if not path.exists():
        require(files == outputs(work, size), "未登记的快照与作者交付不符")
        save(path, record)
    require(read(path) == record, "快照或作者证据已变动")
    return record
