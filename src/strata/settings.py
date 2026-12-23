"""只在 prepare 时合并配置。宿主可执行文件和资源锁不从项目读取。"""
import os
from pathlib import Path
import re
import shutil
import tomllib

MODEL = {"name": "model", "reasoning_effort": "effort"}
MACHINE = {"tools": {"blender": "blender", "codex": "codex", "layerfs": "layerfs"},
           "resources": {"gpu_lock": "gpu_lock"}, "model": MODEL}
PROJECT = {"project": {"brief": "brief", "ref": "ref", "base": "base"},
           "render": {"width": "width", "height": "height", "max_channel_delta": "max_channel_delta"},
           "budget": {"author_minutes": "author_minutes", "review_minutes": "review_minutes"},
           "model": MODEL}
DEFAULT_LOCK = "/tmp/base_gpu.lock"
EFFORTS = ("minimal", "low", "medium", "high", "xhigh")


def channel_limit(value):
    if type(value) is not int or not 0 <= value <= 255:
        raise ValueError("max_channel_delta 需要 0 至 255 的整数")
    return value


def load(path, fields, *, optional=False):
    if optional and not path.exists():
        return {}
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    values = {}
    for section, table in data.items():
        if section not in fields or not isinstance(table, dict) or table.keys() - fields[section].keys():
            raise ValueError(f"{path} 存在未知配置项，请对照示例，勿写入凭据")
        for key, raw in table.items():
            name = fields[section][key]
            if name == "max_channel_delta":
                channel_limit(raw)
            elif name in ("width", "height", "author_minutes", "review_minutes"):
                if type(raw) is not int or raw <= 0:
                    raise ValueError(f"{name} 需要正整数")
            elif not isinstance(raw, str) or not raw.strip():
                raise ValueError(f"{name} 需要非空文本")
            elif name in ("brief", "ref", "base", "gpu_lock") or (name in MACHINE["tools"] and "/" in raw):
                raw = path.absolute().parent / Path(raw).expanduser()
            values[name] = raw
    return values


def resolve(args, *, pinned=None):
    home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    machine = args.machine or home / "strata/machine.toml"
    values = {"effort": "high", "author_minutes": 60, "review_minutes": 20,
              "max_channel_delta": 1, "gpu_lock": DEFAULT_LOCK, "codex": "codex", "blender": "blender"}
    values.update(load(machine, MACHINE, optional=args.machine is None))
    values.update(load(args.project / "project.toml", PROJECT, optional=True))
    for key in ("model", "effort", "author_minutes", "review_minutes", "gpu_lock",
                "codex", "blender", "brief", "base", "ref", "max_channel_delta"):
        if getattr(args, key) is not None:
            values[key] = getattr(args, key)
    if pinned:
        values.setdefault("base", Path(pinned["path"]))
    scratch = getattr(args, "from_scratch", False)
    if scratch and "base" in values:
        raise ValueError("--from-scratch 与底模配置冲突")
    if not scratch and "base" not in values:
        raise ValueError("请指定 --base 或 --from-scratch")
    for key in ("brief", "ref", "model"):
        if not values.get(key):
            raise ValueError(f"缺少 --{key} 或对应的配置项")
    model = values["model"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model) or model.startswith("sk-"):
        raise ValueError("无效模型名，勿传入凭据")
    if values["effort"] not in EFFORTS:
        raise ValueError("不支持的推理强度")
    for key, maximum in (("author_minutes", 60), ("review_minutes", 20)):
        if not 1 <= values[key] <= maximum:
            raise ValueError(f"{key} 必须在 1 到 {maximum} 分钟之间")
    size = args.size or f"{values.get('width', 0)}x{values.get('height', 0)}"
    tools = {}
    for key in ("blender", "codex"):
        exe = shutil.which(str(values[key]))
        if not exe:
            raise ValueError(f"找不到可执行的 {key}，请设置 --{key}")
        tools[key] = Path(exe).resolve()
    runtime = {"model": model, "effort": values["effort"], "codex": str(tools["codex"]),
               "gpu_lock": str(Path(values["gpu_lock"]).absolute()),
               "author_seconds": values["author_minutes"] * 60,
               "max_channel_delta": channel_limit(values["max_channel_delta"]),
               "review_seconds": values["review_minutes"] * 60}
    if not getattr(args, "no_layerfs", False):
        from .layerfs import release
        binary = getattr(args, "layerfs", None) or shutil.which(str(values.get("layerfs", "layerfs")))
        if not binary:
            raise ValueError("找不到 LayerFS，请用 --layerfs 指定路径，或用 --no-layerfs 关闭本工单作者历史")
        runtime["layerfs"] = release(binary)
    return values["brief"], values["ref"], values.get("base"), size, tools["blender"], runtime
