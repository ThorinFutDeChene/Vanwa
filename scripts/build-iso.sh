#!/usr/bin/env bash
# Native Debian live-build in an isolated debootstrap chroot, no Docker.
set -euo pipefail
project=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
if [[ $EUID != 0 ]]; then exec sudo -- bash "$0" "$@"; fi
[[ $(uname -m) == x86_64 ]] || { echo 'Hote amd64 requis'; exit 1; }
command -v debootstrap >/dev/null || { echo 'Installer debootstrap : sudo apt install debootstrap'; exit 1; }
mkdir -p "$project/dist"
work=$(mktemp -d /var/tmp/vanwa-build.XXXXXXXX)
cleanup() {
    local rc=$?
    trap - EXIT

    if [[ $rc -ne 0 ]]; then
        diagnostic="$project/dist/build-failure-$(date +%Y%m%d-%H%M%S)"
        mkdir -p "$diagnostic"

        for logfile in             "$work/root/var/log/dpkg.log"             "$work/root/var/log/apt/term.log"             "$work/root/var/log/apt/history.log"
        do
            if [[ -f "$logfile" ]]; then
                cp "$logfile" "$diagnostic/"
            fi
        done

        ps -eo pid,ppid,stat,etime,wchan:32,args             > "$diagnostic/processes.txt"

        if [[ -n ${SUDO_UID:-} ]]; then
            chown -R "$SUDO_UID:$SUDO_GID" "$diagnostic"
        fi

        echo "Diagnostics conserves : $diagnostic"
    fi

    if umount -R "$work/root" 2>/dev/null || ! findmnt -rn -o TARGET | grep -q "^$work/root/"; then
        rm -rf -- "$work"
    else
        echo "Montages encore actifs : $work" >&2
    fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# The private mount namespace prevents build mounts propagating to the host.
export VANWA_BUILD_PROJECT="$project" VANWA_BUILD_WORK="$work"
unshare --mount --propagation private bash -euo pipefail -c '
    root="$VANWA_BUILD_WORK/root"
    debootstrap --arch=amd64 trixie "$root" https://deb.debian.org/debian
    mkdir -p "$root"/{src,out,dev,proc,sys}
    mount --bind "$VANWA_BUILD_PROJECT" "$root/src"
    mount -o remount,bind,ro "$root/src"
    mount --bind "$VANWA_BUILD_PROJECT/dist" "$root/out"
    mount -t proc proc "$root/proc"
    mount --rbind /dev "$root/dev"
    mount --make-rslave "$root/dev"
    mount -t sysfs -o ro sysfs "$root/sys"
    chroot "$root" /bin/bash /src/scripts/build-inside.sh
'
if [[ -n ${SUDO_UID:-} ]]; then chown "$SUDO_UID:$SUDO_GID" "$project/dist"/Vanwa-*.iso* "$project/dist/iso-boot-report.txt"; fi
