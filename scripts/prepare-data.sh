#!/usr/bin/env bash
# Copies the ISO onto an already provisioned boot-manager data partition.
# No formatting, repartitioning, firmware writes, or raw device writes.
set -euo pipefail
if [[ $# == 3 ]]; then
    exec python3 "$(dirname "$(realpath "$0")")/prepare-data.py" "$@"
fi
[[ $# == 2 ]] || { echo "Usage: $0 /chemin/ISO /point/de/montage/VANWA_DATA [/chemin/Manager-portable]"; exit 1; }
iso=$(realpath "$1"); dest=$(realpath "$2")
[[ -f "$iso" && "$iso" == *.iso ]] || exit 1
mountpoint -q "$dest" || { echo 'Point de montage requis'; exit 1; }
src=$(findmnt -nro SOURCE --mountpoint "$dest")
[[ -b "$src" ]] || exit 1
case "$(lsblk -ndo LABEL "$src")" in
    VANWA_DATA|TDE_DATA) ;;
    *) echo 'Label VANWA_DATA ou TDE_DATA requis'; exit 1 ;;
esac
parent=$(lsblk -ndo PKNAME "$src")
[[ -n "$parent" ]] || exit 1
[[ "$(readlink -f "/sys/class/block/$parent")" =~ /usb[0-9]+/ ]] || { echo 'USB requis'; exit 1; }
case "$(lsblk -ndo FSTYPE "$src")" in vfat|exfat) ;; *) echo 'FAT32/exFAT requis'; exit 1;; esac
[[ ! -e "$dest/$(basename "$iso")" ]] || { echo 'ISO déjà présent, refus écrasement'; exit 1; }
mkdir -p "$dest/certificat"
cp -- "$iso" "$dest/"
cmp -- "$iso" "$dest/$(basename "$iso")"
if [[ "$(lsblk -ndo LABEL "$src")" == TDE_DATA ]]; then
    touch "$dest/.thorinux-recette"
else
    touch "$dest/.vanwa-recette"
fi
sync -f "$dest"
echo "ISO copié ; certificats conservés."
