#!/usr/bin/env bash
# Invoked only by layerfs.py in private mount, PID and network namespaces.
set -euo pipefail
[[ $$ == 1 && $(readlink /proc/self/ns/mnt) != "$STRATA_HOST_MNT" ]] || exit 125
ip link set lo up
umask 022
mount -t tmpfs -o mode=755,nosuid,nodev tmpfs /run/lock
cd /run/lock
mkdir bin bundle storage python user
touch bin/layerfs worker.py
mount --bind "$1" bin/layerfs
mount --bind "$(dirname "$(dirname "$1")")/bundle" bundle
mount --bind "$2" storage
mount --bind "$3" python
for item in bin/layerfs bundle python; do
    mount -o remount,bind,ro,nosuid,nodev "$item"
done
install -m 0444 "$(dirname "$0")/layerfs_worker.py" worker.py
chown 65534:65534 user
cd user
umask 077
exec setpriv --reuid=65534 --regid=65534 --clear-groups env -i \
    PATH=/run/lock/bin:/usr/bin:/bin HOME="$PWD" TMPDIR="$PWD" USER=nobody LANG=C.UTF-8 \
    LAYERFS_ROOT=/run/lock/storage LAYERFS_CALLER=strata \
    /run/lock/python/bin/python3 -I -B /run/lock/worker.py
