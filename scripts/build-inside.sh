#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C.UTF-8
export LANG=C.UTF-8

# Prevent services from starting inside the build chroot.
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
chmod 0755 /usr/sbin/policy-rc.d

cat > /etc/apt/apt.conf.d/99-vanwa-build <<'EOF'
Acquire::Retries "3";
Acquire::http::Timeout "30";
Acquire::https::Timeout "30";
Dpkg::Use-Pty "0";
EOF

echo "===== APT UPDATE ====="
timeout --kill-after=30s 600s apt-get update

echo "===== BUILD DEPENDENCIES ====="
timeout --kill-after=30s 1200s apt-get install -y --no-install-recommends live-build ca-certificates xorriso squashfs-tools grub-pc-bin grub-efi-amd64-bin isolinux syslinux-common
mkdir -p /build
cd /build
echo "===== LIVE BUILD CONFIGURATION ====="
lb config --mode debian --distribution trixie --architectures amd64 --binary-images iso-hybrid --iso-volume VANWA --bootloaders "syslinux grub-efi" --uefi-secure-boot enable --archive-areas "main contrib non-free-firmware" --debian-installer none --apt-recommends true --bootappend-live "boot=live components username=vanwa locales=fr_FR.UTF-8 keyboard-layouts=fr"
mkdir -p config/package-lists config/includes.chroot/opt/vanwa config/includes.chroot/etc/systemd/system config/includes.chroot/usr/local/bin config/includes.chroot/etc/xdg/openbox config/hooks/live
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
sudo
python3-tk
python3-pil.imagetk
python3-qrcode
iproute2
network-manager
wpasupplicant
dnsmasq-base
usbmuxd
libimobiledevice-utils
firmware-iwlwifi
firmware-realtek
firmware-atheros
firmware-brcm80211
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
# No UFW in the dedicated Live appliance, including recommended dependencies.
mkdir -p config/includes.chroot/etc/apt/preferences.d
cat > config/includes.chroot/etc/apt/preferences.d/vanwa-no-ufw <<'EOF'
Package: ufw
Pin: version *
Pin-Priority: -1
EOF
cp -a /src/app/. config/includes.chroot/opt/vanwa/
mkdir -p config/includes.chroot/etc/sudoers.d
printf '%s\n' 'vanwa ALL=(root) NOPASSWD: /usr/bin/python3 -I /opt/vanwa/live_hdd.py' > config/includes.chroot/etc/sudoers.d/vanwa-hdd
chmod 0440 config/includes.chroot/etc/sudoers.d/vanwa-hdd
printf '%s\n' 'vanwa ALL=(root) NOPASSWD: /usr/bin/python3 -I /opt/vanwa/live_ssd.py' > config/includes.chroot/etc/sudoers.d/vanwa-ssd
chmod 0440 config/includes.chroot/etc/sudoers.d/vanwa-ssd
chown -R root:root config/includes.chroot/opt/vanwa
chmod -R go-w config/includes.chroot/opt/vanwa
install -m 755 /src/scripts/live-launch.sh config/includes.chroot/usr/local/bin/vanwa-live-launch
install -m 755 /src/scripts/live-data.sh config/includes.chroot/usr/local/bin/vanwa-live-data
mkdir -p config/includes.chroot/etc/lightdm/lightdm.conf.d config/includes.chroot/usr/share/xsessions
cat > config/includes.chroot/etc/lightdm/lightdm.conf.d/90-vanwa.conf <<'EOF'
[Seat:*]
autologin-user=vanwa
autologin-user-timeout=0
user-session=vanwa
EOF
cat > config/includes.chroot/usr/share/xsessions/vanwa.desktop <<'EOF'
[Desktop Entry]
Name=Vanwa Eraser
Exec=/usr/local/bin/vanwa-live-launch
Type=Application
EOF
cat > config/includes.chroot/etc/systemd/system/vanwa-data.service <<'EOF'
[Unit]
Description=Vanwa certificate USB mount (recipe)
After=local-fs.target
Before=display-manager.service

[Service]
Type=oneshot
ExecStart=/usr/local/bin/vanwa-live-data
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
cat > config/hooks/live/0100-vanwa.hook.chroot <<'EOF'
#!/bin/sh
set -eu
if dpkg-query -W -f='${Status}' ufw 2>/dev/null | grep -q 'install ok installed'; then
    echo 'UFW interdit dans Vanwa Live' >&2
    exit 1
fi
systemctl enable NetworkManager.service
systemctl enable vanwa-data.service
EOF
chmod +x config/hooks/live/0100-vanwa.hook.chroot
echo "===== LIVE BUILD START ====="
lb build
test -s live-image-amd64.hybrid.iso
cp live-image-amd64.hybrid.iso /out/Vanwa-v0.1.0-dev3-amd64.iso
cd /out
sha256sum Vanwa-v0.1.0-dev3-amd64.iso > Vanwa-v0.1.0-dev3-amd64.iso.sha256
xorriso -indev Vanwa-v0.1.0-dev3-amd64.iso -report_el_torito plain > iso-boot-report.txt 2>&1
