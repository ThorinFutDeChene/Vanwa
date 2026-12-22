#!/bin/bash
set -euo pipefail
openbox &
# Never silently redirect certificates to the volatile live root.
if ! mountpoint -q /run/vanwa-data; then
    python3 -c 'import tkinter as t; from tkinter import messagebox; r=t.Tk();r.withdraw();messagebox.showerror("Vanwa Eraser","Partition USB VANWA_DATA/TDE_DATA non disponible. Recette bloquée. Préparer la clé selon le README.");r.destroy()'
    exit 1
fi
exec python3 /opt/vanwa/ui.py --inventory --output /run/vanwa-data/certificat --live-shutdown
