#!/bin/bash
set -euo pipefail
openbox &
# Never silently redirect certificates to the volatile live root.
if ! mountpoint -q /run/thorinux-data; then
    python3 -c 'import tkinter as t; from tkinter import messagebox; r=t.Tk();r.withdraw();messagebox.showerror("Thorinux Disk Eraser","Partition USB TDE_DATA non disponible. Recette bloquée. Préparer la clé selon le README.");r.destroy()'
    exit 1
fi
exec python3 /opt/thorinux-disk-eraser/ui.py --output /run/thorinux-data/certificat
