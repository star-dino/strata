"""主持端的两工单登记与派发前核对。不会改写任何作者输入。"""
from contextlib import ExitStack
import hashlib
from pathlib import Path
import time

from . import base, briefs, capabilities, checkpoint, isolation, layerfs, provenance
from .casefiles import load_case, manifest, read, require, save, sha, staging, visual_text

SIDES = ("baseline", "candidate")
LINK = "experiment.json"
SEAL = "requirements/plan.sha256"


def _paths(root, runs):
    paths = [*runs.values(), *([root] if root else [])]
    for path in paths:
        require(path.resolve() == path and not path.is_relative_to(isolation.REPO)
                and not any((p / "case.json").exists() or (p / "plan.json").exists()
                            for p in path.parents), "实验目录及两份工单须独立、在仓外且不经链接")
        require(sum(path.is_relative_to(p) for p in paths) == 1, "实验目录与工单不能重合或嵌套")


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _originals(run, case):
    files = {"brief.txt": case.get("brief_sha256")}
    if "delivery_sha256" in case:
        files["delivery.txt"] = case["delivery_sha256"]
    folder = run / "requirements"
    require(files["brief.txt"] and folder.is_dir() and manifest(folder) == files,
            "原始需求或交付说明缺失或变动，旧单只能用 observe 回看")
    require(visual_text(folder / "brief.txt", case["runtime"]["model"]) == case["goal"],
            "原始需求与画面目标不符")
    author = briefs.templates(scratch=case["asset"] is None)["author"]
    if "delivery.txt" in files:
        text = (folder / "delivery.txt").read_text(encoding="utf-8").strip()
        author += "\n" + text.replace("{", "{{").replace("}", "}}")
    author += capabilities.author_suffix(case.get("capabilities", []), case.get("style"))
    require(author == case["templates"]["author"], "作者模板含计划外改动")


def _difference(left, right):
    return sorted(k for k in left.keys() | right.keys()
                  if k not in left or k not in right or left[k] != right[k])


def _fixed(case):
    # 来源绝对路径不进入工作副本。核对挂载名、原图字节及底模摘要。
    data = dict(case)
    data.pop("origin", None)
    data["references"] = sorted(case["references"])
    data.pop("capabilities", None)
    data.pop("style", None)
    data["templates"] = {k: v for k, v in case["templates"].items() if k != "author"}
    return data


def _variation(left, right, plan):
    variable = plan["variable"]
    require(not plan["differing_fields"], f"非实验变量发生变化 {plan['differing_fields']}")
    files = plan["changed_files"]
    if variable == "repeat":
        require(not files and left.get("capabilities") == right.get("capabilities")
                and left.get("style") == right.get("style"), "同配置复作不允许选包变化")
        return
    kind, _, target = variable.partition(":")
    name, slash, filename = target.partition("/")
    require(name and ((kind == "pack" and not slash) or (kind == "file" and filename)),
            "变量应为 repeat、pack:包名 或 file:包名/文件名")
    require(files, "所选变量未改变任何作者文件")
    a, b = [c.get("capabilities", []) for c in (left, right)]
    others = [[r for r in rows if r["name"] != name] for rows in (a, b)]
    require(others[0] == others[1], "另一个能力包或顺序发生了变化")
    first, second = [next((r for r in rows if r["name"] == name), None) for rows in (a, b)]
    if first and second:
        require(a.index(first) == b.index(second) and first["kind"] == second["kind"]
                and first["bind"] == second["bind"] and left.get("style") == right.get("style"),
                "替换版本不能改变包类型、挂载顺序、风格入口或绑定")
    else:
        require((left.get("style") == right.get("style") or
                 {left.get("style"), right.get("style")} == {None, name}), "风格入口也变了")
    if kind == "file":
        require(first and second and files == [capabilities.prefix(first) + filename]
                and first["purpose"] == second["purpose"], "只允许指定包内的单个文件变化")


def _environment(case):
    require(base.identity() == case["base_sha256"], "基座已变动，请用建单时的基座")
    require(sha(Path(case["blender"]) / "blender") == case["blender_sha256"], "Blender 构建已变动")
    config = case["runtime"]
    if history := config.get("layerfs"):
        require(layerfs.release(history["binary"]) == history, "LayerFS 构建已变动")
    return isolation.runtime(config["codex"]) / "bin/codex"


def _entry(run, case):
    return {"run": str(run), "case_sha256": sha(run / "case.json"),
            "base_sha256": case.get("base_sha256"), "brief_sha256": case.get("brief_sha256"),
            "delivery_sha256": case.get("delivery_sha256"), "blender_sha256": case["blender_sha256"],
            "runtime": case["runtime"], "size": case["size"], "inputs": case["inputs"],
            "templates_sha256": capabilities._digest(case["templates"]),
            "capabilities": {r["name"]: capabilities._digest(r) for r in case.get("capabilities", [])}}


def _unused(run):
    require(not any((run / p).exists() or (run / p).is_symlink()
                    for p in ("v0", "work/v0", LINK, SEAL)), "严格实验须用尚未分配的两份新工单")


def _register(root, runs, plan):
    from .pipeline import exclusive

    with ExitStack() as locks, ExitStack() as rollback:
        if plan["mode"] == "controlled":
            for run in sorted(runs.values()):
                locks.enter_context(exclusive(run))
            for side, run in runs.items():
                _unused(run)
                require(sha(run / "case.json") == plan[side]["case_sha256"], "登记期间工单已变化")
        with staging(root) as temp:
            plan["created"] = time.time()
            save(temp / "plan.json", plan)
            digest = sha(temp / "plan.json")
            (temp / "plan.sha256").write_text(digest)
            if plan["mode"] == "controlled":
                # 不改建单时的清单。指针和独立封签都在作者工作区以外，任一残缺均拒派。
                for run in runs.values():
                    save(run / LINK, {"root": str(root), "sha256": digest})
                    rollback.callback((run / LINK).unlink)
                    with (run / SEAL).open("x") as seal:
                        rollback.callback((run / SEAL).unlink)
                        seal.write(digest)
        rollback.pop_all()


