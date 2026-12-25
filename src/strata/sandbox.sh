#!/usr/bin/env bash
# Only invoke as PID 1 in the private namespaces created by isolation.py.
set -euo pipefail
[[ $$ == 1 && $(readlink /proc/self/ns/mnt) != "${STRATA_HOST_MNT:?}" ]] || exit 125
workspace=$1 role=$2 blender=$3 runtime=$4 python=$5 packages=$6 uv=$7 login=$8
schema="$(dirname "$0")/report.schema.json"
shift 8
root=/run/lock
mount -t tmpfs -o size=3G,nosuid tmpfs "$root"
mkdir -p "$root"/{work,bin-local,opt,root/.codex,dev/{pts,shm},proc,usr,etc/ssl/certs,tmp,run,var/tmp}
chmod 1777 "$root"/{tmp,var/tmp,dev/shm}
readonly_mount() {
    if [[ -d $1 ]]; then mkdir -p "$root$2"; else touch "$root$2"; fi
    mount --bind "$1" "$root$2"
    mount -o remount,bind,ro,nosuid "$root$2"
}
for dir in bin sbin lib lib64 share; do
    readonly_mount "/usr/$dir" "/usr/$dir"
    [[ $dir = share ]] || ln -s "usr/$dir" "$root/$dir"
done
for name in null zero random urandom tty; do
    touch "$root/dev/$name"; mount --bind "/dev/$name" "$root/dev/$name"
done
mount -t devpts -o newinstance,ptmxmode=0666 devpts "$root/dev/pts"
ln -s pts/ptmx "$root/dev/ptmx"
ln -s /proc/self/fd "$root/dev/fd"
for fd in 0 1 2; do
    names=(stdin stdout stderr)
    ln -s "/proc/self/fd/$fd" "$root/dev/${names[$fd]}"
done
mount -t proc -o ro,nosuid,nodev,noexec proc "$root/proc"
for file in hosts resolv.conf nsswitch.conf ld.so.cache localtime ssl/certs/ca-certificates.crt; do
    cp -L "/etc/$file" "$root/etc/$file"
done
ln -s /proc/mounts "$root/etc/mtab"
printf 'root:x:0:0:root:/root:/bin/bash\n' > "$root/etc/passwd"
printf 'root:x:0:\n' > "$root/etc/group"
env_extra=()
if [[ $role == script ]]; then
    [[ $runtime == - && $blender == - && $packages == - && $login == - ]] || exit 125
    [[ -z ${STRATA_SESSION:-} && -z ${STRATA_GATE:-} ]] || exit 125
else
    readonly_mount "$runtime" /opt/cli
    if [[ $role == controller && $blender == - ]]; then
        [[ $packages == - && $STRATA_HOST_LOCK == - ]] || exit 125
    else
        [[ $packages != - ]] || exit 125
        readonly_mount "$packages" /opt/packages
        env_extra+=(PYTHONPATH=/opt/packages)
    fi
fi
readonly_mount "$python" /opt/python
readonly_mount "$uv" /bin-local/uv
# A controller owns its own CLI state. Never mount the host's Codex home.
if [[ $role == controller ]]; then
    state="$(dirname "$workspace")/session"
    [[ -d $state && ! -L $state && $(stat -c %u:%a "$state") == 0:700 ]] || exit 125
    [[ ! -L $state/auth.json && ! -s $state/auth.json ]] || exit 125
    mount --bind "$state" "$root/root/.codex"
elif [[ -n ${STRATA_SESSION:-} ]]; then
    state=$STRATA_SESSION
    [[ -d $state && ! -L $state && $(stat -c %u:%a "$state") == 0:700 ]] || exit 125
    if [[ -z ${STRATA_RESUME:-} ]]; then
        [[ -z $(find "$state" -mindepth 1 -print -quit) ]] || exit 125
    fi
    mkdir "$root/root/.codex/sessions"
    mount --bind "$state" "$root/root/.codex/sessions"
