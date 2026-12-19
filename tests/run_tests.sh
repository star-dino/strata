#!/usr/bin/env bash
set -euo pipefail
group=${1:-core}
root="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$root"
export PYTHONPATH="$root/src"
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=error::DeprecationWarning
case "$group" in
    core) ;;
    tools) shift; exec bash tests/test_tools.sh "$@" ;;
    dispatch|pipeline|isolation) exec uv run --no-project --with pillow --with numpy python -m unittest discover -s tests -p "test_${group}*.py" -v ;;
    all)
        for test in core tools dispatch pipeline isolation; do bash tests/run_tests.sh "$test"; done
        exit ;;
    *) echo "用法: bash tests/run_tests.sh core|tools [--real]|dispatch|pipeline|isolation|all" >&2; exit 2 ;;
esac
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
ln -s "$root/strata" "$tmp/strata"
cd "$tmp"
[[ $(./strata root) = "$root" ]]
[[ $("$root/strata" root) = "$root" ]]
if ./strata root extra 2>/dev/null; then exit 1; fi
project='项目 A'
./strata init "$project"
[[ $(find "$project" -mindepth 1 | wc -l) -eq 2 ]]
for name in AGENTS TOOLS; do
    cmp "$project/$name.md" "$root/src/strata/core/$name.template.md"
done
echo user > "$project/AGENTS.md"
if ./strata init "$project" 2>/dev/null; then exit 1; fi
grep -qx user "$project/AGENTS.md"
ln -s "$root" source
if ./strata init source/"$(basename "$tmp")" 2>/dev/null; then exit 1; fi
echo 'core PASS'
