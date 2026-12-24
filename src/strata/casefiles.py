"""项目输入、独立工作副本及版次清单。"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from contextlib import contextmanager

from PIL import Image

from . import base as codebase
from . import briefs
from .dispatch.package import freeze_reference, verify_reference
from .isolation import ROOT, REPO, separate_mounts
from .tools.image import read_still

TOOLS = ("blender.sh", "geometry.py", "image.py", "scene.py", "README.md")
TEMPLATES = ("AGENTS.md", "TOOLS.md")
VERSIONS = ("v0", "v1", "v2")
HANDOFF = "HANDOFF.md"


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


def visual_text(path, model=None, *, exclude=()):
    return _visual_input(path, model, exclude)[0]


def _visual_input(path, model, exclude):
    """同一次读取生成可见文本和原始字节摘要。"""
    require(HANDOFF.casefold() not in (path.name.casefold(), path.resolve().name.casefold()),
            "作者专属交接不能用作公开视觉需求")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(digest not in exclude, "作者专属材料不能用作公开视觉需求")
    text = raw.decode().replace("\r\n", "\n").replace("\r", "\n").strip()
    named = model and re.search(rf"(?ia)(?<!\w){re.escape(model)}(?!\w)", text)
    require(text and not named and not re.search(
        r"(?ia)(?:/root/|/mnt/|/home/|/Users/|\.events\.jsonl|\.blend\b|\b(?:codex|repair\d*|subject-\w+)\b|"
        r"gpt-\d|https?://|作者身份|作者是|上轮评审|此前审核|上一版|上次审核|返修稿)", text),
        "视觉需求只能写画面目标，请移除身份、路径及历史审核线索")
    return text, raw


def engineering_key(refs, index):
    # 视觉包按冻结路径排序。四位数编号混排时不能把不同的图片标成同一个编号。
    require(1 <= index <= len(refs), "工程审核参考图编号越界")
    key = list(refs)[index - 1]
    require(sorted(refs)[index - 1] == key and Path(key).stem == f"{index:03d}",
            "工程与视觉参考图编号不一致，请精简参考目录")
    return key


def engineering_copies(case):
    """单图保留原工单字段与副本名。多图沿用视觉审核包的编号。"""
    if "engineering_reference" in case:
        require("engineering_references" not in case, "工程审核参考图重复登记")
        refs = [case["engineering_reference"]]
    elif "engineering_references" in case:
        refs = case["engineering_references"]
        require(isinstance(refs, list) and len(refs) > 1, "工程审核参考图名单无效")
    else:
        return {}
    copies = {}
    for ref in refs:
        require(isinstance(ref, dict) and isinstance(ref.get("key"), str), "工程审核参考图来源无效")
        match = re.fullmatch(r"ref/([0-9]{3,})\.(?:png|jpe?g)", ref["key"])
        require(match and ref.get("file") == f"ref/{match[1]}.png", "工程审核参考图与工单不符")
        name = "engineering-reference.png" if len(refs) == 1 else f"engineering-reference-{match[1]}.png"
        require(name not in copies, "工程审核参考图编号重复")
        copies[name] = ref
    return copies


def prepare(project, run, brief, refs, base, size, blender, runtime, *, delivery=None, pinned=None,
            engineering_ref=None, packs=None, style=None, review_camera=None, review_views=None):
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
    camera = None
    require(bool(review_camera) == bool(review_views), "审核机位脚本与视角名单须一起指定")
    if review_camera:
        from .dispatch.package import validate_views
        review_views = list(validate_views(review_views))
        camera = Path(review_camera[0]).absolute()
        require(camera.resolve() == Path(os.path.abspath(camera)) and camera.suffix == ".py" and camera.is_file()
                and camera.stat().st_nlink == 1 and sha(camera) == review_camera[1],
                "审核机位需要独立的 Python 脚本和核准的 SHA-256")
        separate_mounts([camera], [run, refs, base, brief, delivery])
    packages = [p for p, _ in (packs or ())]
    separate_mounts([blender.resolve().parent], [project, run, brief, refs, base, delivery, camera, *packages])
    # 参考目录递归选图。作者包即使只有一张示例图也不能被当作视觉或工程参考。
    if packs or camera:
        from . import isolation
        separate_mounts(packages, [run, refs, base, brief, delivery, camera])
        separate_mounts(isolation.shared_roots(isolation.runtime(runtime["codex"])), [*packages, camera])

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
    indices = () if engineering_ref is None else engineering_ref
    if not isinstance(indices, (list, tuple)):
        indices = (indices,)
    require(all(type(i) is int and 1 <= i <= len(pictures) for i in indices),
            f"工程审核参考图编号须在 1 至 {len(pictures)} 之间")
    require(not pinned or base is not None, "缺少登记底模")
    asset = None
    if base is not None:
        require(base.is_file() and not base.is_symlink(), "请选择独立底模文件")
        with base.open("rb") as f:
            magic = f.read(23)
        if magic.startswith(b"Kaydara FBX Binary"):
            asset = "assets/base.fbx"
        elif magic.startswith(b"glTF"):
            asset = "assets/base.glb"
        elif base.suffix.lower() == ".blend":
            if magic.startswith(bytes.fromhex("28b52ffd")):
                try:
                    from compression import zstd
                except ImportError as exc:
                    raise ValueError("读取压缩场景头需要 Python 3.14 或更高版本") from exc
                with zstd.open(base, "rb") as stream:
                    magic = stream.read(12)
            require(magic.startswith(b"BLENDER"), "无效的 Blender 场景头")
            asset = "assets/base.blend"
        else:
            raise ValueError("底模须为二进制 FBX、GLB 或独立 .blend")
    templates = briefs.templates(scratch=asset is None)
    if delivery is not None:
        require(delivery.is_file() and not delivery.is_symlink(), "请提供独立的交付说明")
        data = delivery.read_bytes()
        instructions = data.decode().replace("\r\n", "\n").replace("\r", "\n").strip()
        require(instructions, "附加交付说明不能为空")
        templates["author"] += "\n" + instructions.replace("{", "{{").replace("}", "}}")
    with staging(run) as temp:
        inputs = temp / "input"
        copy_files(project, inputs, TEMPLATES)
        copy_files(ROOT / "tools", inputs / "tools", TOOLS)
        (inputs / "ref").mkdir()
        if asset:
            (inputs / "assets").mkdir()
            shutil.copyfile(base, inputs / asset)
        refs_map = {}
        for i, path in enumerate(pictures, 1):
            name = f"ref/{i:03d}{path.suffix.lower()}"
            shutil.copyfile(path, inputs / name)
            refs_map[name] = str(path.resolve())
        files = manifest(inputs)
        # 仅主持端留存原文。换行、BOM 和尾空白不随可见文本的规范化丢失。
        originals = temp / "requirements"
        originals.mkdir(mode=0o700)
        extra = {}
        if delivery is not None:
            (originals / "delivery.txt").write_bytes(data)
            extra["delivery_sha256"] = hashlib.sha256(data).hexdigest()
        if camera:
            (temp / "inspection-source").mkdir()
            target = temp / "inspection-source/views.py"
            shutil.copyfile(camera, target)
            require(sha(target) == review_camera[1], "冻结期间审核机位已变动")
            extra.update(review_views=review_views, review_camera_sha256=review_camera[1])
            for role, labels in (("visual", "A"), ("compare", "AB")):
                templates["task"][role] += " Inspect each additional view alongside the portrait."
                templates["files"][role] += ", " + ", ".join(
                    f"{label}/{name}.png" for label in labels for name in review_views)
        if packs or style is not None:
            from .capabilities import freeze
            extra["capabilities"] = freeze(packs or (), temp / "author-input", files, templates, style=style)
            if style:
                extra["style"] = style
        private = {h for r in extra.get("capabilities", []) for h in r["files"].values()}
        private.update(extra[k] for k in ("review_camera_sha256", "delivery_sha256") if k in extra)
        goal, raw = _visual_input(brief, runtime["model"], private)
        (originals / "brief.txt").write_bytes(raw)
        extra["brief_sha256"] = hashlib.sha256(raw).hexdigest()
        if indices:
            selected = [{"key": engineering_key(refs_map, i), "file": f"ref/{i:03d}.png"} for i in indices]
            if len(selected) == 1:
                extra["engineering_reference"] = selected[0]
            else:
                extra["engineering_references"] = selected
            for name, ref in engineering_copies(extra).items():
                key = ref["key"]
                ref.update(freeze_reference(inputs / key, temp / name))
                require(ref["source_sha256"] == files[key], "工程审核参考图在冻结期间变动")
            templates["files"]["engineering"] += ", plus " + ", ".join(r["file"] for r in selected)
        if pinned:
            require(files[asset] == pinned["sha256"], "底模副本与登记摘要不符")
        from . import provenance
        identity = codebase.identity()
        save(temp / "case.json", {
            **extra,
            **({"pinned_base": pinned} if pinned else {}),
            "runtime": runtime, "templates": templates,
            "base_sha256": identity,
            "environment": provenance.case_environment(blender, runtime, identity),
            "goal": goal, "size": list(map(int, size.split("x"))), "asset": asset,
            "origin": str(base.resolve()) if asset else None, "references": refs_map,
            "blender": str(blender.resolve().parent), "blender_sha256": sha(blender),
            "inputs": files,
        })
        (temp / "case.sha256").write_text(sha(temp / "case.json"))
    print(f"已准备 {len(pictures)} 张参考，{asset or '从零建模'}，尚未派发。证据在 {run}")


def load_case(run):
    require(sha(run / "case.json") == (run / "case.sha256").read_text(), "工单已变动")
    case = read(run / "case.json")
    require("runtime" in case and "templates" in case, "工单格式不匹配，请使用建项时的版本复核")
    require(case["inputs"] == manifest(run / "input"), "冻结输入有变化")
    if "capabilities" in case:
        from .capabilities import author_files
        require(author_files(case) == manifest(run / "author-input"), "作者能力包已变动")
    if "review_views" in case or "review_camera_sha256" in case:
        from .dispatch.package import validate_views
        require(case.get("review_views") and validate_views(case["review_views"])
                and manifest(run / "inspection-source") == {"views.py": case.get("review_camera_sha256")},
                "审核机位脚本或名单已变动")
    if "pinned_base" in case:
        require(case["inputs"][case["asset"]] == case["pinned_base"]["sha256"], "底模与登记记录不符")
    copies = engineering_copies(case)
    require(set(copies) == {p.name for p in run.glob("engineering-reference*.png")}, "工程审核参考图副本不符")
    for name, ref in copies.items():
        key = ref["key"]
        require(engineering_key(case["references"], int(Path(key).stem)) == key
                and key in case["inputs"] and case["inputs"][key] == ref.get("source_sha256"),
                "工程审核参考图与工单不符")
        verify_reference(run / name, ref, source=run / "input" / key)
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


def handoff_files(folder):
    note = folder / HANDOFF
    if not note.exists() and not note.is_symlink():
        return {}
    digest = sha(note)
    require(note.stat().st_nlink == 1, "HANDOFF.md 不能是硬链接")
    text = note.read_text(encoding="utf-8")
    require(text.strip() and "\0" not in text, "HANDOFF.md 须为非空 UTF-8 文本")
    return {HANDOFF: digest}


def author_files(version):
    """只给后继作者的起始文件，独立于交付和审核包。"""
    record = read(version / "snapshot.json")
    files = dict(record["files"])
    if "handoff" in record:
        files[HANDOFF] = record["handoff"]
    return files


def snapshot(version, work, size, author, *, checkpoint=None):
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
    if checkpoint is not None:
        record["checkpoint"] = checkpoint
    history = author.get("history")
    if history:
        require(files.items() <= history["files"].items(), "原生交付与作者末次历史不符")
        record["history_sha256"] = history["sha256"]
    path = version / "snapshot.json"
    side = version / "handoff"
    if not path.exists():
        require(files == outputs(work, size), "未登记的快照与作者交付不符")
        notes = handoff_files(work)
        if history:
            require(notes.get(HANDOFF) == history["files"].get(HANDOFF), "交接与作者末次历史不符")
        if notes and not side.exists():
            with staging(side) as temp:
                copy_files(work, temp, notes)
                require(manifest(temp) == notes, "交接冻结期间变动")
        if notes:
            require(manifest(side) == notes, "交接与作者原件不符")
            record["handoff"] = notes[HANDOFF]
        else:
            require(not side.exists() and not side.is_symlink(), "残留未登记交接")
        save(path, record)
    if side.exists() or side.is_symlink():
        notes = handoff_files(side)
        require(notes and manifest(side) == notes, "交接目录异常")
        record["handoff"] = notes[HANDOFF]
    require(read(path) == record, "快照或作者证据已变动")
    return record