fi
# Only the login is shared with the host.
if [[ $login != - ]]; then readonly_mount "$login" /root/.codex/auth.json; fi
if [[ -n ${STRATA_GATE:-} ]]; then
    [[ $role == author && -d $STRATA_GATE && ! -L $STRATA_GATE ]] || exit 125
    mkdir -p "$root"/{run/strata-gate,etc/codex}
    mount --bind "$STRATA_GATE" "$root/run/strata-gate"
    readonly_mount "$(dirname "$0")/layerfs-hooks.json" /etc/codex/hooks.json
    readonly_mount "$(dirname "$0")/layerfs_gate.py" /opt/layerfs_gate.py
fi
if [[ $role != author && $role != controller && $role != script ]]; then cp "$schema" "$root/opt/report.json"; fi
case "$role" in
    script)
        mount --bind "$workspace" "$root/work"
        ;;
    visual|compare)
        # Do not expose host paths or timestamps, even in /proc/self/mountinfo.
        cp -R "$workspace/." "$root/work/"
        find "$root/work" -exec touch -t 200001010000 {} +
        readonly_mount "$root/work" /work
        ;;
    author|engineering|controller)
        mount --bind "$workspace" "$root/work"
        if [[ $role == engineering && $login != - ]]; then
            mount -o remount,bind,ro,nosuid "$root/work"
        fi
        for dir in tools assets ref .agents; do
            [[ ! -d $workspace/$dir ]] || readonly_mount "$workspace/$dir" "/work/$dir"
        done
        if [[ $blender == - ]]; then
            [[ $role == controller ]] || exit 125
        else
            readonly_mount "$blender" /opt/strata-blender
            touch "$root/tmp/base_gpu.lock"
            mount --bind "${STRATA_HOST_LOCK:?}" "$root/tmp/base_gpu.lock"
            if [[ -c /dev/dxg ]]; then
                touch "$root/dev/dxg"; mount --bind /dev/dxg "$root/dev/dxg"
                for dir in lib drivers; do
                    readonly_mount "/usr/lib/wsl/$dir" "/usr/lib/wsl/$dir"
                done
            fi
            env_extra+=(BLENDER_BIN=/opt/strata-blender/blender LD_LIBRARY_PATH=/usr/lib/wsl/lib)
        fi
        ;;
    *) exit 125;;
esac
cd /
# The inner shell must expand these names after chroot and environment reset.
# shellcheck disable=SC2016
exec chroot "$root" /usr/bin/setpriv --bounding-set=-all --no-new-privs /usr/bin/env -i \
    PATH=/bin-local:/opt/cli/bin:/opt/cli/codex-path:/opt/python/bin:/usr/bin:/usr/sbin \
    HOME=/root SHELL=/bin/bash USER=root LANG=C.UTF-8 TERM=dumb \
    UV_OFFLINE=1 UV_NO_PROJECT=1 UV_PYTHON=/opt/python/bin/python3 \
    PYTHONDONTWRITEBYTECODE=1 "${env_extra[@]}" /bin/bash --noprofile --norc -c '
        set -euo pipefail
        cd /work
        unset OLDPWD
        role=$1
        shift
        for file in /AGENTS.md /root/AGENTS.md /home /mnt /root/.codex/{AGENTS.md,config.toml,plugins}; do
            [[ ! -e $file ]] || exit 125
        done
        if [[ $role != controller ]]; then
            for file in /root/.codex/{history.jsonl,skills}; do
                [[ ! -e $file ]] || exit 125
            done
        fi
        grep -Eq "^CapEff:[[:space:]]+0+$" /proc/self/status
        if [[ $role == visual || $role == compare ]]; then
            [[ ! -w . && ! -e /work/AGENTS.md && ! -e /opt/strata-blender ]]
            grep -Eq "^[0-9]+ [0-9]+ [0-9:]+ /work /work .* - tmpfs " /proc/self/mountinfo || exit 125
        fi
        digest=$(find . -type f -print0 | sort -z | xargs -0 -r sha256sum -z | sha256sum | cut -d" " -f1)
        expected=$1
        shift
        [[ -z $expected || "STRATA_ISOLATED $digest" = "$expected" ]] || { echo "Workspace changed after probe" >&2; exit 125; }
        echo "STRATA_ISOLATED $digest" >&2
        exec "$@"
    ' strata "$role" "${STRATA_EXPECTED:-}" "$@"
