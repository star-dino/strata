#!/usr/bin/env bash
# --real also exercises the native Blender binary selected by BLENDER_BIN or PATH.
set -euo pipefail
[[ $# = 0 || ( $# = 1 && $1 = --real ) ]] || exit 2
root=$(cd "$(dirname "$0")/.." && pwd)
here="$root/tests/test_tools"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=error::DeprecationWarning
uv run "$here/geometry_controls.py"
uv run "$here/image_controls.py"
mkdir "$tmp/项目 A"
cd "$tmp/项目 A"
mkdir tools
cp "$root"/src/strata/tools/{blender.sh,scene.py,geometry.py,image.py,README.md} tools/
cat >"$tmp/check-argv" <<'TEST'
#!/usr/bin/env bash
set -euo pipefail
if flock -n "$STRATA_GPU_LOCK" true; then exit 11; fi
[[ "$1" = --background && "$3" = --disable-autoexec && "$5" = --python-exit-code && "$6" = 1 ]]
[[ "$7" = --python && "$8" = "$PWD/build 脚本.py" && "$9" = -- && "${10}" = '引 号' ]]
exit 27
TEST
chmod +x "$tmp/check-argv"
touch 'build 脚本.py'
rc=0
STRATA_GPU_LOCK="$tmp/mock.lock" BLENDER_BIN="$tmp/check-argv" bash tools/blender.sh run 'build 脚本.py' '引 号' || rc=$?
[[ $rc = 27 ]]
if BLENDER_BIN="$tmp/missing" bash tools/blender.sh doctor 2>/dev/null; then exit 1; fi
if uv run tools/geometry.py --json bad.blend 2>/dev/null; then exit 1; fi
if uv run tools/geometry.py --json test.json --epsilon nan 2>/dev/null; then exit 1; fi
echo 'tools offline PASS'
[[ ${1:-} = --real ]] || exit 0

bash tools/blender.sh doctor
scene="$PWD/测试 数据.blend"
bash tools/blender.sh run "$here/fixture.py" "$scene"
sha256sum "$scene" > original.sha256
for method in bvh sweep; do
    args=(--json "$method.json" --self-intersections "$method" --shell-material Outline)
    if [[ "$method" = sweep ]]; then args+=(--seam-axis x); fi
    bash tools/blender.sh check "$scene" "${args[@]}"
done
bash tools/blender.sh check "$scene" --json one.json --object Custom --samples 0
bash tools/blender.sh check "$scene" --json hidden.json --object Hidden
bash tools/blender.sh check "$scene" --json pairs.json --pair Base Upper --pair Upper Base \
    --pair Base Far --shell-material Outline
if bash tools/blender.sh check "$scene" --json self.json --pair Base Base >/dev/null 2>&1; then exit 1; fi
uv run "$here/geometry_controls.py" --reports "$PWD"
ln -s "$scene" existing.json
if bash tools/blender.sh check "$scene" --json existing.json >/dev/null 2>&1; then exit 1; fi
[[ -L existing.json ]]
if bash tools/blender.sh check "$scene" --json empty.json --object Absent >/dev/null 2>&1; then exit 1; fi
[[ ! -e empty.json ]]
sha256sum -c original.sha256
cat > build.py <<'PY'
from pathlib import Path
import bpy

scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.render.resolution_percentage = 25
scene.render.resolution_x = 320
scene.render.resolution_y = 180
scene.cycles.samples = 2
bpy.ops.wm.save_as_mainfile(filepath=str(Path.cwd() / 'scene.blend'))
PY
bash tools/blender.sh run build.py
sha256sum scene.blend > render.sha256
bash tools/blender.sh render scene.blend proof.png
uv run tools/image.py proof.png --size 320x180
sha256sum proof.png >> render.sha256
if bash tools/blender.sh render scene.blend proof.png >/dev/null 2>&1; then exit 1; fi
sha256sum -c render.sha256
echo 'tools real PASS'
