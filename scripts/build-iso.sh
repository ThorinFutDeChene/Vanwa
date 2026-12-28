#!/usr/bin/env bash
# Native Debian live-build in an isolated debootstrap chroot, no Docker.
set -euo pipefail
project=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
# Refuse a Manager-only checkout before any privilege request or filesystem change.
source_version=$(python3 -B -c 'import sys; sys.path.insert(0,sys.argv[1]); from identity import VERSION; print(VERSION)' "$project/app")
[[ "$source_version" == 0.1.0-dev8 ]] || { echo 'ARRET : lot Manager seul ; reconstruire depuis le tag ISO exact' >&2; exit 1; }
[[ $(uname -m) == x86_64 ]] || { echo 'Hote amd64 requis'; exit 1; }
if [[ $EUID != 0 ]]; then
    mkdir -p "$project/dist"
    exec sudo -- bash "$0" "$@"
fi
command -v debootstrap >/dev/null || { echo 'Installer debootstrap : sudo apt install debootstrap'; exit 1; }
git_source() { git -C "$project" -c "safe.directory=$project" "$@"; }
[[ -z $(git_source status --porcelain=v1 --untracked-files=all) ]] || { echo 'ARRET : source de compilation non propre' >&2; exit 1; }
commit=$(git_source rev-parse HEAD)
version=$(python3 -B -c 'import sys; sys.path.insert(0,sys.argv[1]); from identity import VERSION; print(VERSION)' "$project/app")
[[ "$version" == 0.1.0-dev8 ]] || { echo 'ARRET : identité DEV8 incorrecte' >&2; exit 1; }
ISO="Vanwa-v${version}-amd64.iso"
mkdir -p "$project/dist"
exec 9>"$project/dist/.vanwa-build.lock"
flock -n 9 || { echo "Une compilation est déjà active dans ce dépôt" >&2; exit 1; }
# One fresh output directory per build, including failures; never overwrite an old ISO.
out=$(mktemp -d "$project/dist/Vanwa-v${version}-build.XXXXXXXX")
build_info="$out/.vanwa-build-info-$$.json"
work=$(mktemp -d /var/tmp/vanwa-build.XXXXXXXX)
echo "VANWA_BUILD_OUTPUT=$out"
echo "VANWA_BUILD_COMMIT=$commit"
cleanup() {
    local rc=$?
    trap - EXIT
    if [[ $rc -ne 0 ]]; then
        printf "VANWA_BUILD_FAILURE_RC=%s\n" "$rc" | tee -a "$out/build.log" || true
        diagnostic="$out/build-failure"
        mkdir -p "$diagnostic"
        for logfile in "$work/root/var/log/dpkg.log" "$work/root/var/log/apt/term.log" "$work/root/var/log/apt/history.log"; do
            if [[ -f "$logfile" ]]; then cp "$logfile" "$diagnostic/"; fi
        done
        echo "Diagnostics conserves : $out"
    fi
    if [[ -n ${SUDO_UID:-} && -n ${SUDO_GID:-} ]]; then
        chown -R "$SUDO_UID:$SUDO_GID" "$out"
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
python3 "$project/scripts/write-build-info.py" "$project" "$build_info"
export VANWA_BUILD_INFO_FILE="$(basename "$build_info")"
export VANWA_BUILD_PROJECT="$project" VANWA_BUILD_WORK="$work" VANWA_BUILD_OUTPUT="$out"
export VANWA_BUILD_COMMIT="$commit" VANWA_ISO_NAME="$ISO"
unshare --mount --pid --fork --kill-child=SIGKILL --propagation private bash -euo pipefail -c '
    root="$VANWA_BUILD_WORK/root"
    debootstrap --arch=amd64 trixie "$root" https://deb.debian.org/debian
    mkdir -p "$root"/{src,out,dev,proc,sys}
    mount --bind "$VANWA_BUILD_PROJECT" "$root/src"
    mount -o remount,bind,ro "$root/src"
    mount --bind "$VANWA_BUILD_OUTPUT" "$root/out"
    mount -t proc proc "$root/proc"
    mount --rbind /dev "$root/dev"
    mount --make-rslave "$root/dev"
    mount -t sysfs -o ro sysfs "$root/sys"
    # No controlling TTY: timeout/apt cannot be suspended by job control.
    setsid --wait chroot "$root" /bin/bash /src/scripts/build-inside.sh </dev/null
' 2>&1 | tee "$out/build.log"
(cd "$out"; sha256sum -c "$ISO.sha256")
test -s "$out/$ISO.verification.txt"
[[ -z $(git_source status --porcelain=v1 --untracked-files=all) && $(git_source rev-parse HEAD) == "$commit" ]]
echo "VANWA_DEV8_BUILD_OK=1"
echo "VANWA_BUILD_OUTPUT=$out"
