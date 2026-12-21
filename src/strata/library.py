"""仓外静帧资料库。只读已有交付，人评单独追加。"""
from argparse import ArgumentTypeError
import json
from pathlib import Path
import time

from .casefiles import VERSIONS, copy_files, read, require, save, sha, staging
from .isolation import REPO
from .tools.image import read_still

IMAGE = "snapshot/render.png"
DECISION = "decision.json"


def location(root, name, leaf):
    require(name.strip() and Path(name).name == name and name != "..", "作品名请用单个目录名")
    folder = root / name / leaf
    require(folder.resolve() == folder and not folder.is_relative_to(REPO)
            and not any((p / "case.json").is_file() for p in (folder, *folder.parents)),
            "资料库须在源码和工单之外，条目不能是链接")
    return folder


def entry(root, name, version):
    require(version in VERSIONS, "请选择工单中的 v0、v1 或 v2 目录")
    return location(root, name, version)


def pin(root, name, source, digest):
    """只保存作品起点的本地引用，不签发审核结论。"""
    folder = location(root, name, "base")
    require(not source.is_symlink(), "底模不能是链接")
    source = source.resolve()
    require(sha(source) == digest, "底模与指定摘要不符")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with staging(folder) as temp:
        save(temp / "source.json", {"name": name, "path": str(source), "sha256": digest})
    print(f"已登记底模引用 {folder}")


def locate(root, name):
    record = read(location(root, name, "base") / "source.json")
    path = Path(record["path"])
    require(record["name"] == name and path.is_absolute() and path.resolve() == path
            and sha(path) == record["sha256"], "底模名称、路径或摘要不符")
    return record


def add(root, name, source):
    require(not source.is_symlink() and not (source / "snapshot").is_symlink(), "交付目录不能是链接")
    source = source.resolve()
    folder = entry(root, name, source.name)
    files = {key: sha(source / key) for key in (IMAGE, DECISION)}
    decision = read(source / DECISION)
    snapshot = read(source / "snapshot.json")
    require(decision["version"] == source.name and decision["state"] in ("accepted", "revise", "incomplete")
            and decision["snapshot"] == sha(source / "snapshot.json")
            and snapshot["case"] == sha(source.parent / "case.json"), "工单、快照与裁决不符")
    require(files[IMAGE] == snapshot["files"]["render.png"], "原图与快照清单不符")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with staging(folder) as temp:
        copy_files(source, temp, files)
        require(all(sha(temp / key) == digest for key, digest in files.items()), "存入期间交付变动")
        save(temp / "entry.json", {"name": name, "version": source.name,
                                   "source": str(source / DECISION), "files": files})
    print(f"已存入 {folder}")


def load(folder):
    record = read(folder / "entry.json")
    require((record["name"], record["version"]) == (folder.parent.name, folder.name), "作品名或版本不符")
    require(not (folder / "snapshot").is_symlink(), "原图目录不能是链接")
    files = record.pop("files")
    for key in (IMAGE, DECISION):
        require(sha(folder / key) == files[key], f"资料库副本已变动 {folder / key}")
    return {**record, "state": read(folder / DECISION)["state"],
            "image": str(folder / IMAGE), "decision": str(folder / DECISION)}


def _comparison(folder, version, digest):
    """按该轮匿名主图的内容还原指代，不信任展示名或其他轮次的编号。"""
    require(version in VERSIONS[1:], "请选择比较轮次 v1 或 v2")
    prior = VERSIONS[VERSIONS.index(version) - 1]
    pair = {prior, version}
    require(folder.name in pair, "所记版本未参加这轮比较")
    other = prior if folder.name == version else version
    load(entry(folder.parent.parent, folder.parent.name, other))
    current, previous = folder.parent / version, folder.parent / prior
    decision = read(current / DECISION)
    labels = decision["labels"]
    require(decision["version"] == version and decision["previous"] == sha(previous / DECISION)
            and set(labels) == {"A", "B"} and set(labels.values()) == pair,
            "资料库中的两版与比较记录不符")
    files = decision["packages"]["compare"]
    matches = [key for key in labels if files[key + ".png"] == digest]
    require(len(matches) == 1, "展示图须唯一匹配该轮匿名主图，请检查原文件与比较轮次")
    label = matches[0]
    require(labels[label] == folder.name, "展示图与要记录的版本不符")
    return {"round": version, "label": label, "sha256": digest, "other_version": other,
            "decision_sha256": sha(current / DECISION)}


