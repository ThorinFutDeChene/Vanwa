"""Optional signature dialog for completed documentary interventions."""
import ipaddress
import json
import ssl
import subprocess
import tempfile
import time
from signature_firewall import SignatureFirewall
import tkinter as tk
from tkinter import messagebox, simpledialog
from pathlib import Path
from signature_session import SignatureSession
from signature_storage import save_signature
from signature_web import start_server
from storage_guard import StorageGuard

def addresses():
    data = json.loads(subprocess.check_output(["ip","-j","-4","addr","show","up"], timeout=5))
    return sorted({a["local"] for interface in data for a in interface.get("addr_info", [])
                   if a.get("scope") == "global"})

def show_signature(app):
    result = app.last_intervention_result
    if not result or result.internal_error or result.export_failed or result.recap_failed:
        return
    if getattr(app, "signature_saved", False):
        return
    server = None
    session = None
    firewall = None
    try:
        import qrcode
        from PIL import ImageTk
        ips = addresses()
        if not ips:
            raise ValueError("Aucune adresse réseau disponible")
        host = ips[0] if len(ips) == 1 else simpledialog.askstring("Signature", "Adresse réseau du PC : "+", ".join(ips),
                                      initialvalue=ips[0], parent=app.root)
        if host is None:
            return
        if host not in ips:
            raise ValueError("Adresse réseau invalide")
        ipaddress.IPv4Address(host)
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
        with tempfile.TemporaryDirectory() as tmp:
            cert, key = str(Path(tmp)/"cert.pem"), str(Path(tmp)/"key.pem")
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes",
                            "-days","1","-subj","/CN=Vanwa","-addext","subjectAltName=IP:"+host,
                            "-keyout",key,"-out",cert],check=True,capture_output=True,timeout=20)
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert,key)
            server=start_server(session,persist,host=host,tls=tls)
            firewall = SignatureFirewall(host, server.server_port)
            firewall.open()
            url=f"https://{host}:{server.server_port}/{session.token}"
            win=tk.Toplevel(app.root)
            win.title("Signature Vanwa")
            win.transient(app.root)
            win.grab_set()
            tk.Label(win,text="Connectez le téléphone au même réseau.\nCertificat HTTPS local autosigné : avertissement possible.").pack(padx=10,pady=8)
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
