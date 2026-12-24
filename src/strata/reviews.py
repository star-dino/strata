"""独立审核、证据复算、收齐意见后解盲与交接。"""
from concurrent.futures import ThreadPoolExecutor
import json
import time

from . import briefs
from . import capabilities
from . import checkpoint
from . import dispatch
from . import inspection
from . import isolation
from . import jobs
from .casefiles import author_files, snapshot
from .files import manifest, read, require, save, sha
from .dispatch.package import verify_source
from .still import RENDER, VERSIONS, assess, roles, validate_report


def paired(version, role):
    paths = {version.name: version / "snapshot" / RENDER}
    if role == "compare":
        before = VERSIONS[VERSIONS.index(version.name) - 1]
        paths[before] = version.parent / before / "snapshot" / RENDER
    return paths


def additional_views(version, role, case):
    if not case.get("review_views"):
        return None
    from . import review_views
    return {v: review_views.verify(version.parent / v, case) for v in paired(version, role)}


def pictures(version, role, case):
    job = version / role
    return verify_pictures(job, case, paired(version, role), version.parent / "input",
                           additional_views(version, role, case) or {})


def verify_pictures(job, case, paths, inputs, views):
    """对照获准原图核对每个匿名文件，包括只审主图时的像素。"""
    work = job / "package"
    record = dispatch.verify_pack(work, job / "private.json", views=case.get("review_views", ()))
    require(set(record["labels"].values()) == set(paths), "版本配对不符")
    expected = {f"ref/{i:03d}.png": inputs / name for i, name in enumerate(sorted(case["references"]), 1)}
    for label, version in record["labels"].items():
        expected[f"{label}.png"] = paths[version]
        for name, path in views.get(version, {}).items():
            expected[f"{label}/{name}.png"] = path
    require(set(expected) == set(record["files"]), "审核输入不全")
    for name, source in expected.items():
        entry = record["files"][name]
        require(entry["source"] == str(source) and entry["source_sha256"] == sha(source),
                f"匿名标签和原档不符 {name}")
        verify_source(source, entry)
    return record


def send_review(version, role, case, cancel):
    folder = version / role
    deadline = jobs.new_job(folder, role, case)
    work = folder / "package"
    if role == "engineering":
        expected = inspection.build_package(version, case, deadline, cancel)
    else:
        mapping = folder / "private.json"
        if not work.exists() and not (folder / "1").exists():
            dispatch.pack(version.parent / "input/ref", paired(version, role), work, mapping,
                          views=additional_views(version, role, case))
        record = pictures(version, role, case)
        expected = {k: v["sha256"] for k, v in record["files"].items()}
    task = read(version / "task.json")
    prompt = briefs.review(role, case, task["changes"], jobs.utc(deadline))
    peers = [version / other for other in roles(version) if other != role]
    jobs.launch(folder, role, work, case, prompt, deadline, cancel, expected=expected, peers=peers)


def trace_checks(attempt, role):
    viewed = commands = 0
    with (attempt / "run.events.jsonl").open("rb") as stream:
        for line in stream:
            event = json.loads(line)
            if event["type"] == "item.completed":
                item = event["item"]
                viewed += item.get("tool") == "view_image"
                commands += item["type"] == "command_execution" and item.get("exit_code") == 0
    require(commands if role == "engineering" else viewed, f"{role} 缺少实际检查的事件")
    return {"view_image": viewed, "successful_commands": commands}


