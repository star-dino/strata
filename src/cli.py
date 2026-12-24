#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Locate the active checkout, create projects and route workflow commands."""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(prog="strata", description="Strata 项目工具")
    commands = parser.add_subparsers(dest="cmd", required=True)
    actions = {"prepare": "冻结静帧输入", "draft": "派发初稿", "review": "独立审核指定版本",
               "experiment": "锁定单变量、跨工单盲评、核算用量与记录取舍",
               "repair": "新会话返修", "status": "复核派发与结论", "reproduce": "不派发模型，独立复渲和重建",
               "library": "本地存入作品、记录人评和查找原图",
               "capability": "按任务选取作者工具、技能和经验材料",
               "controller": "启动或续接可分派子代理的研发主控",
               "history": "实验性 LayerFS 作者历史和分支",
               "base": "显示运行代码摘要或冻结基座副本",
               "checkpoint": "隔离试渲并保存阶段快照，或恢复到新目录"}
    if sys.argv[1:2] and sys.argv[1] in actions:
        os.execvp("uv", ["uv", "run", "--no-project", "--script", str(ROOT / "src/run.py"), *sys.argv[1:]])
    for key, description in actions.items():
        commands.add_parser(key, help=description)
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
