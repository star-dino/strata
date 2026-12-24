"""跨工单 v0 匿名比较。仅主持端持有两份原件的身份和比对结果。"""
from . import briefs, dispatch, isolation, jobs, review_views, reviews
from .casefiles import load_case, read, require, save, sha
from .dispatch.package import verify_reference


def _threads(folder, case, last):
    threads = [last["thread_id"]]
    if (folder / "2").exists():
        first = jobs.check_attempt(folder, folder / "1", folder.name, case)
        if first["thread_id"]:
            threads.insert(0, first["thread_id"])
    return threads


def _independent(sources, extra=()):
    threads = [t for source in sources.values() for t in source["threads"]] + list(extra)
    require(len(threads) == len(set(threads)), "跨工单作者、盲审及其重试必须使用独立会话")


def _reference_files(case):
    return {name: case["inputs"][name] for name in case["references"]}


def _inputs(job, runs):
    left, right = runs.values()
    require(job.resolve() == job.absolute() and not job.is_relative_to(isolation.REPO)
            and all(not run.is_relative_to(job) and not job.is_relative_to(run) for run in runs.values())
            and left != right, "需要两个不同的工单和独立的仓外比较目录")
    cases, sources = {}, {}
    for side, run in runs.items():
        case = cases[side] = load_case(run)
        version = run / "v0"
        # verify_snapshot 在快照缺失时可以建档。比较时禁止回写源单。
        require((version / "snapshot.json").is_file() and (version / "snapshot").is_dir(),
                "跨工单比较需要已封存的初稿")
        author = reviews.verify_snapshot(version, case)
        require(not read(version / "task.json")["changes"], "初稿含额外画面需求变更")
        sources[side] = {"case": sha(run / "case.json"), "snapshot": sha(version / "snapshot.json"),
                         "threads": _threads(version / "author", case, author)}
    _independent(sources)
    a, b = cases.values()
    for key in ("goal", "size", "review_views", "review_camera_sha256"):
        require(a.get(key) == b.get(key), f"跨工单的画面目标、尺寸或审核机位不一致 {key}")
    for key in ("model", "effort", "codex", "review_seconds"):
        require(a["runtime"][key] == b["runtime"][key], f"跨工单审核配置不一致 {key}")
    require(briefs.review("compare", a, [], "") == briefs.review("compare", b, [], ""),
            "跨工单比较模板不一致")
    require(_reference_files(a) == _reference_files(b), "跨工单参考图或顺序不一致")
    if a.get("review_views"):
        require(a["blender_sha256"] == b["blender_sha256"]
                and all(a["inputs"][k] == b["inputs"][k] for k in review_views.TOOLS),
                "跨工单补渲环境不一致")
    return cases, sources


def _views(job, runs, cases, *, deadline=None, cancel=None):
    views = {}
    for side, run in runs.items():
        case = cases[side]
        if not case.get("review_views"):
            continue
        version = run / "v0"
        local = job / side
        original = version / "inspection-views"
        # 优先使用已核验的源单附图。独立补渲过的版本始终绑定其本地凭证。
        if not local.exists() and not local.is_symlink() and (original.exists() or original.is_symlink()):
            views[side] = review_views.verify(version, case)
        elif deadline is None:
            views[side] = review_views.verify(version, case, destination=local)
        else:
            local.mkdir(mode=0o700, exist_ok=True)
            views[side] = review_views.build(version, case, deadline, cancel, destination=local)
    return views


def _pictures(job, runs, case, views, *, prepare=False):
    package, mapping = job / "package", job / "private.json"
    paths = {side: run / "v0/snapshot/render.png" for side, run in runs.items()}
    inputs = runs["baseline"] / "input"
    if prepare:
        dispatch.pack(inputs / "ref", paths, package, mapping, views=views or None)
    record = dispatch.verify_pack(package, mapping, views=case.get("review_views", ()))
    require(set(record["labels"].values()) == set(runs), "跨工单标签不符")
    expected = {f"ref/{i:03d}.png": inputs / name for i, name in enumerate(sorted(case["references"]), 1)}
    for label, side in record["labels"].items():
        expected[f"{label}.png"] = paths[side]
        for name, path in views.get(side, {}).items():
            expected[f"{label}/{name}.png"] = path
    require(set(expected) == set(record["files"]), "跨工单审核输入不全")
    for name, source in expected.items():
        entry = record["files"][name]
        require(entry["source"] == str(source) and entry["source_sha256"] == sha(source),
                f"匿名标签和原档不符 {name}")
        verify_reference(package / name, entry, source=source)
    return record, {name: item["sha256"] for name, item in record["files"].items()}


def _collect(job, runs):
    cases, sources = _inputs(job, runs)
    require(read(job / "sources.json") == sources, "比较来源已变动")
    case = cases["baseline"]
    receipt, attempt = jobs.result(job, "compare", case)
    threads = _threads(job, case, receipt)
    _independent(sources, threads)
    deadline = jobs.deadline_for(job, "compare", case)
    prompt = briefs.review("compare", case, [], jobs.utc(deadline))
    require((attempt / "prompt.txt").read_text() == prompt, "跨工单比较请求已变动")
    checks = reviews.trace_checks(attempt, "compare")
    record, files = _pictures(job, runs, case, _views(job, runs, cases))
    marker = "STRATA_ISOLATED " + isolation.digest_files(files)
    require(read(job / f"probe-{attempt.name}.json")["marker"] == marker, "实挂比较文件不符")
    report = reviews.validate_report("compare", read(attempt / "answer.txt"), files)
    labels = record["labels"]
    return {
        "state": "incomplete" if report["gaps"] else "complete",
        "sources": sources, "mapping_sha256": record["sha256"], "labels": labels,
        "report": report, "checks": checks, "threads": threads,
        "findings": [dict(row, version=labels[row["file"][0]]) for row in report["findings"]],
        "receipt": {k: receipt[k] for k in ("thread_id", "model_evidence", "elapsed_seconds", "sha256")},
    }


def verify(root, left, right):
    """只读复算，拒绝来源调换或缺少结果。"""
    job = root / "compare"
    result = _collect(job, {"baseline": left, "candidate": right})
    require(read(job / "result.json") == result, "跨工单比较结果与原始证据不符")
    return result


def compare(root, left, right):
    """由主持端在独占锁内调用。旧尝试遵循原时限，只对暂态故障重试。"""
    job = root / "compare"
    result_path = job / "result.json"
    if result_path.exists() or result_path.is_symlink():
        return verify(root, left, right)
    runs = {"baseline": left, "candidate": right}
    cases, sources = _inputs(job, runs)
    case = cases["baseline"]
    if not job.exists():
        job.mkdir(mode=0o700, parents=True)
        save(job / "sources.json", sources)
    require(read(job / "sources.json") == sources, "不能更换比较来源")
    with dispatch.interruptible() as cancel:
        build = not any((job / name).exists() for name in
                        ("package", "private.json", "1", "2", "probe-1.json", "probe-2.json"))
        clock = jobs.new_job if build else jobs.deadline_for
        deadline = clock(job, "compare", case)
        views = _views(job, runs, cases, deadline=deadline if build else None, cancel=cancel)
        _, files = _pictures(job, runs, case, views, prepare=build)
        prompt = briefs.review("compare", case, [], jobs.utc(deadline))
        jobs.launch(job, "compare", job / "package", case, prompt, deadline, cancel, expected=files)
    result = _collect(job, runs)
    save(result_path, result)
    return result
