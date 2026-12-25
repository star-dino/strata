"""按工作树中的实际文件记录运行版本，仓外交付只使用显式清单。"""
import hashlib
import shutil

from .isolation import REPO, digest_files

# 旧工单使用这套完整文件名核对冻结副本。新增运行文件只加入 RUNTIME。
STILL_RUNTIME = ("strata", "src/cli.py", "src/run.py", *(
    "src/strata/" + name for name in """
    __init__.py base.py briefs.py capabilities.py casefiles.py checkpoint.py controller.py inspection.py
    layerfs.py layerfs_gate.py layerfs_worker.py layerfs-worker.sh layerfs-hooks.json
    isolation.py jobs.py library.py pipeline.py report.schema.json review_views.py reviews.py sandbox.sh settings.py
    core/AGENTS.template.md core/TOOLS.template.md
    dispatch/__init__.py dispatch/events.py dispatch/package.py dispatch/runner.py
    tools/README.md tools/blender.sh tools/geometry.py tools/image.py tools/scene.py
    """.split()
))
LEGACY_RUNTIME = (*STILL_RUNTIME, *("src/strata/" + name for name in (
    "cross_review.py", "experiment.py", "provenance.py", "trials.py", "usage.py"
)))
WORKFLOW_RUNTIME = (*LEGACY_RUNTIME, *("src/strata/" + name for name in (
    "catalog.py", "codex.py", "files.py", "steps.py", "still.py", "workflow.py", "still_workflow.py"
)))
RUNTIME = (*WORKFLOW_RUNTIME, "src/strata/batch.py")
EXTRAS = """
LICENSE AGENTS.md CONTRIBUTING.md README.md README.en.md
docs/creative-review.md docs/compatibility.md docs/direction.md docs/workflows.md
configs/machine.example.toml configs/project.example.toml
src/strata/styles/gufeng-paper/README.md src/strata/styles/gufeng-paper/CREDITS.md
tests/run_tests.sh tests/test_dispatch.py tests/test_dispatch_pack.py tests/test_dispatch_views.py tests/test_isolation.py tests/test_isolation_controller.py
tests/test_pipeline.py tests/test_pipeline_capabilities.py tests/test_pipeline_pins.py tests/test_pipeline_view_render.py
tests/test_pipeline_config.py tests/test_pipeline_checkpoint.py tests/test_pipeline_layerfs.py tests/test_tools.sh
docs/storage.md docs/sessions.md docs/batch.md tests/test_pipeline_batch.py
docs/experiments.md tests/test_pipeline_experiment.py tests/test_pipeline_cross_review.py tests/test_pipeline_provenance.py tests/test_pipeline_usage.py
tests/test_isolation_experiment.py tests/test_isolation_steps.py tests/test_pipeline_still.py docs/steps.md
tests/test_isolation_workflow.py tests/test_pipeline_workflow.py docs/workflow-ledger.md
workflows/integration.toml workflows/clay-handoff.toml workflows/clay-first.toml workflows/clay-first/README.md
tests/test_tools/fixture.py tests/test_tools/geometry_controls.py tests/test_tools/image_controls.py
""".split()


def archive_runtime(root):
    """回查旧冻结副本时仍按对应的完整清单核对派发摘要。"""
    if (root / "src/strata/batch.py").exists():
        return RUNTIME
    if (root / "src/strata/workflow.py").exists():
        return WORKFLOW_RUNTIME
    if (root / "src/strata/experiment.py").exists():
        return LEGACY_RUNTIME
    return STILL_RUNTIME


def checksums(root, names):
    files = {}
    for name in names:
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"基座文件缺失或使用链接 {name}")
        files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def identity():
    return digest_files(checksums(REPO, RUNTIME))


def freeze(destination):
    from .files import manifest, require, staging

    dest = destination.absolute()
    require(not dest.resolve().is_relative_to(REPO)
            and not any((p / "case.json").is_file() for p in dest.resolve().parents),
            "请冻结到仓库和工单之外的新目录")
    files = checksums(REPO, (*RUNTIME, *EXTRAS))
    with staging(dest) as temp:
        for name in files:
            (temp / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / name, temp / name)
        require(manifest(temp) == files, "冻结过程中基座文件变动")
        (temp / "SHA256SUMS").write_text("".join(f"{v}  {k}\n" for k, v in sorted(files.items())))
    return digest_files({k: files[k] for k in RUNTIME})
