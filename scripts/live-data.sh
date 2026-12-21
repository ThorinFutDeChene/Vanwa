#!/bin/bash
# Non-destructive: mount only a unique labelled USB data partition.
set -euo pipefail
grep -qw 'boot=live' /proc/cmdline || exit 1
mapfile -t devices < <(lsblk -nrpo PATH,LABEL | awk '$2=="TDE_DATA" {print $1}')
[[ ${#devices[@]} == 1 ]] || { echo 'Partition TDE_DATA absente ou ambiguë'; exit 1; }
dev="${devices[0]}"
parent=$(lsblk -ndo PKNAME "$dev")
[[ -n "$parent" ]] || exit 1
sys=$(readlink -f "/sys/class/block/$parent")
[[ "$sys" =~ /usb[0-9]+/ ]] || { echo 'Pas de support USB'; exit 1; }
fs=$(lsblk -ndo FSTYPE "$dev")
case "$fs" in vfat|exfat) ;; *) echo "Format non supporté"; exit 1;; esac
mkdir -p /run/thorinux-data
mount -o rw,nosuid,nodev,noexec,uid=1000,gid=1000,umask=077 "$dev" /run/thorinux-data
if [[ ! -f /run/thorinux-data/.thorinux-recette ]]; then
  umount /run/thorinux-data; exit 1
fi
mkdir -p /run/thorinux-data/certificat
