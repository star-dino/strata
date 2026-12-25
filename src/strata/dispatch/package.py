"""匿名视觉审核包。只有重编码的静帧进入包，版本与来源放在包外。"""

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import struct
from collections.abc import Mapping
from pathlib import Path

EPOCH = 946684800
SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _unlinked(path):
    if path.resolve() != Path(os.path.abspath(path)) or path.is_symlink():
        raise ValueError(f"拒绝经链接读取 {path}")


def _plain(path, *, directory=False):
    _unlinked(path)
    if directory:
        if not path.is_dir():
            raise ValueError(f"目录缺失 {path}")
    elif not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"需要独立的普通文件 {path}")


def _references(root):
    _plain(root, directory=True)
    paths = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"参考目录中有链接 {path}")
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() in SUFFIXES and not path.is_dir():
            paths.append(path)
    if not paths:
        raise ValueError("参考目录中没有可供审核的图片")
    return paths


def _encode(source, target, *, work):
    from PIL import Image

    _plain(source)
    data = source.read_bytes()
    with Image.open(io.BytesIO(data), formats=("PNG",) if work else ("PNG", "JPEG", "WEBP")) as im:
        if getattr(im, "n_frames", 1) != 1:
            raise ValueError(f"只收单帧图 {source}")
        if im.format == "PNG" and data[24] > 8:
            raise ValueError(f"不能无损转为 8 位，请提供 8 位展示图 {source}")
        if im.getexif().get(274, 1) != 1:
            raise ValueError(f"请先按展示方向保存图片 {source}")
        size = im.size
        rgba = im.convert("RGBA").tobytes()
    # 只从解码像素新建图片，隔绝 Blender 的 File、Date、Camera、EXIF 等字段。
    with target.open("xb") as stream:
        Image.frombytes("RGBA", size, rgba).save(stream, format="PNG", compress_level=3)
    target.chmod(0o600)
    os.utime(target, (EPOCH, EPOCH))
    return {
        "source": str(source.resolve()), "source_sha256": _sha(data),
        "size": list(size), "rgba_sha256": _sha(rgba), "sha256": _sha(target.read_bytes()),
    }


def _check_image(path, record):
    from PIL import Image

    _plain(path)
    data = path.read_bytes()
    if _sha(data) != record["sha256"] or path.stat().st_mtime != EPOCH:
        raise ValueError(f"文件或时间戳变动 {path}")
    # Pillow 的 info 不会列出所有未知附加块。只允许必要的 PNG 块，禁止尾随数据。
    offset = 8
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        offset += 12 + length
        if kind == b"IEND" and not length and offset == len(data):
            break
        if kind not in (b"IHDR", b"IDAT"):
            raise ValueError(f"匿名图有额外数据 {path}")
    else:
        raise ValueError(f"匿名图不完整 {path}")
    with Image.open(io.BytesIO(data), formats=("PNG",)) as im:
        if (im.mode != "RGBA" or im.info or list(im.size) != record["size"]
                or _sha(im.tobytes()) != record["rgba_sha256"]):
            raise ValueError(f"解码像素或尺寸不符 {path}")


def freeze_reference(source, target):
    """为单独获准的工程参考冻结匿名副本。私有来源键由调度侧保存。"""
    record = _encode(source, target, work=False)
    del record["source"]
    verify_reference(target, record)
    return record


def verify_reference(path, record, *, source=None):
    _check_image(path, record)
    if source is not None:
        verify_source(source, record)


def verify_source(source, record):
    from PIL import Image

    _plain(source)
    with Image.open(source) as image:
        if (list(image.size) != record["size"]
                or _sha(image.convert("RGBA").tobytes()) != record["rgba_sha256"]):
            raise ValueError("审核图像素与冻结来源不一致")


def _seal(record):
    return _sha(json.dumps(record, sort_keys=True, ensure_ascii=False).encode())


def validate_views(names) -> tuple[str, ...]:
    """保留登记顺序，一次性读取并校验独立授权的角度名单。"""
    if isinstance(names, (str, bytes)):
        raise ValueError("角度名单须为名称序列")
    try:
        names = tuple(names)
    except TypeError as exc:
        raise ValueError("角度名单须为名称序列") from exc
    if any(not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", name)
           for name in names):
        raise ValueError("角度名须以小写字母开头，只能用小写字母、数字、短横线和下划线，最长 32 字符")
    if len(set(names)) != len(names):
        raise ValueError("角度名不能重复")
    return names