def verify_author_inputs(version, case, attempt):
    """比对作者首次挂载和实际提示，不对派发结论或交付作判断。"""
    task = read(version / "task.json")
    inputs = {**case["inputs"], **capabilities.author_files(case)}
    if "checkpoint" in task:
        require(version.name == VERSIONS[0] and task["checkpoint"], "初稿起点记录无效")
        _, files = checkpoint.draft_files(version.parent, case, version / "seed", frozen=task["checkpoint"])
        inputs.update(files)
    else:
        seed = version / "seed"
        require(not seed.exists() and not seed.is_symlink(), "存在未登记的初稿起点")
    if version.name != VERSIONS[0]:
        previous = version.parent / VERSIONS[VERSIONS.index(version.name) - 1]
        inputs.update(author_files(previous))
    require(read(version / "author/probe-1.json")["marker"] ==
            "STRATA_ISOLATED " + isolation.digest_files(inputs), "作者起始挂载与冻结清单不符")
    deadline = jobs.deadline_for(version / "author", "author", case)
    prompt = briefs.author_prompt(case, task, jobs.utc(deadline))
    require((attempt / "prompt.txt").read_text() == prompt, "作者交接和实际请求不符")
    return task


def verify_snapshot(version, case):
    author, attempt = jobs.result(version / "author", "author", case)
    task = verify_author_inputs(version, case, attempt)
    require((version / "snapshot.json").is_file() and (version / "snapshot").is_dir(), "尚未冻结交付")
    snapshot(version, version.parent / "work" / version.name, case["size"], author,
             checkpoint=task.get("checkpoint"))
    return author


def collect(version, case):
    author = verify_snapshot(version, case)
    previous = None
    if version.name != VERSIONS[0]:
        previous = version.parent / VERSIONS[VERSIONS.index(version.name) - 1]
        previous_decision = verify_decision(previous, case)
    receipts = {"author": author}
    reports, checks, packages = {}, {}, {}
    task = read(version / "task.json")
    for role in roles(version):
        job = version / role
        receipt, attempt = jobs.result(job, role, case)
        receipts[role] = receipt
        deadline = jobs.deadline_for(job, role, case)
        prompt = briefs.review(role, case, task["changes"], jobs.utc(deadline))
        require((attempt / "prompt.txt").read_text() == prompt, "审核工单不符")
        checks[role] = trace_checks(attempt, role)
        if role == "engineering":
            files = inspection.verify_package(version, case)
        else:
            files = manifest(job / "package")
        require(read(job / f"probe-{attempt.name}.json")["marker"] ==
                "STRATA_ISOLATED " + isolation.digest_files(files), "实挂审核文件不符")
        packages[role] = files
        reports[role] = validate_report(role, read(attempt / "answer.txt"), files)
    # 旧裁决只登记各角色终次线程，不能在回查时改变已封存的列表。
    if "session_sha256" in author:
        threads = [t for role in receipts for t in jobs.thread_ids(version / role)]
    else:
        threads = [r["thread_id"] for r in receipts.values()]
    if previous:
        threads += previous_decision["threads"]
    require(len(threads) == len(set(threads)), "派发会话重复，无法证明独立")
    # 仅在全部独立报告有效时将别名映射用于判定。
    maps = {role: pictures(version, role, case) for role in roles(version) if role != "engineering"}
    labels = maps["compare"]["labels"] if previous else {}
    reproduction = read(version / "engineering/package/comparison.json")
    limit = case["runtime"].get("max_channel_delta")
    return {
        **({"max_channel_delta": limit} if limit is not None else {}),
        "version": version.name, "snapshot": sha(version / "snapshot.json"),
        **({"inspection_views": sha(version / "inspection-views/receipt.json")}
           if case.get("review_views") else {}),
        "previous": sha(previous / "decision.json") if previous else None,
        "receipts": {role: {k: r[k] for k in ("thread_id", "model_evidence", "elapsed_seconds", "sha256")}
                     for role, r in receipts.items()},
        "threads": threads, "reports": reports, "checks": checks, "packages": packages,
        "mappings": {role: m["sha256"] for role, m in maps.items()},
        "labels": labels, "reproduction": reproduction,
        **assess(reports, labels, version.name, reproduction=reproduction, limit=limit),
    }


def verify_decision(version, case):
    decision = read(version / "decision.json")
    require(collect(version, case) == decision, "原始证据与裁决记录不一致")
    return decision


