"""Optional signature dialog for completed documentary interventions."""
import ipaddress
import json
import subprocess
import time
from signature_firewall import SignatureFirewall
import tkinter as tk
from tkinter import messagebox, simpledialog
from pathlib import Path
from signature_session import SignatureSession
from signature_storage import save_signature
from signature_web import start_server
from storage_guard import StorageGuard
from signature_network import SignatureNetwork, candidates

def addresses():
    data = json.loads(subprocess.check_output(["ip","-j","-4","addr","show","up"], timeout=5))
    return sorted({a["local"] for interface in data for a in interface.get("addr_info", [])
                   if a.get("scope") == "global"})

def choose_mode(parent):
    win = tk.Toplevel(parent)
    win.title("Connexion du smartphone")
    win.transient(parent)
    win.grab_set()
    selected = []
    def select(mode):
        selected.append(mode)
        win.destroy()
    tk.Label(win, text="Choisissez le mode de connexion").pack(padx=20, pady=12)
    for mode, detail in (("Wi-Fi", "Point d'accès Vanwa"),
                         ("USB", "Activez le partage USB du smartphone"),
                         ("Ethernet", "Branchez le câble direct")):
        tk.Button(win, text=mode + " — " + detail,
                  command=lambda m=mode: select(m), width=48).pack(padx=12, pady=5)
    tk.Button(win, text="Annuler", command=win.destroy).pack(pady=12)
    parent.wait_window(win)
    return selected[0] if selected else None

def show_signature(app):
    result = app.last_intervention_result
    if not result or result.internal_error or result.export_failed or result.recap_failed:
        return
    if getattr(app, "signature_saved", False):
        return
    server = None
    session = None
    firewall = None
    network = None
    try:
        import qrcode
        from PIL import ImageTk
        mode = choose_mode(app.root)
        if mode is None:
            return
        if mode not in ("Wi-Fi", "USB", "Ethernet"):
            raise ValueError("Mode inconnu")
        interfaces = candidates(mode)
        if not interfaces:
            raise ValueError("Aucune interface compatible. Connectez le matériel puis réessayez.")
        interface = interfaces[0] if len(interfaces) == 1 else simpledialog.askstring("Interface", ", ".join(interfaces), initialvalue=interfaces[0], parent=app.root)
        if interface is None:
            return
        network = SignatureNetwork(mode, interface)
        host = network.open()
        paths = [o.path for _,o in result.records]
        if result.recap_path:
            paths.append(result.recap_path)
        payloads = [Path(p).read_bytes() for p in paths]
        session = SignatureSession(payloads)
        guard = StorageGuard.capture(app.output)
        saved = []
        def persist(doc):
            guard.check()
            if any(Path(p).read_bytes() != b for p,b in zip(paths,payloads)):
                raise ValueError("Rapport modifié")
            saved.append(save_signature(app.output,doc))
        server=start_server(session,persist,host=host)
        firewall = SignatureFirewall(host, server.server_port)
        firewall.open()
        url=f"http://{host}:{server.server_port}/{session.token}"
        win=tk.Toplevel(app.root)
        win.title("Signature Vanwa")
        win.transient(app.root)
        win.grab_set()
        tk.Label(win,text="Connexion locale temporaire, non chiffrée.").pack(padx=10,pady=8)
        if mode == "Wi-Fi":
            tk.Label(win,text=f"Wi-Fi : {network.ssid} — Code : {network.password}").pack()
            wifi_image = ImageTk.PhotoImage(qrcode.make(f"WIFI:T:WPA;S:{network.ssid};P:{network.password};;").get_image().convert("RGB").resize((180,180)))
            wifi_label = tk.Label(win,image=wifi_image)
            wifi_label.image = wifi_image
            wifi_label.pack()
        image=ImageTk.PhotoImage(qrcode.make(url).get_image().convert("RGB"))
        label=tk.Label(win,image=image)
        label.image=image
        label.pack()
        tk.Label(win,text=url,wraplength=500).pack()
        status=tk.Label(win,text="En attente de signature")
        status.pack()
        def poll():
            if saved:
                app.signature_saved=True
                status.configure(text="Signature enregistrée")
                win.after(1200, win.destroy)
                return
            if time.monotonic() >= session.deadline:
                win.destroy()
                return
            if win.winfo_exists():
                win.after(250,poll)
        tk.Button(win,text="Fermer",command=win.destroy).pack(pady=10)
        win.after(250,poll)
        app.root.wait_window(win)
    except Exception as exc:
        messagebox.showerror("Signature",str(exc),parent=app.root)
    finally:
        if session:
            session.cancel()
        if server:
            server.shutdown()
            server.server_close()
        if firewall:
            try:
                firewall.close()
            except Exception as exc:
                messagebox.showwarning("Pare-feu", "Fermeture de la règle UFW à vérifier : "+str(exc), parent=app.root)
        if network:
            try:
                network.close()
            except Exception as exc:
                messagebox.showwarning("Réseau", "Fermeture du réseau à vérifier : "+str(exc), parent=app.root)
