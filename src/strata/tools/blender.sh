#!/usr/bin/env bash
# Run from the project root. The Linux host and every sandbox must share this lock.
set -euo pipefail
usage() {
    echo 'Usage: bash tools/blender.sh doctor | run SCRIPT.py [ARGS...] | check SCENE.blend --json NEW.json [OPTIONS...] | render SCENE.blend NEW.png' >&2
    exit 2
}
here=$(dirname "$(realpath "$0")")
bin=${BLENDER_BIN:-$(command -v blender || true)}
[[ -x "$bin" && -f "$bin" && "$bin" != *.exe ]] || {
    echo 'Set BLENDER_BIN to a native Linux Blender executable.' >&2
    exit 2
}
cmd=("$bin" --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1)
case ${1:-} in
    doctor)
        [[ $# == 1 ]] || usage
        cmd+=(--python "$here/scene.py" -- doctor) ;;
    run)
        [[ $# -ge 2 && "$2" == *.py && -f "$2" ]] || usage
        cmd+=(--python "$(realpath -- "$2")" -- "${@:3}") ;;
    check|render)
        [[ $# -ge 3 && "$2" == *.blend && -f "$2" ]] || usage
        cmd+=("$(realpath -- "$2")")
        if [[ "$1" == check ]]; then
            cmd+=(--python "$here/geometry.py" -- "${@:3}")
        else
            [[ $# == 3 && "$3" == *.png ]] || usage
            cmd+=(--python "$here/scene.py" -- render "$3")
        fi ;;
    *) usage ;;
esac
# Headless WSL may abort when creating an EGL context. Use software OpenGL
# for Eevee here. This does not select the Cycles compute device.
if grep -iq microsoft /proc/sys/kernel/osrelease; then
    export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-1}"
    export EGL_PLATFORM="${EGL_PLATFORM:-surfaceless}"
fi
exec flock --no-fork "${STRATA_GPU_LOCK:-/tmp/base_gpu.lock}" "${cmd[@]}"
