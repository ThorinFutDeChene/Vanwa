"""Vanwa Eraser GUI. Simulation only, explicitly non-destructive."""
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from PIL import Image, ImageOps, ImageTk, ImageDraw
from pathlib import Path
import argparse, threading, queue, subprocess
from core import VERSION, fixtures, discover, pc_info, now, simulated, hdd_recipe
from certificates import generate, summary, validate_destination
from identity import ERASER_NAME, CHECKPOINT
from recipe_bridge import execute_recipe, method_label, recipe_decision
from batch_progress import BatchProgress
from batch_control import BatchControl

BG="#171B22"; PANEL="#222831"; FG="#F2F1EE"; MUTED="#ACB3BE"; COPPER="#C47A2C"
LOGO=Path(__file__).parent/"assets/thorinux_logo.png"
def radial_image(original, percent, size, angle=0):
    color=original.copy().convert("RGBA")
    color.thumbnail((size,size),Image.Resampling.LANCZOS)
    gray=ImageOps.grayscale(color).convert("RGBA")
    gray.putalpha(color.getchannel("A"))
    dark=Image.new("RGBA",color.size,(0,0,0,0))
    gray=Image.blend(gray,dark,.40)
    gray.putalpha(color.getchannel("A"))
    mask=Image.new("L", color.size,0)
    if percent is None:
        start = angle % 360 - 90
        ImageDraw.Draw(mask).pieslice(
            (0, 0, color.width-1, color.height-1),
            start, start+75, fill=255
        )
    elif percent>=100: mask.paste(255,(0,0,*color.size))
    elif percent>0: ImageDraw.Draw(mask).pieslice((0,0,color.width-1,color.height-1),-90,-90+3.6*percent,fill=255)
    return Image.composite(color,gray,mask)