def _task_entry(run, case, stage, controlled):
    from .pipeline import _draft_task

    if controlled:
        _unused(run)
        _originals(run, case)
        task, seed = _draft_task(run, case, stage)
    else:
        require((run / "v0/author/1").is_dir(), "回顾只接受已有派发的工单")
        task = read(run / "v0/task.json")
        seed = {}
        if task.get("checkpoint"):
            _, seed = checkpoint.draft_files(run, case, run / "v0/seed", frozen=task["checkpoint"])
    return dict(checkpoint=task.get("checkpoint"), seed=seed,
                prompt_sha256=_hash(briefs.author_prompt(case, task, "{deadline}")))


def prepare(root, left, right, variable, stages=(None, None)):
    """root=None 只读预检，variable=None 仅作回顾。"""
    runs = dict(zip(SIDES, (left, right)))
    _paths(root, runs)
    controlled = variable is not None
    plan = {"format": 1, "mode": "controlled" if controlled else "observational", "variable": variable}
    a, b = cases = [load_case(r) for r in runs.values()]
    plan["differing_fields"] = _difference(_fixed(a), _fixed(b))
    if "runtime" in plan["differing_fields"]:
        plan["differing_fields"].remove("runtime")
        plan["differing_fields"].extend("runtime." + k for k in _difference(a["runtime"], b["runtime"]))
    if "environment" in plan["differing_fields"]:
        plan["differing_fields"].remove("environment")
        plan["differing_fields"].extend("environment." + k
                                        for k in _difference(a.get("environment") or {}, b.get("environment") or {}))
    plan["changed_files"] = _difference(capabilities.author_files(a), capabilities.author_files(b))
    for side, case, stage in zip(SIDES, cases, stages, strict=True):
        run = runs[side]
        plan[side] = {**_entry(run, case), **_task_entry(run, case, stage, controlled)}
    if controlled:
        _variation(a, b, plan)
        require(plan["baseline"]["seed"] == plan["candidate"]["seed"], "阶段源码或交接不同")
        cli = _environment(a)
        plan["codex_sha256"], plan["codex_version"] = sha(cli), provenance.binary_version(cli)
        plan["codex_flags"] = list(isolation.CODEX[1:])
    else:
        for field in ("seed", "prompt_sha256"):
            if plan["baseline"][field] != plan["candidate"][field]:
                plan["differing_fields"].append(field)
        plan["unverified"] = [key for key in ("brief_sha256", "base_sha256", "environment")
                              if not all(c.get(key) for c in cases)]
    if root:
        _register(root, runs, plan)
    return plan


def load(root, *, live=False, probe=None):
    digest = sha(root / "plan.json")
    require((root / "plan.sha256").read_text() == digest, "实验计划已变动")
    plan = read(root / "plan.json")
    require(plan["format"] == 1 and plan["mode"] in ("controlled", "observational"), "未知实验类型")
    runs = {s: Path(plan[s]["run"]) for s in SIDES}
    _paths(root, runs)
    cases = {s: load_case(r) for s, r in runs.items()}
    for side, run in runs.items():
        case = cases[side]
        require(_entry(run, case).items() <= plan[side].items(), "登记后工单已变动")
        if plan["mode"] == "controlled":
            require(read(run / LINK) == {"root": str(root), "sha256": digest}
                    and not (run / SEAL).is_symlink() and (run / SEAL).read_text() == digest, "实验登记与工单不符")
            original = run / "requirements"
            expected = {"brief.txt": case["brief_sha256"], "plan.sha256": sha(run / SEAL)}
            if "delivery_sha256" in case:
                expected["delivery.txt"] = case["delivery_sha256"]
            require(manifest(original) == expected, "实验原文已变动")
        else:
            task = _task_entry(run, case, None, False)
            require(task.items() <= plan[side].items(), "回顾登记后任务或起点发生变化")
    if (live or probe is not None) and plan["mode"] == "controlled":
        # 只核对已登记的摘要，避免在宿主上运行被替换的执行端。
        codex_sha = sha(_environment(cases["baseline"]))
        require(codex_sha == plan["codex_sha256"], "Codex 构建已变动")
        if probe is not None:
            require(probe.get("harness_sha256") == codex_sha, "Codex 隔离探针与登记构建不符")
    return plan, runs, cases


def verify_task(item, case, task):
    require(task.get("checkpoint") == item["checkpoint"]
            and _hash(briefs.author_prompt(case, task, "{deadline}")) == item["prompt_sha256"],
            "实际作者任务或阶段快照与预案不符")


def guard(run, case, task, *, probe=None):
    """已登记的初稿及其常规审核在每次实派发前复核预案。"""
    link = run / LINK
    if not link.exists() and not link.is_symlink():
        require(not (run / SEAL).exists() and not (run / SEAL).is_symlink(), "实验登记指针缺失")
        return None
    pointer = read(link)
    plan, runs, cases = load(Path(pointer["root"]), live=True, probe=probe)
    require(plan["mode"] == "controlled" and run in runs.values(), "工单未登记在该实验")
    side = next(s for s in SIDES if runs[s] == run)
    require(case == cases[side], "已加载工单与登记内容不符")
    verify_task(plan[side], case, task)
    return pointer["sha256"]