def _view_names(versions, views):
    if views is None:
        return ()
    if not isinstance(views, Mapping) or set(views) != set(versions):
        raise ValueError("附图与主图版本不一致")
    if not all(isinstance(group, Mapping) for group in views.values()):
        raise ValueError("每版附图须按角度名登记")
    names = validate_views(next(iter(views.values())))
    for version, group in views.items():
        if group.keys() != set(names):
            raise ValueError("各版附图角度必须一致")
        # 先确认全部来源已存在，防止将刚生成的匿名图当成下一幅作品的输入。
        for source in (versions[version], *group.values()):
            if not isinstance(source, Path):
                raise ValueError("作品须指定文件路径")
            _plain(source)
    return names


def _check(package, labels, files, views):
    _plain(package, directory=True)
    if not isinstance(labels, dict) or set(labels) not in ({"A"}, {"A", "B"}):
        raise ValueError("需要 A 或 A/B 标签")
    if (not all(isinstance(v, str) and v.strip() for v in labels.values())
            or len(set(labels.values())) != len(labels)):
        raise ValueError("版本标签不唯一")
    folders = {"ref", *labels} if views else {"ref"}
    for folder in folders:
        _plain(package / folder, directory=True)
    groups = [[f"{key}.png" for key in labels]]
    groups.extend([f"{key}/{view}.png" for key in labels] for view in views)
    nrefs = len(files) - len(groups) * len(labels)
    names = {name for group in groups for name in group}
    names.update(f"ref/{n:03d}.png" for n in range(1, nrefs + 1))
    actual = {p.relative_to(package).as_posix() for p in package.rglob("*")}
    if nrefs < 1 or set(files) != names or actual != names | folders:
        raise ValueError("文件与匿名名单不一致")
    for name in names:
        _check_image(package / name, files[name])
    for group in groups:
        if len({tuple(files[name]["size"]) for name in group}) != 1:
            raise ValueError(f"比较的两幅作品必须同尺寸 {group}")


def verify_pack(package: Path, mapping: Path, *, views=()) -> dict:
    """在调度侧验包和私有映射。源文件的身份由调用方和其只读快照比对。"""
    names = validate_views(views)
    _plain(mapping)
    if mapping.resolve().is_relative_to(package.resolve()):
        raise ValueError("私有映射须在匿名目录外")
    try:
        record = json.loads(mapping.read_bytes())
        if set(record) != {"labels", "files", "sha256"}:
            raise ValueError("映射记录不完整")
        if record["sha256"] != _seal({k: record[k] for k in ("labels", "files")}):
            raise ValueError("匿名映射摘要不匹配")
        _check(package, record["labels"], record["files"], names)
    except (TypeError, KeyError, AttributeError) as exc:
        raise ValueError("无效的匿名映射") from exc
    return record


def pack(refs: Path, versions: dict[str, Path], package: Path, mapping: Path, *,
         views: Mapping[str, Mapping[str, Path]] | None = None) -> dict:
    """为一或两版展示图及同组角度附图建独占包。输出路径均须尚不存在。"""
    if len(versions) not in (1, 2):
        raise ValueError("需要一或两个版本")
    names = _view_names(versions, views)
    _unlinked(package.parent)
    _unlinked(mapping.parent)
    if (mapping.resolve().is_relative_to(package.resolve())
            or package.resolve().is_relative_to(mapping.resolve())
            or any(p.resolve().is_relative_to(refs.resolve()) for p in (mapping, package))):
        raise ValueError("参考、匿名目录、私有映射需要分开存放")
    if mapping.exists() or mapping.is_symlink():
        raise FileExistsError(f"私有映射已存在 {mapping}")
    sources = _references(refs)
    order = list(versions)
    if len(order) == 2 and secrets.randbelow(2):
        order.reverse()
    labels = dict(zip("AB", order))
    mapping.parent.mkdir(parents=True, exist_ok=True)
    package.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        (package / "ref").mkdir(mode=0o700)
        files = {}
        for key, version in labels.items():
            name = f"{key}.png"
            files[name] = _encode(versions[version], package / name, work=True)
            if names:
                (package / key).mkdir(mode=0o700)
                for view in names:
                    name = f"{key}/{view}.png"
                    files[name] = _encode(views[version][view], package / name, work=True)
                os.utime(package / key, (EPOCH, EPOCH))
        for index, source in enumerate(sources, 1):
            name = f"ref/{index:03d}.png"
            files[name] = _encode(source, package / name, work=False)
        for folder in (package / "ref", package):
            os.utime(folder, (EPOCH, EPOCH))
        _check(package, labels, files, names)
        record = {"labels": labels, "files": files}
        record["sha256"] = _seal(record)
        with mapping.open("x", encoding="utf-8") as out:
            mapping.chmod(0o600)
            json.dump(record, out, ensure_ascii=False, indent=2)
            out.write("\n")
    except BaseException:
        # 只撤销本次独占新建的输出。读取错误不应留下可派发的半个包。
        shutil.rmtree(package)
        raise
    return record
