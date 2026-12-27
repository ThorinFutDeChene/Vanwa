#!/bin/sh
# Operates on generated ISO configuration only, not the host bootloader.
set -eu

GRUB="boot/grub/grub.cfg"
ISOLINUX="isolinux/isolinux.cfg"
LIVE="isolinux/live.cfg"

test -f "$GRUB"
test -f "$ISOLINUX"
test -f "$LIVE"
# Validate the complete input before changing either menu.
test "$(grep -c '^source /boot/grub/config.cfg$' "$GRUB" || :)" = 1
LABEL=$(awk 'tolower($1)=="label" {print $2; exit}' "$LIVE")
case "$LABEL" in
    ''|*[!A-Za-z0-9_.-]*) echo 'Label Live invalide' >&2; exit 1;;
esac

# A repeated build hook must not accumulate configuration directives.
BEGIN='# BEGIN VANWA AUTOSTART'
END='# END VANWA AUTOSTART'
starts=$(grep -Fxc "$BEGIN" "$GRUB" || :)
ends=$(grep -Fxc "$END" "$GRUB" || :)
case "$starts:$ends" in 0:0|1:1) ;; *) echo 'Bloc Vanwa ambigu' >&2; exit 1;; esac

grubtmp=$(mktemp "${GRUB}.vanwa.XXXXXX")
isotmp=$(mktemp "${ISOLINUX}.vanwa.XXXXXX")
trap 'rm -f -- "$grubtmp" "$isotmp"' EXIT HUP INT TERM
awk -v start="$BEGIN" -v end="$END" '
    $0 == start {if (skip) exit 2; skip=1; next}
    $0 == end {if (!skip) exit 2; skip=0; next}
    skip {next}
    {print}
    $0 == "source /boot/grub/config.cfg" {
        print start
        print "set default=0"
        print "set timeout_style=hidden"
        print "set timeout=1"
        print end
    }
    END {if (skip) exit 2}
' "$GRUB" > "$grubtmp"

grep -Fxq "$BEGIN" "$grubtmp"
cat > "$isotmp" <<EOF
default $LABEL
prompt 0
timeout 10
include live.cfg
EOF
chmod --reference="$GRUB" "$grubtmp"
chmod --reference="$ISOLINUX" "$isotmp"
mv -- "$grubtmp" "$GRUB"
mv -- "$isotmp" "$ISOLINUX"

echo "VANWA_BOOT_AUTOSTART_OK=1"
