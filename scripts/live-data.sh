#!/bin/bash
# Non-destructive: mount only a unique labelled USB data partition.
set -euo pipefail
grep -qw 'boot=live' /proc/cmdline || exit 1
# Collect only fixed restricted SMBIOS fields via the existing root service.
# Failure is diagnosed by the UI/journal, not a reason to remount or write disks.
if ! /usr/bin/python3 -I /opt/vanwa/host_identity.py --capture-live; then
  echo 'Identite DMI privilegiee indisponible' >&2
fi
mapfile -t devices < <(lsblk -nrpo PATH,LABEL | awk '$2=="VANWA_DATA" || $2=="TDE_DATA" {print $1}')
[[ ${#devices[@]} == 1 ]] || { echo 'Partition VANWA_DATA/TDE_DATA absente ou ambiguë'; exit 1; }
dev="${devices[0]}"
parent=$(lsblk -ndo PKNAME "$dev")
[[ -n "$parent" ]] || exit 1
sys=$(readlink -f "/sys/class/block/$parent")
[[ "$sys" =~ /usb[0-9]+/ ]] || { echo 'Pas de support USB'; exit 1; }
fs=$(lsblk -ndo FSTYPE "$dev")
case "$fs" in vfat|exfat) ;; *) echo "Format non supporté"; exit 1;; esac
mkdir -p /run/vanwa-data
mount -o rw,nosuid,nodev,noexec,uid=1000,gid=1000,umask=077 "$dev" /run/vanwa-data
if [[ ! -f /run/vanwa-data/.vanwa-recette && ! -f /run/vanwa-data/.thorinux-recette ]]; then
  umount /run/vanwa-data; exit 1
fi
# Only the already identified Vanwa USB device (not arbitrary disks).
# Keep its USB runtime power active, including periods without journal I/O.
rm -f -- /run/vanwa-usb-awake
node="$sys"
while [[ "$node" == /sys/devices/* ]]; do
  if [[ -f "$node/uevent" ]] && grep -qx 'DEVTYPE=usb_device' "$node/uevent"; then
    if [[ -f "$node/power/control" ]] && printf 'on\n' > "$node/power/control" && [[ $(cat "$node/power/control") == on ]]; then
      printf '%s\n' "$node" > /run/vanwa-usb-awake
    else
      echo 'Maintien USB non confirme; effacement bloque par interface' >&2
    fi
    break
  fi
  node=$(dirname "$node")
done
mkdir -p /run/vanwa-data/certificat
