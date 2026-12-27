#!/bin/sh
set -eu

THEME=/usr/share/plymouth/themes/vanwa

mkdir -p "$THEME"

python3 - "$THEME" <<'PY'
from PIL import Image
from pathlib import Path
import sys

theme = Path(sys.argv[1])

logo = Image.open(
    "/opt/vanwa/assets/thorinux_logo.png"
).convert("RGBA")

logo.thumbnail((300, 300))

logo.save(theme / "logo.png")
PY

cat > "$THEME/vanwa.plymouth" <<'EOF'
[Plymouth Theme]
Name=Vanwa
Description=Vanwa Eraser boot screen
ModuleName=script

[script]
ImageDir=/usr/share/plymouth/themes/vanwa
ScriptFile=/usr/share/plymouth/themes/vanwa/vanwa.script
EOF

cat > "$THEME/vanwa.script" <<'EOF'
Window.SetBackgroundTopColor(0, 0, 0);
Window.SetBackgroundBottomColor(0, 0, 0);

logo.image = Image("logo.png");
logo.sprite = Sprite(logo.image);

logo.sprite.SetX(
    (Window.GetWidth() - logo.image.GetWidth()) / 2
);

logo.sprite.SetY(
    (Window.GetHeight() - logo.image.GetHeight()) / 2
);
EOF

plymouth-set-default-theme vanwa

update-initramfs -u -k all

echo "VANWA_PLYMOUTH_OK=1"