def note(root, args):
    folder = entry(root, args.name, args.version)
    load(folder)
    feedback = ({"paraphrase": args.text, "source": args.paraphrase_from}
                if args.paraphrase_from else {"quote": args.text})
    for key in ("part", "score", "reason", "adoption"):
        value = getattr(args, key)
        if value is not None:
            feedback[key] = value
    if args.shown:
        require(len(args.shown) == 1, "--shown 不能重复")
        version, image = args.shown[0]
        path = Path(image).expanduser()
        feedback["shown"] = _comparison(folder, version, sha(path))
        original = read_still(folder / IMAGE)
        require(read_still(path, original.size).tobytes() == original.tobytes(), "展示图像素与所记版本不符")
    save(folder / f"note-{time.time_ns()}.json", feedback)
    print(f"已记录 {args.name} {args.version} 的人评")


def find(root, keyword):
    require(root.is_dir(), f"找不到资料库 {root}")
    keyword = keyword.casefold()
    for path in sorted(root.glob("*/v*/entry.json")):
        folder = entry(root, path.parent.parent.name, path.parent.name)
        feedback = [read(p) for p in sorted(folder.glob("note-*.json"))]
        terms = [folder.parent.name]
        for item in feedback:
            terms.extend(item.get(key, "") for key in ("part", "quote", "paraphrase", "reason", "adoption"))
        if any(keyword in term.casefold() for term in terms):
            record = load(folder)
            for item in feedback:
                if "shown" in item:
                    shown = item["shown"]
                    require(_comparison(folder, shown["round"], shown["sha256"]) == shown,
                            "人评所指的比较记录已变动")
            yield {**record, "feedback": feedback}


def nonempty(text):
    if not text.strip():
        raise ArgumentTypeError("请填写非空文本")
    return text


def configure(parser):
    commands = parser.add_subparsers(dest="action", required=True)
    store = commands.add_parser("add", help="存入已审核的静帧版本")
    record = commands.add_parser("note", help="追加一条人评")
    search = commands.add_parser("find", help="按作品名或人评关键词查找")
    link = commands.add_parser("pin", help="按已确认的 SHA-256 登记底模引用，不作审核")
    lookup = commands.add_parser("locate", help="按名称取回并校验底模引用")
    link.add_argument("library", type=Path)
    link.add_argument("name", help="包含版本的唯一名称")
    link.add_argument("source", type=Path)
    link.add_argument("--sha256", required=True, help="已确认的文件摘要")
    lookup.add_argument("library", type=Path)
    lookup.add_argument("name")
    for command in (store, record, search):
        command.add_argument("library", type=Path, help="仓库和工单之外的资料库目录")
    for command in (store, record):
        command.add_argument("name", help="作品名")
    store.add_argument("source", type=Path, help="工单版本目录，如 run-001/v0")
    record.add_argument("version", choices=VERSIONS)
    record.add_argument("text", type=nonempty, help="原话，转述时须用 --paraphrase-from 注明出处")
    record.add_argument("--paraphrase-from", type=nonempty, help="转述出处")
    record.add_argument("--part", type=nonempty, help="局部关键词")
    record.add_argument("--score", type=nonempty, help="原评分，保留量表")
    record.add_argument("--reason", type=nonempty, help="理由")
    record.add_argument("--adoption", type=nonempty, help="实际采用情况")
    record.add_argument("--shown", nargs=2, action="append", metavar=("比较轮次", "匿名主图"),
                        help="按比较轮次和实际展示的原图核对所记版本，可改文件名")
    search.add_argument("keyword", type=nonempty)


def run(args):
    root = args.library.expanduser().resolve()
    if args.action == "pin":
        pin(root, args.name, args.source.expanduser(), args.sha256)
    elif args.action == "locate":
        print(json.dumps(locate(root, args.name), ensure_ascii=False, indent=2))
    elif args.action == "add":
        add(root, args.name, args.source.expanduser())
    elif args.action == "note":
        note(root, args)
    else:
        print(json.dumps(list(find(root, args.keyword)), ensure_ascii=False, indent=2))
