"""只读校验明列文件和绑定摘要，打包或列举时不加载工单、执行器和图像依赖。"""
import hashlib
import json
import os
from pathlib import Path
import re

from .files import copy_files, manifest, read, require, save, sha, staging

REPO = Path(__file__).resolve().parents[2]
KINDS = {"tool": "README.md", "skill": "SKILL.md", "guide": "README.md"}
DOCS = {".md", ".png", ".jpg", ".jpeg"}
CODE = {".py", ".json", ".yaml", ".yml"}


def _ordinary(path):
    require(path.resolve() == Path(os.path.abspath(path)) and path.is_dir(),
            f"需要不经链接的独立目录 {path}")


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False).encode()).hexdigest()


def _file(name, kind):
    p = Path(name)
    require(p.parts and not p.is_absolute() and name == p.as_posix()
            and all(not s.startswith(".") and re.fullmatch(r"[\w -][\w .-]*", s) for s in p.parts)
            and p.suffix.lower() in (DOCS if kind == "guide" else DOCS | CODE)
            and p.name.lower() not in {"agents.md", "auth.json", "case.json", "private.json",
                                       "request.json", "decision.json", "status.json", "snapshot.json"}
            and not re.search(r"credentials|secrets?", name, re.I),
            f"能力文件越界或类型不支持 {name}")


def validate(record):
    require(isinstance(record, dict) and set(record) == {"name", "kind", "files", "bind", "purpose"},
            "能力清单字段不符")
    name, kind, files = record["name"], record["kind"], record["files"]
    require(isinstance(name, str) and re.fullmatch("[a-z][a-z0-9-]{0,62}", name), "能力名称无效")
    require(isinstance(kind, str) and kind in KINDS
            and isinstance(record["purpose"], str) and record["purpose"].strip(),
            "请说明能力类型和适用场景")
    require(isinstance(files, dict) and KINDS[kind] in files, f"缺少入口 {KINDS[kind]}")
    for key in files:
        _file(key, kind)
    require(isinstance(record["bind"], dict) and all(
        isinstance(k, str) and re.fullmatch(r"[\w-][\w.-]*(?:/[\w-][\w.-]*)*", k)
        for k in record["bind"]), "绑定须使用规范的输入相对路径")
    for value in (*files.values(), *record["bind"].values()):
        require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "需要 SHA-256 摘要")


def pack(source, dest, name, kind, purpose, names, bindings):
    _ordinary(source)
    require(not dest.resolve().is_relative_to(REPO) and not dest.resolve().is_relative_to(source.resolve()),
            "能力包请放在仓库和来源目录外")
    require(len(names) == len(set(names)) and len(dict(bindings)) == len(bindings), "重复文件或绑定")
    files = {}
    for key in sorted(names):
        _file(key, kind)
        p = source / key
        require(p.resolve() == source.resolve() / key and p.is_file() and p.stat().st_nlink == 1,
                f"不接受链接或特殊文件 {key}")
        files[key] = sha(p)
    record = dict(name=name, kind=kind, purpose=purpose, files=files, bind=dict(bindings))
    validate(record)
    with staging(dest) as temp:
        copy_files(source, temp / "payload", files)
        save(temp / "manifest.json", record)
        require(inspect(temp) == record, "打包期间有变化")
    return _digest(record)


def inspect(folder):
    _ordinary(folder)
    record = read(folder / "manifest.json")
    validate(record)
    expected = {"manifest.json": sha(folder / "manifest.json"),
                **{"payload/" + k: v for k, v in record["files"].items()}}
    require(manifest(folder) == expected and all((folder / k).stat().st_nlink == 1 for k in expected),
            f"包内有额外、缺失或变动的文件 {folder}")
    return record


def mismatches(record, inputs):
    return [key for key, digest in record["bind"].items() if inputs.get(key) != digest]


def configure(sub):
    add = sub.add_parser("pack", help="按明确的文件名单生成独立作者包")
    add.add_argument("source", type=Path)
    add.add_argument("dest", type=Path)
    add.add_argument("--name", required=True)
    add.add_argument("--kind", choices=KINDS, required=True)
    add.add_argument("--purpose", required=True, help="供选包人查阅，不进入作者工作区")
    add.add_argument("--file", action="append", required=True, dest="names", help="包内相对路径，可重复")
    add.add_argument("--bind", action="append", nargs=2, default=[], metavar=("INPUT", "SHA256"))
    listing = sub.add_parser("list", help="检查父目录下的能力包并列出用途和摘要")
    listing.add_argument("catalog", type=Path)
    listing.add_argument("--for-run", type=Path, help="只读检查在指定工单的选取情况与输入错配")


def run(args, *, inputs=None, chosen=()):
    if args.action == "pack":
        print(pack(args.source, args.dest, args.name, args.kind, args.purpose, args.names, args.bind))
        return
    require(args.action == "list" and (not args.for_run or inputs is not None),
            "请先加载指定工单")
    _ordinary(args.catalog)
    result = []
    for p in sorted(args.catalog.glob("*/manifest.json")):
        record = inspect(p.parent)
        row = {**record, "directory": str(p.parent), "files": len(record["files"]),
               "sha256": _digest(record)}
        if inputs is not None:
            row.update(selected=record in chosen, mismatches=mismatches(record, inputs))
        result.append(row)
    print(json.dumps(result, indent=2, ensure_ascii=False))
