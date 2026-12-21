#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends live-build ca-certificates xorriso squashfs-tools grub-pc-bin grub-efi-amd64-bin isolinux syslinux-common
mkdir -p /build
cd /build
lb config --mode debian --distribution trixie --architectures amd64 --binary-images iso-hybrid --bootloaders "syslinux grub-efi" --uefi-secure-boot enable --archive-areas "main contrib non-free-firmware" --debian-installer none --apt-recommends true --bootappend-live "boot=live components username=thorinux locales=fr_FR.UTF-8 keyboard-layouts=fr"
mkdir -p config/package-lists config/includes.chroot/opt/thorinux-disk-eraser config/includes.chroot/etc/systemd/system config/includes.chroot/usr/local/bin config/includes.chroot/etc/xdg/openbox config/hooks/live
cat > config/package-lists/desktop.list.chroot <<'EOF'
linux-image-amd64
live-boot
live-config
live-config-systemd
systemd-sysv
shim-signed
grub-efi-amd64-signed
xserver-xorg
xinit
openbox
lightdm
lightdm-gtk-greeter
python3
python3-tk
python3-pil.imagetk
python3-reportlab
xarchiver
evince
smartmontools
nvme-cli
hdparm
nwipe
util-linux
fonts-dejavu
firmware-linux
firmware-misc-nonfree
locales
EOF
cp -a /src/app/. config/includes.chroot/opt/thorinux-disk-eraser/
install -m 755 /src/scripts/live-launch.sh config/includes.chroot/usr/local/bin/thorinux-live-launch
install -m 755 /src/scripts/live-data.sh config/includes.chroot/usr/local/bin/thorinux-live-data
mkdir -p config/includes.chroot/etc/lightdm/lightdm.conf.d config/includes.chroot/usr/share/xsessions
cat > config/includes.chroot/etc/lightdm/lightdm.conf.d/90-thorinux.conf <<'EOF'
[Seat:*]
autologin-user=thorinux
autologin-user-timeout=0
user-session=thorinux
EOF
cat > config/includes.chroot/usr/share/xsessions/thorinux.desktop <<'EOF'
[Desktop Entry]
Name=Thorinux Disk Eraser
Exec=/usr/local/bin/thorinux-live-launch
Type=Application
EOF
cat > config/includes.chroot/etc/systemd/system/thorinux-data.service <<'EOF'
[Unit]
Description=Thorinux certificate USB mount (recipe)
After=local-fs.target
Before=display-manager.service

[Service]
Type=oneshot
ExecStart=/usr/local/bin/thorinux-live-data
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
cat > config/hooks/live/0100-thorinux.hook.chroot <<'EOF'
#!/bin/sh
set -eu
systemctl enable thorinux-data.service
EOF
chmod +x config/hooks/live/0100-thorinux.hook.chroot
lb build
test -s live-image-amd64.hybrid.iso
cp live-image-amd64.hybrid.iso /out/Thorinux-Disk-Eraser-v0.1.0-dev2-amd64.iso
cd /out
sha256sum Thorinux-Disk-Eraser-v0.1.0-dev2-amd64.iso > Thorinux-Disk-Eraser-v0.1.0-dev2-amd64.iso.sha256
xorriso -indev Thorinux-Disk-Eraser-v0.1.0-dev2-amd64.iso -report_el_torito plain > iso-boot-report.txt 2>&1
