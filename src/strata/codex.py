"""Codex CLI 适配。旧收据逐项核对 argv，保留参数顺序。"""
import re

PROBE = "codex --version"
VERSION = re.compile(r"codex(?:-cli)?\s+[0-9A-Za-z._+-]+")
EXEC = ["/opt/cli/bin/codex", "exec"]
COMMON = [*EXEC, "--json", "--ignore-user-config", "--skip-git-repo-check"]
DISABLED = ["--disable", "plugins", "--disable", "memories"]
SANDBOX = ["-s", "danger-full-access"]
JOB = [*COMMON, "--disable", "multi_agent", *DISABLED, "--no-subagents", *SANDBOX]


def runtime(cli):
    """由已解析的可执行文件定位独立安装目录，兼容 npm 入口。"""
    if cli.name == "codex.js":
        cli = (cli.parents[1] / "node_modules/@openai/codex-linux-x64/vendor"
               / "x86_64-unknown-linux-musl/bin/codex")
    if cli.name != "codex" or not cli.is_file() or cli.parent.name != "bin":
        raise ValueError("需要本机 Linux x64 Codex CLI 安装目录")
    if not (cli.parents[1] / "codex-path/rg").is_file():
        raise ValueError("无法确定 Codex 独立运行目录")
    return cli.parents[1]


def observed_version(observed):
    """只识别隔离探针输出中的完整版本行。"""
    for line in observed:
        if isinstance(line, str) and VERSION.fullmatch(line.strip()):
            return line.strip()
    return None


def _model(model, effort):
    return ["-m", model, "-c", f'model_reasoning_effort="{effort}"']


def job_options(model, effort, *, schema=None, thread=None):
    if thread:
        # --no-subagents 仅适用于新线程。续接仍明确关闭 multi_agent。
        return [*COMMON, "--disable", "multi_agent", *DISABLED, *SANDBOX,
                *_model(model, effort), "resume", thread, "-"]
    report = ["--output-schema", schema] if schema else []
    return [*JOB, *_model(model, effort), *report, "-"]


def controller_options(model, effort, thread=None):
    # --subagents 只用于新线程，续接沿用原线程的设置。
    mode = ["resume", thread] if thread else ["--subagents"]
    return [*COMMON, *DISABLED, *SANDBOX, *_model(model, effort), *mode, "-"]
