# Local still tools

Run from the project root. Use this wrapper for **every** Blender call. It starts native Linux Blender in the background, holds the shared lock (`/tmp/base_gpu.lock` in the sandbox, configurable via `STRATA_GPU_LOCK` on the host), and keeps the working directory. Set `BLENDER_BIN` to the executable if it is not already configured.

```sh
bash tools/blender.sh doctor
bash tools/blender.sh run src/build.py
bash tools/blender.sh check scene.blend --json geometry.json
bash tools/blender.sh render scene.blend proof.png
uv run python tools/image.py render.png --size 1600x1600 --compare proof.png
uv run python tools/image.py render.png --crop 250 300 500 400 --out detail.png
```

Replace the example size with the brief's size. In a fresh external environment use `uv run tools/image.py` to provision Pillow. Crop coordinates are top-left X, Y, width, height in pixels. Inspect the original at 1:1. Differences include alpha and need interpretation. Keep builds deterministic (fixed seeds, no post-render edits or unbundled `studies/` dependencies): engineering review auto-flags a P1 revision if `proof.png` or `rebuilt.png` exceeds the run's `max_channel_delta` (default `1/255` across all RGBA pixels).

- `run` passes any extra arguments after Blender's `--`. Use `Path.cwd()` for project paths. To inspect a saved scene in a custom script, call `bpy.ops.wm.open_mainfile(filepath=str(Path("scene.blend").resolve()))`.
- `render` uses the saved camera and frame at 100% with borders off. Save an 8-bit RGB or RGBA PNG setup. Use new names for reports, proof images and crops.
- For CUDA, first verify device availability with `doctor`. Set `scene.render.engine = "CYCLES"` and `scene.cycles.device = "GPU"` before saving. The render wrapper enables CUDA. For in-script rendering add the project root to `sys.path`, then import and call `tools.scene.configure_gpu()`. Eevee uses slower software OpenGL on WSL.
- `check` measures evaluated visible meshes and curves in the current viewport layer. Review modifier differences, hidden objects and unexpanded instances separately. Use `--object NAME` or `--shell-material NAME` repeatedly for exact names. Add `--seam-axis x` to sample normals at world X=0.
- `--self-intersections bvh` checks each object separately, skipping shared vertices. Use `--self-intersections sweep` on a small selection for coplanar and shared-vertex checks.
- `--pair NAME_A NAME_B` selects two objects and checks between them. Repeat for specific pairs. BVH can miss coplanar surfaces and short intersections. Negative corner dots, open edges and overlaps need context.

## Reading geometry.json

Check `mode` and `instances_not_expanded` first. Look up an object by name in `objects`. For meshes, inspect `hide_render`, `modifier_differences`, `topology` and the `materials` array. Each material reports `triangles`, `zero_area`, `negative_corners` and `samples`. Optional intersection results appear in each object's `self.counts` and in the top-level `pairs` array with counts and samples per pair.