class App:
    def __init__(self, root, inventory, output):
        self.root=root; self.output=Path(output); self.inventory=inventory
        self.logo=Image.open(LOGO).convert("RGBA"); self.events=queue.Queue(); self.running=False
        root.title(f"{ERASER_NAME} | v{VERSION} — {CHECKPOINT}"); root.geometry("1000x720"); root.minsize(800,600); root.configure(bg=BG)
        self.batch_control = BatchControl()
        self.animation_angle = 0
        self.animation_job = None
        self.progress_value = 0
        root.protocol("WM_DELETE_WINDOW",self.close)
        style=ttk.Style(); style.theme_use("clam")
        style.configure("Treeview",background=PANEL,foreground=FG,fieldbackground=PANEL,rowheight=35,borderwidth=0)
        style.configure("Treeview.Heading",background="#303844",foreground=FG)
        style.map("Treeview",background=[("selected","#624627")],foreground=[("selected",FG)])
        outer=tk.Frame(root,bg=BG); outer.pack(fill="both",expand=True,padx=25,pady=14)
        head=tk.Frame(outer,bg=BG); head.pack(fill="x")
        self.header_logo=ImageTk.PhotoImage(self.logo.resize((75,75),Image.Resampling.LANCZOS))
        tk.Label(head,image=self.header_logo,bg=BG).pack(side="left")
        h=tk.Frame(head,bg=BG); h.pack(side="left",padx=14)
        self.label(h,"VANWA — ERASER",23,COPPER,True).pack(anchor="w")
        self.label(h,"Utilitaire autonome d’effacement sécurisé",12,MUTED).pack(anchor="w")
        self.label(head,f"v{VERSION} — {CHECKPOINT}",10,MUTED).pack(side="right")
        tk.Frame(outer,height=2,bg=COPPER).pack(fill="x",pady=12)
        self.label(outer,"RECETTE • SIMULATION — aucun effacement physique possible",11,COPPER,True).pack(anchor="w",pady=(0,8))
        self.body=tk.Frame(outer,bg=BG); self.body.pack(fill="both",expand=True)
        self.home()
        self.root.after(70,self.poll)
    def label(self,parent,text,size=12,color=FG,bold=False):
        return tk.Label(parent,text=text,font=("Orbitron" if bold else "DejaVu Sans",size,"bold" if bold else "normal"),fg=color,bg=BG,wraplength=850,justify="left")
    def button(self,parent,text,command,primary=False):
        return tk.Button(parent,text=text,command=command,bg="#913C3C" if primary else PANEL,fg=FG,activebackground=COPPER,activeforeground=FG,relief="flat",padx=14,pady=9,font=("DejaVu Sans",11,"bold"))
    def clear(self):
        for w in self.body.winfo_children(): w.destroy()
    def home(self):
        self.clear()
        self.label(self.body,"Périphériques détectés",16,FG,True).pack(anchor="w",pady=6)
        try: self.disks=discover() if self.inventory else fixtures()
        except Exception as e:
            self.disks=[]; messagebox.showerror("Inventaire",str(e))
        columns=("model","type","cap","serial","status","method")
        self.tree=ttk.Treeview(self.body,columns=columns,show="headings",selectmode="extended",height=6)
        for c,title,w in zip(columns,("Support","Type","Capacité","N° de série","État","Méthode simulée"),(150,65,75,135,150,240)):
            self.tree.heading(c,text=title); self.tree.column(c,width=w,minwidth=60)
        for i,d in enumerate(self.disks):
            self.tree.insert("", "end",iid=str(i),values=(d.model,d.kind,f"{d.size/1e9:.0f} Go",d.serial,d.blocked or "Disponible en simulation",method_label(d)))
        self.tree.pack(fill="both",expand=True,pady=5)
        self.label(self.body,"Sélection multiple : Ctrl + clic. Les supports bloqués ne sont jamais traités.",10,MUTED).pack(anchor="w")
        line=tk.Frame(self.body,bg=BG); line.pack(fill="x",pady=8)
        self.label(line,"Client").pack(side="left"); self.client=tk.Entry(line,width=19); self.client.pack(side="left",padx=6)
        self.label(line,"Technicien").pack(side="left"); self.tech=tk.Entry(line,width=19); self.tech.pack(side="left",padx=6)
        self.label(self.body,"Méthode : sélection automatique selon le support (simulation)",11).pack(anchor="w")
        self.label(self.body,"Clé USB de démarrage protégée • Certificats PDF uniquement",11,"#74C69D").pack(anchor="w",pady=4)
        actions=tk.Frame(self.body,bg=BG); actions.pack(fill="x",pady=8)
        self.button(actions,"Actualiser",self.home).pack(side="left")
        self.button(actions,"Inventaire réel" if not self.inventory else "Disques fictifs",self.toggle_inventory).pack(side="left",padx=4)
        self.button(actions,"Historique des certificats",self.history).pack(side="left",padx=8)
        self.button(actions,"LANCER LA SIMULATION",self.confirm,True).pack(side="right")
    def toggle_inventory(self):
        self.inventory=not self.inventory; self.home()
    def history(self):
        self.clear(); self.label(self.body,"Historique des certificats",17,FG,True).pack(anchor="w")
        files=sorted(self.output.glob("*/*.pdf"),reverse=True)
        box=tk.Listbox(self.body,bg=PANEL,fg=FG,font=("DejaVu Sans",11));box.pack(fill="both",expand=True,pady=10)
        for f in files: box.insert("end",str(f.relative_to(self.output)))
        def open_pdf():
            if box.curselection(): subprocess.Popen(["xdg-open",str(files[box.curselection()[0]])])
        self.button(self.body,"Ouvrir le PDF sélectionné",open_pdf).pack(side="right")
        self.button(self.body,"Retour",self.home).pack(side="left")
    def confirm(self):
        ds=[self.disks[int(x)] for x in self.tree.selection()]
        if not ds: return messagebox.showwarning("Sélection","Sélectionne au moins un support.")
        if any(not recipe_decision(d).allowed for d in ds): return messagebox.showerror("Support protégé","Un support sélectionné est bloqué.")
        try: validate_destination(self.output)
        except OSError as e: return messagebox.showerror("Certificats",str(e))
        if not messagebox.askyesno("Confirmation 1/2","Simuler le traitement de :\n"+"\n".join(f"{d.model} — {d.serial}\n{method_label(d)}" for d in ds)): return
        primaries={}
        for d in ds:
            primaries[d.path]=messagebox.askyesno("Identification du disque système",f"{d.model} ({d.serial})\nSignatures : {d.hints or 'non disponibles'}\n\nCe support est-il le disque système principal ?")
        if not messagebox.askyesno("Confirmation 2/2","Lancer la simulation et créer des rapports PDF explicitement marqués NON VALABLES ?"): return
        client,tech=self.client.get(),self.tech.get()
        self.clear(); self.running=True
        self.status=self.label(self.body,"EFFACEMENT SIMULÉ EN COURS",17,FG,True);self.status.pack(pady=5)
        self.radial=tk.Label(self.body,bg=BG);self.radial.pack()
        self.pct=self.label(self.body,"0 %",27,COPPER,True);self.pct.pack()
        self.detail=self.label(self.body,"Préparation…",12);self.detail.pack(pady=7)
        self.report=self.label(self.body,"",10,MUTED);self.report.pack()
        self.batch_table = ttk.Treeview(
            self.body,
            columns=("support", "method", "progress", "state"),
            show="headings",
            height=min(4, len(ds)),
            selectmode="none",
        )

        for col, title, width in (
            ("support", "Support", 180),
            ("method", "Méthode simulée", 280),
            ("progress", "Progression", 120),
            ("state", "État", 120),
        ):
            self.batch_table.heading(col, text=title)
            self.batch_table.column(col, width=width)

        self.batch_table.tag_configure(
            "success", foreground="#74C69D"
        )
        self.batch_table.tag_configure(
            "failure", foreground="#F07878"
        )
        self.batch_table.tag_configure(
            "active", foreground=COPPER
        )

        for d in ds:
            self.batch_table.insert(
                "", "end", iid=d.path,
                values=(
                    d.model,
                    method_label(d),
                    "0 %",
                    "En attente",
                ),
            )

        self.batch_table.pack(fill="x", pady=6)
        self.batch_control.reset()

        self.cancel_button = ttk.Button(
            self.body,
            text="Interrompre la simulation",
            command=self.request_cancel,
        )

        self.cancel_button.pack(pady=5)

        self.update(0, "Préparation")
        threading.Thread(target=self.worker,args=(ds,primaries,client,tech),daemon=True).start()
    def stop_animation(self):
        if self.animation_job is not None:
            self.root.after_cancel(self.animation_job)
            self.animation_job = None

    def render_progress(self):
        size = max(
            160, min(290, self.root.winfo_height()-510)
        )

        self.rendered = ImageTk.PhotoImage(
            radial_image(
                self.logo,
                self.progress_value,
                size,
                self.animation_angle,
            )
        )

        self.radial.configure(image=self.rendered)

    def animate_progress(self):
        self.animation_job = None

        if not self.running or self.progress_value is not None:
            return

        self.animation_angle = (
            self.animation_angle + 12
        ) % 360

        self.render_progress()

        self.animation_job = self.root.after(
            60, self.animate_progress
        )

    def update(self, p, message):
        self.stop_animation()
        self.progress_value = p

        if p is None:
            self.pct.configure(
                text="Progression indéterminée",
                font=("Orbitron", 16, "bold"),
            )
            self.animate_progress()
        else:
            self.pct.configure(
                text=f"{p:.0f} %",
                font=("Orbitron", 27, "bold"),
            )
            self.render_progress()

        self.detail.configure(text=message)

    def request_cancel(self):
        if not self.running:
            return

        if self.batch_control.cancelled():
            return

        if not messagebox.askyesno(
            "Interruption",
            "Interrompre le lot de simulations ?\n\n"
            "Les supports déjà terminés conserveront "
            "leurs résultats.",
        ):
            return

        self.batch_control.request_cancel()

        self.cancel_button.configure(
            text="Interruption demandée...",
            state="disabled",
        )

    def update_batch(self, snapshot):
        labels = {
            "EN ATTENTE": "En attente",
            "EN COURS": "En cours",
            "TERMINE": "Terminé",
            "ECHEC": "Échec",
            "ANNULE": "Annulé",
        }

        tags = {
            "TERMINE": "success",
            "ECHEC": "failure",
            "ANNULE": "failure",
            "EN COURS": "active",
        }

        for path, percent, state in snapshot:
            values = list(
                self.batch_table.item(path, "values")
            )

            values[2] = (
                "Indéterminée"
                if percent is None
                else f"{percent:.0f} %"
            )
            values[3] = labels[state]

            self.batch_table.item(
                path,
                values=values,
                tags=(tags.get(state, ""),),
            )

    def worker(self, ds, primaries, client, tech):
        records = []
        batch = BatchProgress(ds)

        def publish(message):
            self.events.put((
                "batch",
                (
                    batch.global_percent,
                    message,
                    batch.snapshot(),
                ),
            ))

        for d in ds:
            start = now()
            result = "SIMULATION"
            detail = ""
            path = None

            def progress(p, phase):
                batch.update(d.path, p)

                local = (
                    "Progression indéterminée"
                    if p is None
                    else f"{min(p, 99):.0f} %"
                )

                publish(
                    f"{d.model} · {d.serial}\n"
                    f"{phase} · {local} · "
                    f"{str(now()-start).split('.')[0]}"
                )

            try:
                self.batch_control.checkpoint()

                validate_destination(self.output)

                self.batch_control.checkpoint()

                detail = execute_recipe(
                    d, progress,
                    cancelled=self.batch_control.cancelled,
                    indeterminate=(d.kind == "NVMe"),
                )

            except InterruptedError as exc:
                result = "ANNULATION"
                detail = str(exc)

            except Exception as exc:
                result = "ÉCHEC"
                detail = str(exc)

            try:
                pc = (
                    pc_info() if self.inventory else {
                        "Marque": "Lenovo (fictif)",
                        "Modèle": "ThinkPad (fictif)",
                        "N° de série": "DEMO-PC",
                    }
                )

                path = generate(
                    self.output,
                    d,
                    primaries[d.path],
                    pc,
                    start,
                    now(),
                    result,
                    detail,
                    True,
                    client,
                    tech,
                )

            except Exception as exc:
                result = "ÉCHEC EXPORT"
                detail = str(exc)

            state = (
                "TERMINE" if result == "SIMULATION"
                else "ANNULE" if result == "ANNULATION"
                else "ECHEC"
            )

            batch.finish(d.path, state)
            records.append((d, result, path))

            publish(
                f"{d.model} · {result} · {detail}"
            )

        if len(records) > 1:
            try:
                summary(self.output, records)
            except Exception as exc:
                self.events.put(("warning", str(exc)))

        self.events.put(("done", records))

    def poll(self):
        try:
            while True:
                k,v=self.events.get_nowait()
                if k=="progress":
                    self.update(*v)
                elif k=="batch":
                    percent, message, snapshot = v
                    self.update(percent, message)
                    self.update_batch(snapshot)

                    failed = any(
                        state in ("ECHEC", "ANNULE")
                        for _, _, state in snapshot
                    )

                    self.detail.configure(
                        foreground=(
                            "#F07878" if failed else COPPER
                        )
                    )
                elif k=="warning": messagebox.showerror("Export",v)
                elif k=="done":
                    self.running=False
                    self.stop_animation()

                    if hasattr(self, "cancel_button"):
                        self.cancel_button.configure(
                            state="disabled"
                        )
                    good=all(r=="SIMULATION" and p for _,r,p in v)
                    self.status.configure(text="SIMULATION TERMINÉE" if good else "SIMULATION AVEC ANOMALIES",fg="#74C69D" if good else "#F07878")
                    self.report.configure(text=f"Rapports : {sum(p is not None for _,_,p in v)}/{len(v)} — {self.output}")
                    self.button(self.body,"Historique des certificats",self.history).pack(pady=6)
                    self.button(self.body,"Retour",self.home).pack()
        except queue.Empty: pass
        self.root.after(70,self.poll)
    def close(self):
        if self.running: messagebox.showwarning("Simulation","Attendre la génération des rapports.")
        else: self.root.destroy()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--inventory",action="store_true",help="Lire lsblk sans accès en écriture")
    parser.add_argument("--output",default=str(Path.home()/"Thorinux-Recette"/"certificat"))
    args=parser.parse_args()
    root=tk.Tk();App(root,args.inventory,args.output);root.mainloop()
