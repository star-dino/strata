"""Project-root Blender helper. Run via blender.sh."""

import json
import os
from pathlib import Path
import sys
import tempfile

import bpy
import numpy


def cycles_devices():
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.refresh_devices()
    return prefs


def configure_gpu(backend="CUDA"):
    """Use the selected Cycles backend, failing if it cannot be enabled."""
    prefs = cycles_devices()
    prefs.compute_device_type = backend
    for device in prefs.devices:
        device.use = device.type == backend
    if not prefs.get_num_gpu_devices():
        raise RuntimeError(f"No {backend} device found. Run doctor to inspect Cycles devices.")
    bpy.context.scene.cycles.device = "GPU"


def doctor():
    lock = os.stat(os.getenv("STRATA_GPU_LOCK", "/tmp/base_gpu.lock"))
    print(json.dumps({
        "binary": bpy.app.binary_path,
        "version": bpy.app.version_string,
        "build": bpy.app.build_hash.decode(),
        "python": sys.version.split()[0],
        "numpy": numpy.__version__,
        "lock": [lock.st_dev, lock.st_ino],
        "cycles_devices": [{"type": d.type, "name": d.name} for d in cycles_devices().devices],
    }, ensure_ascii=False), flush=True)


def render(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    scene = bpy.context.scene
    settings = scene.render
    if not scene.camera:
        raise ValueError("No active camera")
    if settings.engine == "CYCLES" and scene.cycles.device == "GPU":
        configure_gpu(os.environ.get("STRATA_CYCLES", "CUDA"))
    print(json.dumps({
        "camera": scene.camera.name, "frame": scene.frame_current, "engine": settings.engine,
        "size": [settings.resolution_x, settings.resolution_y],
        "saved_percent": settings.resolution_percentage, "saved_border": settings.use_border,
    }, ensure_ascii=False), flush=True)
    settings.resolution_percentage = 100
    settings.use_border = False
    settings.image_settings.file_format = "PNG"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.absolute().parent) as folder:
        png = Path(folder) / "still.png"
        settings.filepath = str(png)
        if "FINISHED" not in bpy.ops.render.render(write_still=True) or not png.stat().st_size:
            raise RuntimeError("No still produced")
        # Publish only complete output. Reject even a racing destination symlink.
        os.link(png, path)
    print(f"Rendered {path}")


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    if args == ["doctor"]:
        doctor()
    elif len(args) == 2 and args[0] == "render":
        render(Path(args[1]))
    else:
        raise ValueError("Use bash tools/blender.sh doctor or render SCENE.blend NEW.png")
