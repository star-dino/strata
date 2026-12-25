#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Locate the active checkout, create projects and route workflow commands."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def lightweight(argv):
    """独立操作只加载所需模块。"""
    if not argv:
        return False
    name = argv[0]
    parser = argparse.ArgumentParser(prog=f"strata {name}")
    if name == "base":
        from strata import base
        parser.add_argument("--freeze", type=Path, help="冻结到仓外全新目录")
        dest = parser.parse_args(argv[1:]).freeze
        print(base.freeze(dest) if dest else base.identity())
        return True
    if name == "capability" and argv[1:2] in (["pack"], ["list"]):
        from strata import catalog as command
        command.configure(parser.add_subparsers(dest="action", required=True))
    elif name == "step":
        from strata import steps as command
        command.configure(parser)
    elif name == "controller":
        from strata import controller as command
        command.configure(parser)
    elif name == "history":
        from strata import layerfs as command
        command.configure(parser)
    elif name == "workflow":
        from strata import workflow as command
        command.configure(parser)
    else:
        return False
    args = parser.parse_args(argv[1:])
    if (getattr(args, "blender", None) or getattr(args, "for_run", None)
            or name == "workflow" and command.needs_still(args)):
        return False
    result = command.run(args)
    if name == "step":
        print(result)
    return True


def main():
    parser = argparse.ArgumentParser(prog="strata", description="Strata 项目工具")
    try:
        if lightweight(sys.argv[1:]):
            return
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    commands = parser.add_subparsers(dest="cmd", required=True)
    from strata.still import COMMANDS
    actions = {"base": "显示运行代码摘要或冻结基座副本",
               "capability": "制作能力包和核对发放",
               "controller": "启动或续接可分派子代理的研发主控",
               "history": "实验性 LayerFS 作者历史和分支", **COMMANDS}
    if sys.argv[1:2] and (sys.argv[1] in actions or sys.argv[1] == "workflow"):
        os.execvp("uv", ["uv", "run", "--no-project", "--script", str(ROOT / "src/run.py"), *sys.argv[1:]])
    for key, description in actions.items():
        commands.add_parser(key, help=description)
    commands.add_parser("step", help="独立离线脚本与交接")
    commands.add_parser("workflow", help="按阶段执行、记录交接与对照流程")
    commands.add_parser("root", help="打印当前命令使用的 Strata 源码根目录")
    init = commands.add_parser("init", help="创建一个新的项目目录")
    init.add_argument("directory", type=Path, help="尚不存在的项目路径")
    args = parser.parse_args()
    if args.cmd == "root":
        print(ROOT)
        return
    try:
        target = args.directory.expanduser().absolute()
        if target.resolve().is_relative_to(ROOT):
            parser.error("请在 Strata 源码目录之外创建项目")
        files = {
            name: (ROOT / "src/strata/core" / f"{name}.template.md").read_bytes()
            for name in ("AGENTS", "TOOLS")
        }
        target.mkdir(parents=True, exist_ok=False)
        for name, content in files.items():
            with (target / f"{name}.md").open("xb") as output:
                output.write(content)
    except FileExistsError as error:
        parser.error(f"路径已存在，未覆盖 {error.filename}")
    except OSError as error:
        parser.error(str(error))
    print(f"已创建项目 {target}")


if __name__ == "__main__":
    main()