def feedback(decision, change):
    note = ["Work from the supplied previous source and scene in a new session.",
            "The visual brief includes an explicit requirement change." if change else
            "Repair the following reproducible issues. Preserve strengths. Minor notes are optional."]
    for role, report in decision["reports"].items():
        note.append(role + ":")
        if role == "compare":
            label = next(k for k, v in decision["labels"].items() if v == decision["version"])
            note.append(f"{label}.png is your starting render.png. The other label denotes the earlier image.")
        elif role == "visual":
            note.append("A.png is your starting render.png.")
        for item in decision["issues"]:
            if item["role"] != role:
                continue
            path = item["file"]
            if role != "engineering":
                path = "render.png" if "/" not in path else "inspection view " + path.split("/", 1)[1]
            if path in inspection.CHECKS:
                path += " (audit copy only)"
            note.append(f"- {item['severity']} {path} — {item['detail']}")
        note.extend(f"- Preserve: {text}" for text in report["keep"])
    return "\n".join(note)


def summary(decision):
    state = {"accepted": "通过", "revise": "需返修", "incomplete": "缺证，未通过"}[decision["state"]]
    lines = [f"# {decision['version']}　{state}", "",
             "[原图](snapshot/render.png) · [场景](snapshot/scene.blend) · [清单](snapshot.json) · [完整记录](decision.json)"]
    if "inspection_views" in decision:
        lines.append("[补渲视角](inspection-views/views/) · [补渲记录](inspection-views/receipt.json)")
    names = {"visual": "视觉", "engineering": "工程", "compare": "匿名比较"}
    for role, report in decision["reports"].items():
        lines += ["", f"## {names[role]}", "", report["summary"], ""]
        for row in report["findings"]:
            alias = decision["labels"].get(row["file"][0], "") if role == "compare" else ""
            lines.append(f"- {row['severity']} {row['file']} {alias}　{row['detail']}")
        lines += [f"- 保留　{s}" for s in report["keep"]]
        lines += [f"- 缺证　{s}" for s in report["gaps"]]
    if decision["labels"]:
        lines += ["", "解盲结果为 " + "，".join(f"{k} 对应 {v}" for k, v in decision["labels"].items())]
    lines += ["", "## 会话与工程证据", ""]
    for role, receipt in decision["receipts"].items():
        lines.append(f"- {role}　{receipt['model_evidence']}，{receipt['elapsed_seconds']:.1f} 秒，`{receipt['thread_id']}`")
    if "max_channel_delta" in decision:
        lines.append(f"- 复渲与重建允许的最大通道差 {decision['max_channel_delta']}/255")
        for issue in decision["issues"]:
            if issue.get("source") == "reproduction":
                lines.append(f"- P1　{issue['file']} 通道差超限，需返修")
    for name, stats in decision["reproduction"].items():
        lines.append(f"- {name}　{stats['changed_pixels']} 个像素不同，最大通道差 {stats['max_channel_delta']}/255")
    return "\n".join(lines) + "\n"


def review(version, case):
    if (version / "decision.json").exists():
        decision = verify_decision(version, case)
    else:
        verify_snapshot(version, case)
        if version.name != VERSIONS[0]:
            verify_decision(version.parent / VERSIONS[VERSIONS.index(version.name) - 1], case)
        with dispatch.interruptible() as cancel, ThreadPoolExecutor(max_workers=3) as pool:
            if case.get("review_views"):
                from . import review_views
                review_views.build(version, case, time.time() + jobs.limit("visual", case), cancel)
            futures = [pool.submit(send_review, version, role, case, cancel) for role in roles(version)]
            for future in futures:
                future.result()
        decision = collect(version, case)
        save(version / "decision.json", decision)
    path = version / "result.md"
    if not path.exists():
        with path.open("x") as stream:
            stream.write(summary(decision))
    require(path.read_text() == summary(decision), "汇总文本与原始裁决不一致")
    print(f"{decision['state']}　{path}")
    require(decision["state"] != "incomplete", "有实质证据缺口")
