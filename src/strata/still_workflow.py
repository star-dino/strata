"""宿主上的静帧适配。流程只复用作者接口，审核包保持独立。"""
from argparse import Namespace
from datetime import datetime
from pathlib import Path
import tempfile

from . import casefiles, catalog, checkpoint, codex, jobs, pipeline, usage
from .files import copy_files, manifest, read, require, sha
from .still import HANDOFF, VERSIONS


def _case(run, pins):
    case = casefiles.load_case(run)
    packs = {p["name"]: catalog._digest(p) for p in case.get("capabilities", [])}
    expected, exact = pins
    require(expected == packs if exact else expected.items() <= packs.items(), "工单缺少锁定的能力包或版本不符")
    return case, packs


def _time(value):
    return datetime.fromisoformat(value).timestamp() if value else None


def exclusive(run):
    require(run.resolve() == run and (run / "case.json").is_file(), "需要原静帧工单")
    return pipeline.exclusive(run)


def check_closure(run, receipt, close_interrupted):
    """首试中断后仍可追加一次恢复。提前入账会使恢复后的整本账无法复核。"""
    attempts = receipt["attempts"]
    interrupted = len(attempts) == 1 and attempts[0]["state"] == "interrupted"
    if close_interrupted:
        require(interrupted, "仅能明确封存尚未恢复的首次中断")
        jobs.check_unsubmitted(run / VERSIONS[0], casefiles.load_case(run), first_only=True)
    else:
        require(not interrupted, "首次中断待恢复，放弃恢复时使用 collect --close-interrupted")


def receipt(run, upstream, pins, archive=None, *, failed=False):
    case, packs = _case(run, pins)
    version = run / VERSIONS[0]
    job = version / "author"
    require(not version.is_symlink(), "作者版本不能是链接")
    attempts = usage.collect(job, "author", case, archive=archive)["attempts"]
    clock = read(job / "clock.json")
    runtime = case["runtime"]
    rows = []
    for item in attempts:
        i = item["attempt"]
        status = read(job / i / "status.json")
        probe = read(job / f"probe-{i}.json")
        row = {k: item[k] for k in ("ok", "state", "events_sha256", "elapsed_seconds",
                                     "uncached_input_tokens", "cached_input_tokens", "output_tokens",
                                     "commands", "model_evidence")}
        rows.append(dict(row, started_at=_time(status.get("started_at")), finished_at=_time(status.get("finished_at")),
                         harness_sha256=probe.get("harness_sha256"),
                         harness_version=codex.observed_version(probe.get("observed", [])),
                         model_reported=status.get("models") or None))
    task = read(version / "task.json")
    incoming = {}
    if "checkpoint" in task:
        _, incoming = checkpoint.draft_files(run, case, version / "seed", frozen=task["checkpoint"])
    require(incoming == (upstream["files"] if upstream else {}), "实际接收的源码或交接与上游不符")
    artifact, files = None, {}
    if rows[-1]["ok"] and not (failed and not (version / "snapshot.json").exists()):
        # 必须已有正式快照。回查不能从可变工作树补造交付。
        require((version / "snapshot.json").is_file() and (version / "snapshot").is_dir(), "尚未冻结交付")
        author, _ = jobs.checked_attempts(job, "author", case, archive=archive)
        record = casefiles.snapshot(version, run / "work" / version.name, case["size"], author,
                                    checkpoint=task.get("checkpoint"))
        artifact = sha(version / "snapshot.json")
        files = {k: v for k, v in record["files"].items() if k.startswith("src/")}
        if "handoff" in record:
            files[HANDOFF] = record["handoff"]
    environment = dict(base_sha256=clock.get("base_sha256"), prepared_base_sha256=case.get("base_sha256"),
                       harness="codex",
                       model_requested=runtime["model"], effort=runtime["effort"],
                       blender_sha256=case["blender_sha256"], budget_seconds=clock["limit"],
                       layerfs={k: v for k, v in runtime.get("layerfs", {}).items() if k != "binary"} or None)
    return dict(case_sha256=sha(run / "case.json"), brief_sha256=case.get("brief_sha256"),
                delivery_sha256=case.get("delivery_sha256"), checkpoint=task.get("checkpoint"),
                artifact=artifact, files=files, environment=environment, attempts=rows, packs=packs)


def draft(run, previous, pins, dry_run):
    """从已核验的快照建临时检查点，再交给原 draft 冻结。只传源码和作者备注。"""
    case, _ = _case(run, pins)
    require(not (run / VERSIONS[0]).exists(), "流程初稿需要尚未派发的工单")
    with tempfile.TemporaryDirectory() as directory:
        stage = None
        if previous:
            version = Path(previous["run"]) / VERSIONS[0]
            receipt = previous["receipt"]
            require(sha(version / "snapshot.json") == receipt["artifact"], "上游版本已变化")
            work = Path(directory) / "source"
            files = receipt["files"]
            copy_files(version / "snapshot", work, files.keys() - {HANDOFF})
            if HANDOFF in files:
                copy_files(version / "handoff", work, [HANDOFF])
            require(manifest(work) == files, "上游源码或交接已变动")
            stage = Path(directory) / "stage"
            checkpoint.capture(Namespace(operation="save", run=run, work=str(work), stage=stage,
                                         note="Workflow source handoff", parent=None, study=None, study_root=None))
            require(checkpoint.draft_files(run, case, stage)[1] == files, "冻结交接失败")
        if dry_run:
            return pipeline.author(run, case, VERSIONS[0], stage=stage, dry_run=True)
        require(not (run / VERSIONS[0]).exists() and casefiles.load_case(run) == case, "启动前工单变化")
        pipeline.author(run, case, VERSIONS[0], stage=stage)


def preflight(run, pins):
    _case(run, pins)
    require(not (run / VERSIONS[0]).exists(), "流程初稿需要尚未派发的工单")
