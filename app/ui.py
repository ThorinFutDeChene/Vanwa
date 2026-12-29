"""Vanwa Eraser GUI. Simulation only, explicitly non-destructive."""
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from PIL import Image, ImageOps, ImageTk, ImageDraw
from pathlib import Path
import argparse, threading, queue, subprocess
from core import VERSION, fixtures, discover, pc_info, now, simulated, hdd_recipe, visible_fixtures, live_environment
from certificates import validate_destination
from recap_bridge import record_recap
from intervention_result import InterventionResult, pending_percent
from operation_report import OperationReport, record_operation
from history_view import HistoryView
import diagnostic_journal as diag
from diagnostic_view import show_diagnostics
from live_comfort import battery_display, disable_screen_sleep, check_sleep_policy
from identity import ERASER_NAME, CHECKPOINT
from computer_identity import capture_identity
from recipe_bridge import execute_recipe, method_label, recipe_decision
from batch_progress import BatchProgress
from live_admission import admissible, physical_method_label
from batch_control import BatchControl
from progress_clock import ProgressClock
from shutdown_control import (
    shutdown_message,
    request_poweroff,
    ShutdownAudit,
)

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


def clear_offer_text(disk, blocked):
    from native_report import CLEAR_SCOPE, CLEAR_LIMITS
    return (f"{disk.model} — {disk.serial}\n{disk.path} · {disk.size:,} octets\n\n"
            f"{blocked.reason} ({blocked.code})\n"
            "Aucune commande native n’a démarré. L’alternative n’est pas encore admise.\n\n"
            "Objectif proposé : CLEAR (écrasement logique suivi d’une relecture intégrale).\n"
            f"{CLEAR_SCOPE}\n{CLEAR_LIMITS}\n\n"
            "Si ton objectif exige PURGE, conserve le refus. "
            "Modifier explicitement l’objectif vers CLEAR pour demander un nouveau plan ?")


def clear_plan_text(disk, plan):
    from native_report import CLEAR_SCOPE, CLEAR_LIMITS
    return (f"{disk.model} — {disk.serial}\n"
            f"Support : {plan['path']} ({plan['major_minor']})\n"
            f"Capacité accessible : {plan['capacity']:,} octets\n"
            f"Secteur logique : {plan['logical_sector_size']} octets\n\n"
            "Méthode : un passage intégral d’écrasement logique, synchronisation, "
            "puis relecture et contrôle intégral.\n"
            "Niveau visé : CLEAR, attesté seulement après vérification réussie.\n"
            f"{CLEAR_SCOPE}\n{CLEAR_LIMITS}\n\n"
            "DESTRUCTION IRRÉVERSIBLE des données accessibles du seul support indiqué. "
            "Confirmer ce plan CLEAR ?")


class ClearConsentDialog:
    """Explicit, default-refused modal; close/escape is never agreement."""
    def __init__(self, parent, title, text, accept_label, refuse_label):
        self.answer = False
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        self.window.transient(parent)
        self.window.configure(bg=BG)
        self.window.protocol("WM_DELETE_WINDOW", self.refuse)
        self.window.bind("<Escape>", lambda _event: self.refuse())
        frame = tk.Frame(self.window, bg=BG, padx=20, pady=15)
        frame.pack(fill="both", expand=True)
        self.description = tk.Label(frame, text=text, wraplength=620,
                                    bg=BG, fg=FG, justify="left")
        self.description.pack(fill="x", pady=(0, 15))
        actions = tk.Frame(frame, bg=BG)
        actions.pack(fill="x")
        self.refuse_button = ttk.Button(actions, text=refuse_label, command=self.refuse)
        self.refuse_button.pack(side="left")
        self.accept_button = ttk.Button(actions, text=accept_label, command=self.accept)
        self.accept_button.pack(side="right")
        self.window.wait_visibility()
        self.window.grab_set()
        self.refuse_button.focus_set()

    def refuse(self):
        self.answer = False
        self.window.destroy()

    def accept(self):
        self.answer = True
        self.window.destroy()

    def wait(self):
        self.window.wait_window()
        return self.answer


def ask_clear_offer(parent, disk, blocked):
    return ClearConsentDialog(
        parent, "Objectif d’assainissement du SSD", clear_offer_text(disk, blocked),
        "Modifier l’objectif vers CLEAR", "Conserver le refus",
    ).wait()


def ask_clear_plan(parent, disk, plan):
    return ClearConsentDialog(
        parent, "Confirmation du plan CLEAR", clear_plan_text(disk, plan),
        "Confirmer l’effacement CLEAR", "Annuler",
    ).wait()

class App:
    def __init__(
        self, root, inventory, output,
        live_shutdown=False,
    ):
        self.root = root
        diag.install_tk_hook(root)
        self.output = Path(output)

        # Une détection impossible ne doit jamais autoriser
        # le retour vers les supports fictifs.
        try:
            self.live_mode = live_environment()
        except OSError:
            self.live_mode = True

        self.physical_mode = bool(self.live_mode and live_shutdown)
        self.live_mode = self.live_mode or live_shutdown
        self.screen_issues = disable_screen_sleep(self.live_mode)
        self.sleep_issues = check_sleep_policy(self.physical_mode)
        self.inventory = bool(inventory or self.live_mode)
        self.logo=Image.open(LOGO).convert("RGBA"); self.events=queue.Queue(); self.running=False
        root.title(f"{ERASER_NAME} | v{VERSION} — {CHECKPOINT}"); root.geometry("1000x720"); root.minsize(800,600); root.configure(bg=BG)
        if self.live_mode:
            root.attributes("-fullscreen", True)

        self.batch_control = BatchControl()
        self.live_shutdown = live_shutdown
        self.last_operation_records = ()
        self.summary_failed = False
        self.shutdown_pending = False
        self.ata_recheck_active = False
        self.previous_firmware_uncertain = False
        self.progress_clock = ProgressClock()
        self.estimate_allowed = False
        self.clock_job = None
        self.animation_angle = 0
        self.animation_job = None
        self.progress_value = 0
        root.protocol("WM_DELETE_WINDOW",self.close)
        style=ttk.Style(); style.theme_use("clam")
        style.configure("TButton", background=PANEL, foreground=FG, bordercolor="#303844", padding=7)
        style.map("TButton", background=[("disabled", "#303844"), ("active", COPPER)],
                  foreground=[("disabled", MUTED), ("active", BG)])
        style.configure("Battery.Horizontal.TProgressbar", background="#74C69D", troughcolor=PANEL, bordercolor=PANEL)
        style.configure("LowBattery.Horizontal.TProgressbar", background="#F07878", troughcolor=PANEL, bordercolor=PANEL)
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
        power = tk.Frame(head, bg=BG)
        power.pack(side="right", anchor="ne")
        self.battery_label = self.label(power, "Batterie : --", 10, MUTED)
        self.battery_label.pack(anchor="e")
        self.battery_bar = ttk.Progressbar(power, mode="determinate", maximum=100,
                                           length=155, style="Battery.Horizontal.TProgressbar")
        self.battery_bar.pack(anchor="e", pady=(2, 4))
        self.label(power,f"v{VERSION} — {CHECKPOINT}",10,MUTED).pack(anchor="e")
        if self.screen_issues or self.sleep_issues:
            self.label(power, "Protection antiveille non confirmée", 9, "#F07878").pack(anchor="e")
        self.refresh_battery()
        tk.Frame(outer,height=2,bg=COPPER).pack(fill="x",pady=12)
        self.label(outer,"LIVE — EFFACEMENT IRREVERSIBLE" if self.physical_mode else "RECETTE • SIMULATION — aucun effacement physique possible",11,COPPER,True).pack(anchor="w",pady=(0,8))
        self.body=tk.Frame(outer,bg=BG); self.body.pack(fill="both",expand=True)
        self.home()
        self.root.after(70,self.poll)
    def refresh_battery(self):
        reading = battery_display(diag.power_snapshot())
        self.battery_label.configure(text=reading.text,
                                     fg="#F07878" if reading.low else MUTED)
        if reading.percent is None:
            self.battery_bar.pack_forget()
        else:
            if not self.battery_bar.winfo_manager():
                self.battery_bar.pack(anchor="e", pady=(2, 4), after=self.battery_label)
            self.battery_bar.configure(value=reading.percent,
                style="LowBattery.Horizontal.TProgressbar" if reading.low else "Battery.Horizontal.TProgressbar")
        self.root.after(5000, self.refresh_battery)

    def label(self,parent,text,size=12,color=FG,bold=False):
        return tk.Label(parent,text=text,font=("Orbitron" if bold else "DejaVu Sans",size,"bold" if bold else "normal"),fg=color,bg=BG,wraplength=850,justify="left")
    def button(self,parent,text,command,primary=False):
        return tk.Button(parent,text=text,command=command,bg="#913C3C" if primary else PANEL,fg=FG,activebackground=COPPER,activeforeground=BG,disabledforeground=MUTED,relief="flat",padx=14,pady=9,font=("DejaVu Sans",11,"bold"))
    def clear(self):
        for w in self.body.winfo_children(): w.destroy()
    def home(self):
        if (getattr(self, "running", False) is True or getattr(self, "shutdown_pending", False) is True
                or getattr(self, "ata_recheck_active", False) is True or App.documents_pending(self)):
            return

        self.last_intervention_result = None
        self.document_recovery = None
        self.final_actions = None
        self.final_power_actions = None
        self.last_operation_records = ()
        self.summary_failed = False
        self.shutdown_pending = False
        self.clear()
        self.label(self.body,"Périphériques détectés",16,FG,True).pack(anchor="w",pady=6)
        try: self.disks=discover() if self.inventory else visible_fixtures()
        except Exception as e:
            self.disks=[]; messagebox.showerror("Inventaire",str(e))
        columns=("model","type","cap","serial","status","method")
        self.tree=ttk.Treeview(self.body,columns=columns,show="headings",selectmode="extended",height=6)
        for c,title,w in zip(columns,("Support","Type","Capacité","N° de série","État","Méthode" if self.physical_mode else "Méthode simulée"),(210,75,90,160,320,280)):
            self.tree.heading(c,text=title); self.tree.column(c,width=w,minwidth=60)
        for i,d in enumerate(self.disks):
            self.tree.insert("", "end",iid=str(i),values=(d.model,d.kind,f"{d.size/1e9:.0f} Go",d.serial,("Admissible" if admissible(d) else d.blocked or "Bloque") if self.physical_mode else d.blocked or "Disponible en simulation",physical_method_label(d) if self.physical_mode else method_label(d)))
        self.tree.pack(fill="both",expand=True,pady=5)
        self.label(self.body,"Sélection multiple : Ctrl + clic. Les supports bloqués ne sont jamais traités.",10,MUTED).pack(anchor="w")
        line=tk.Frame(self.body,bg=BG); line.pack(fill="x",pady=8)
        self.label(line,"Client").pack(side="left"); self.client=tk.Entry(line,width=19); self.client.pack(side="left",padx=6)
        self.label(self.body,"SSD SATA : méthode native prioritaire ; CLEAR seulement après refus admissible et accord explicite (pas PURGE)." if self.physical_mode else "Méthode : sélection automatique selon le support (simulation)",11).pack(anchor="w")
        self.label(self.body,"Support Vanwa exclu de l’inventaire • Rapports techniques JSON",11,"#74C69D").pack(anchor="w",pady=4)
        actions=tk.Frame(self.body,bg=BG); actions.pack(fill="x",pady=8)
        self.button(actions,"Actualiser",self.home).pack(side="left")
        if not self.live_mode:
            self.button(
                actions,
                "Inventaire réel" if not self.inventory
                else "Disques fictifs",
                self.toggle_inventory,
            ).pack(side="left", padx=4)
        self.button(actions,"Historique des certificats",self.history).pack(side="left",padx=8)
        self.button(actions,"Diagnostics IA",lambda: show_diagnostics(self.root, Path(self.output).absolute().parent)).pack(side="left",padx=8)
        if self.physical_mode:
            self.button(actions, "Vérifier SSD ATA", self.check_selected_ata).pack(side="left", padx=4)
        self.button(actions,"EFFACER LES SUPPORTS" if self.physical_mode else "LANCER LA SIMULATION",self.confirm,True).pack(side="right")
        if self.physical_mode:
            self.power_controls = tk.Frame(self.body, bg=BG)
            self.power_controls.pack(fill="x", pady=(0, 4))
            App.add_power_buttons(self, self.power_controls, idle=True)

    def add_power_buttons(self, parent, *, idle=False):
        # Separate row: these actions must remain legible on small screens.
        self.power_state = self.label(parent, "", 10, MUTED)
        self.power_state.pack(side="left", fill="x", expand=True)
        self.shutdown_button = self.button(parent, "Éteindre le PC", lambda: App.shutdown(self, idle=idle))
        self.restart_button = self.button(parent, "Redémarrer le PC", lambda: App.shutdown(self, idle=idle, action="reboot"))
        self.restart_button.pack(side="right", padx=(5, 0))
        self.shutdown_button.pack(side="right", padx=5)
    def toggle_inventory(self):
        if self.live_mode:
            self.inventory = True
            return

        self.inventory = not self.inventory
        self.home()
    def history(self):
        if self.running or self.shutdown_pending:
            return

        self.clear()
        self.history_view = HistoryView(self)

    def check_selected_ata(self):
        if self.running or self.shutdown_pending or App.documents_pending(self):
            return
        selected = [self.disks[int(x)] for x in self.tree.selection()]
        if len(selected) != 1 or selected[0].kind != "SSD" or not admissible(selected[0]):
            return messagebox.showwarning("Vérification ATA", "Sélectionne un seul SSD SATA admissible.")
        self.show_ata_recheck(selected[0])

    def show_ata_recheck(self, disk, previous_journal="", previous_report=""):
        if (not self.physical_mode or self.running or self.shutdown_pending
                or App.documents_pending(self) or disk.kind != "SSD" or not admissible(disk)):
            return
        from ata_recheck_view import ATARecheckView
        ATARecheckView(self, disk, previous_journal=previous_journal, previous_report=previous_report)

    def confirm(self):
        if (getattr(self, "ata_recheck_active", False) is True or getattr(self, "shutdown_pending", False) is True
                or getattr(self, "running", False) is True or App.documents_pending(self)):
            return
        ds=[self.disks[int(x)] for x in self.tree.selection()]
        if self.physical_mode and any(not admissible(d) for d in ds):
            return messagebox.showerror("Support", "Support physique non admissible.")
        if not ds: return messagebox.showwarning("Sélection","Sélectionne au moins un support.")
        if not self.physical_mode and any(not recipe_decision(d).allowed for d in ds): return messagebox.showerror("Support protégé","Un support sélectionné est bloqué.")
        if self.physical_mode:
            self.screen_issues = disable_screen_sleep(True)
            self.sleep_issues = check_sleep_policy(True)
            if self.screen_issues or self.sleep_issues:
                issues = self.screen_issues + self.sleep_issues
                return messagebox.showerror("Protection antiveille non confirmée",
                    "Effacement non lancé. Contrôler la session Live :\n" +
                    "\n".join(str(item.get('operation')) + " : " + str(item.get('error', 'échec')) for item in issues))
        try: validate_destination(self.output)
        except OSError as e: return messagebox.showerror("Certificats",str(e))
        targets = "\n\n".join(
            f"{d.model} — {d.serial}\n{d.path} · {d.capacity}\n"
            f"{physical_method_label(d) if self.physical_mode else method_label(d)}"
            for d in ds
        )
        warning = (
            "DESTRUCTION IRRÉVERSIBLE DES DONNÉES des supports suivants :"
            if self.physical_mode else
            "Simuler le traitement des supports suivants (aucun effacement physique) :"
        )
        if not messagebox.askyesno(
            "Confirmer l’effacement" if self.physical_mode else "Confirmer la simulation",
            f"{warning}\n\n{targets}\n\nLancer le traitement ?",
            default=messagebox.NO,
        ):
            return
        # Aucun support n'est désigné système/secondaire sans preuve.
        # Chaque rapport identifiera l'ordinateur de traitement.
        primaries = {d.path: None for d in ds}
        client,tech=self.client.get(),""
        self.signature_saved = False
        self.last_operation_records = ()
        self.summary_failed = False
        self.shutdown_pending = False
        self.clear(); self.running=True
        self.status=self.label(self.body,"EFFACEMENT PHYSIQUE EN COURS" if self.physical_mode else "EFFACEMENT SIMULÉ EN COURS",17,FG,True);self.status.pack(pady=5)
        self.radial=tk.Label(self.body,bg=BG);self.radial.pack()
        self.pct=self.label(self.body,"0 %",27,COPPER,True);self.pct.pack()
        self.detail = self.label(
            self.body, "Préparation…", 12
        )
        self.detail.configure(justify="center")
        self.detail.pack(pady=10)
        self.report = self.label(
            self.body,
            f"{len(ds)} support(s) sélectionné(s)",
            11,
            MUTED,
        )
        self.report.pack(pady=5)

        self.clock_label = self.label(
            self.body, "", 12, MUTED
        )
        self.clock_label.configure(justify="center")
        self.clock_label.pack(pady=6)
        self.batch_control.reset()

        self.cancel_button = ttk.Button(
            self.body,
            text="Interrompre le traitement" if getattr(self, "physical_mode", False) else "Interrompre la simulation",
            command=self.request_cancel,
        )

        self.cancel_button.pack(pady=5)

        self.progress_clock.start()

        # Only a single HDD has a sufficiently homogeneous
        # simulated write/read workload for this estimate.
        self.estimate_allowed = (
            len(ds) == 1 and ds[0].kind == "HDD"
        )

        self.refresh_clock()
        self.update(0, "Préparation")
        threading.Thread(target=self.worker,args=(ds,primaries,client,tech),daemon=True).start()
    def refresh_clock(self):
        self.clock_job = None

        if not self.running:
            return

        self.clock_label.configure(
            text=self.progress_clock.display(
                self.estimate_allowed
            )
        )

        self.clock_job = self.root.after(
            1000, self.refresh_clock
        )

    def stop_animation(self):
        if self.animation_job is not None:
            self.root.after_cancel(self.animation_job)
            self.animation_job = None

    def render_progress(self):
        size = max(
            160, min(320, self.root.winfo_height()-440)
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
                text=f"{int(p)} %",
                font=("Orbitron", 27, "bold"),
            )
            self.render_progress()

        self.detail.configure(text=message)

    def request_cancel(self):
        if not self.running:
            return

        if (
            self.batch_control.cancelled()
            or self.batch_control.finalizing()
        ):
            return

        if not messagebox.askyesno(
            "Interruption",
            "Interrompre le traitement ?\n\n"
            "Une operation firmware deja lancee peut continuer.\n\n"
            "Les supports déjà terminés conserveront "
            "leurs résultats.",
        ):
            return

        if not self.running:
            return

        if not self.batch_control.request_cancel():
            return

        self.cancel_button.configure(
            text="Interruption demandée...",
            state="disabled",
        )

    def worker(self, ds, primaries, client, tech):
        from document_recovery import DocumentRecovery

        self.document_recovery = None
        from storage_guard import StorageGuard

        records = []
        selected = ()
        recap_path = None
        recap_error = ""
        import uuid
        import logging
        from dataclasses import replace
        journals = {}
        journal_scope = diag.CURRENT.set(None)
        handler = diag.install_logging_handler()

        try:
            selected = tuple(ds)
            ds = selected
            intervention_id = str(uuid.uuid4())
            metadata = diag.environment(live=bool(getattr(self, "live_shutdown", False)))
            for disk in selected:
                journals[disk.path] = diag.Journal(
                    self.output, intervention_id, disk, metadata,
                    live=bool(getattr(self, "live_shutdown", False)),
                )
            for journal in journals.values():
                journal.emit("storage.preflight.start")
                for issue in getattr(self, "screen_issues", []):
                    journal.emit("live.screen_sleep.unconfirmed", "WARNING", issue=issue)
                if getattr(self, "physical_mode", False):
                    journal.emit("live.sleep_policy.checked", screen_confirmed=not getattr(self, "screen_issues", []),
                                 system_confirmed=not getattr(self, "sleep_issues", []))
            storage_guard = StorageGuard.capture(
                self.output
            )
            intervention_start = now()
            qualified_publication_date = None
            if getattr(self, "physical_mode", False):
                for journal in journals.values():
                    journal.emit("certificate.publication_preflight.start", date=intervention_start.date().isoformat())
                storage_guard.qualify_publication(intervention_start.date())
                qualified_publication_date = intervention_start.date()
                for journal in journals.values():
                    journal.emit("certificate.publication_preflight.complete", date=qualified_publication_date.isoformat())
            for journal in journals.values():
                journal.emit("storage.preflight.complete", identity=storage_guard.identity)

            self.document_recovery = DocumentRecovery(
                storage_guard, primaries,
                intervention_start, intervention_start,
                client, tech,
            )

            batch = BatchProgress(ds)

            computer_snapshot = capture_identity(
                self.inventory,
                primaries,
            )
            self.document_recovery.computer_snapshot = computer_snapshot

            def publish(message):
                self.events.put((
                    "batch",
                    (
                        pending_percent(batch.global_percent),
                        message,
                        batch.snapshot(),
                    ),
                ))

            for index, d in enumerate(ds, start=1):
                diag.CURRENT.set(journals[d.path])
                diag.event("support.start", index=index, count=len(ds), primary=primaries[d.path],
                           physical=bool(getattr(self, "physical_mode", False)), computer=computer_snapshot)
                storage_guard.check()
                start = now()
                result = "SIMULATION"
                detail = ""
                path = None
                physical_metrics = None
                native_metrics = None
                physical_attempt = None
                execution_entered = False
                native_not_confirmed = False
                active_method = (
                    physical_method_label(d)
                    if getattr(self, "physical_mode", False)
                    else method_label(d)
                )

                def progress(p, phase):
                    diag.progress(p, phase)
                    batch.update(d.path, p)

                    publish(
                        f"Support {index}/{len(ds)} — {d.model}\n"
                        f"{active_method}\n"
                        f"{phase}"
                    )

                try:
                    self.batch_control.checkpoint()

                    self.batch_control.checkpoint()

                    storage_guard.check()
                    validate_destination(self.output)
                    storage_guard.check()

                    if getattr(self, "physical_mode", False) and start.date() != qualified_publication_date:
                        diag.event("certificate.publication_preflight.start", date=start.date().isoformat())
                        storage_guard.qualify_publication(start.date())
                        qualified_publication_date = start.date()
                        diag.event("certificate.publication_preflight.complete", date=qualified_publication_date.isoformat())
                    diag.event("engine.start", method=active_method)
                    if getattr(self, "physical_mode", False):
                        execution_entered = True
                        if d.kind == "HDD":
                            from live_client import execute
                            from hdd_measurements import STATES

                            physical_metrics = execute(
                                d, progress,
                                self.batch_control.cancelled
                            )

                            result = STATES[physical_metrics["state"]]
                            detail = physical_metrics["detail"]

                        else:
                            from live_ssd_client import execute_adaptive
                            from native_report import NATIVE_STATES
                            from native_methods import ATA_CLEAR_METHOD

                            def ask_operator(action):
                                # Worker remains in preparation; no destructive
                                # command is sent while consent is pending.
                                if self.batch_control.cancelled() or getattr(self, "root", None) is None:
                                    return False
                                answer = []
                                ready = threading.Event()

                                def ask():
                                    try:
                                        if not self.batch_control.cancelled():
                                            answer.append(action() is True)
                                    finally:
                                        ready.set()

                                self.root.after(0, ask)
                                while not ready.wait(.2):
                                    if self.batch_control.cancelled():
                                        return False
                                return bool(answer and answer[0]) and not self.batch_control.cancelled()

                            def offer_clear(blocked):
                                nonlocal active_method
                                # A deliberate change of objective is distinct
                                # from the later destructive plan confirmation.
                                publish(f"{d.model} — natif non démarré ; décision CLEAR attendue")
                                accepted = ask_operator(lambda: ask_clear_offer(self.root, d, blocked))
                                if accepted:
                                    active_method = ATA_CLEAR_METHOD
                                    publish(f"{d.model} — objectif CLEAR accepté ; nouveau précontrôle")
                                return accepted

                            def confirm_native(plan):
                                nonlocal active_method
                                active_method = plan["method"]
                                publish(f"{d.model} — {active_method} ; confirmation attendue")
                                if active_method == ATA_CLEAR_METHOD:
                                    return ask_operator(lambda: ask_clear_plan(self.root, d, plan))
                                return ask_operator(lambda: messagebox.askyesno(
                                    "Confirmation native",
                                    f"{d.model} — {d.serial}\n"
                                    f"{plan['path']} · {plan['capacity']:,} octets\n"
                                    f"{active_method}\n\n"
                                    "Effacement irréversible selon le périmètre du plan natif. "
                                    "Aucune attestation PURGE automatique. Confirmer cette méthode ?",
                                    default=messagebox.NO,
                                ))

                            native = execute_adaptive(
                                d, confirm_native, progress,
                                self.batch_control.cancelled, offer_clear,
                                allow_clear=not getattr(self, "previous_firmware_uncertain", False),
                            )

                            if native is None:
                                native_not_confirmed = True
                                raise InterruptedError(
                                    "Operation native non confirmee"
                                )

                            native_metrics = native.to_dict()
                            result = NATIVE_STATES[native.state]
                            detail = native.detail
                            if native.method == ATA_CLEAR_METHOD:
                                from native_report import CLEAR_LIMITS
                                detail = f"{detail} — CLEAR, périmètre logique adressable uniquement. {CLEAR_LIMITS}"
                            if result in ("INDÉTERMINÉ", "ANNULATION"):
                                self.previous_firmware_uncertain = True
                    else:
                        detail = execute_recipe(
                            d, progress,
                            cancelled=self.batch_control.cancelled,
                            indeterminate=(d.kind == "NVMe"),
                        )

                except InterruptedError as exc:
                    diag.failure("engine.cancelled", exc)
                    result = "ANNULATION"
                    detail = str(exc)
                    if getattr(self, "physical_mode", False):
                        physical_metrics = native_metrics = None
                        known_not_started = not execution_entered or native_not_confirmed
                        physical_attempt = {
                            "status": "not_started" if known_not_started else "unconfirmed",
                            "code": "CANCELLED_BEFORE_START" if known_not_started else "CANCELLED_RESULT_UNCONFIRMED",
                            "phase": "preflight" if known_not_started else "execution",
                            "journal_id": journals[d.path].name,
                        }
                        detail = ("Effacement non démarré : annulation."
                                  if known_not_started else
                                  "Annulation demandée ; résultat physique non confirmé.")

                except Exception as exc:
                    diag.failure("engine.exception", exc)
                    result = "ÉCHEC"
                    detail = str(exc)
                    if getattr(self, "physical_mode", False):
                        physical_metrics = native_metrics = None
                        from ssd_preflight_error import SSDPreflightBlocked
                        blocked = isinstance(exc, SSDPreflightBlocked)
                        known_not_started = blocked or not execution_entered
                        result = "BLOQUÉ" if known_not_started else "INDÉTERMINÉ"
                        detail = (exc.reason if blocked else
                                  "Précontrôle interrompu : effacement non démarré (voir diagnostic)."
                                  if known_not_started else
                                  "Résultat physique non confirmé ; consulter le diagnostic.")
                        physical_attempt = {
                            "status": "not_started" if known_not_started else "unconfirmed",
                            "code": exc.code if blocked else
                                    "PREFLIGHT_FAILED" if known_not_started else "EXECUTION_RESULT_UNCONFIRMED",
                            "phase": "preflight" if known_not_started else "execution",
                            "journal_id": journals[d.path].name,
                        }

                if getattr(self, "physical_mode", False) and physical_attempt is not None and physical_attempt["status"] == "unconfirmed":
                    self.previous_firmware_uncertain = True

                end = now()
                diag.event("engine.result", "ERROR" if result in ("ÉCHEC", "ANNULATION", "BLOQUÉ", "INDÉTERMINÉ") else "INFO",
                           result=result, detail=str(detail), physical_metrics=physical_metrics,
                           native_metrics=native_metrics, physical_attempt=physical_attempt, virtual_metrics=getattr(detail, "virtual_metrics", None))
                diag.event("certificate.export.start", output=str(Path(self.output).absolute()))

                try:
                    if (
                        getattr(self, "physical_mode", False)
                        and physical_metrics is None
                        and native_metrics is None
                        and physical_attempt is None
                    ):
                        raise RuntimeError("Resultat physique non disponible : aucun rapport de simulation emis")
                    outcome = record_operation(
                        self.output,
                        d,
                        primaries[d.path],
                        computer_snapshot,
                        start,
                        end,
                        result,
                        detail,
                        client,
                        tech,
                        storage_guard=storage_guard,
                        **({"physical_metrics": physical_metrics} if physical_metrics is not None else {}),
                        **({"native_metrics": native_metrics} if native_metrics is not None else {}),
                        **({"physical_attempt": physical_attempt, "attempted_method": active_method} if physical_attempt is not None else {}),
                    )

                except Exception as exc:
                    diag.failure("certificate.export.exception", exc)
                    outcome = OperationReport(
                        technical_result=result,
                        technical_detail=detail,
                        method=active_method,
                        export_error=f"{type(exc).__name__}: {exc}",
                    )

                diag.event("certificate.export.result", "ERROR" if not outcome.exported else "INFO",
                           exported=outcome.exported, result=outcome.technical_result,
                           method=outcome.method, path=outcome.path, export_error=outcome.export_error,
                           recoverable=outcome.recoverable)
                records.append((d, outcome))
                batch.finish(d.path, outcome.batch_state)

                message = (
                    f"{d.model} · {outcome.display_result}"
                    f" · {outcome.technical_detail}"
                )

                if outcome.export_error:
                    message += (
                        f" · Export : {outcome.export_error}"
                    )

                publish(message)

                storage_guard.check()

            diag.CURRENT.set(None)
            for journal in journals.values():
                journal.emit("batch.finalization.start")
            self.batch_control.begin_finalization()
            self.events.put(("finalizing", None))

            if len(records) > 1:
                publish("Finalisation — enregistrement du récapitulatif")

                try:
                    storage_guard.check()

                    self.document_recovery.end = now()

                    if getattr(self, "root", None) is not None:
                        recap_path = self.document_recovery.save_recap(
                            records
                        )
                    else:
                        recap_path = record_recap(
                            self.output,
                            records,
                            primaries,
                            intervention_start,
                            self.document_recovery.end,
                            client,
                            tech,
                            **({"computer_snapshot": computer_snapshot}
                               if all(value is None for value in primaries.values()) else {}),
                        )

                except Exception as exc:
                    for journal in journals.values():
                        journal.emit("recap.exception", "ERROR", exception=diag.exception_data(exc))
                    recap_error = f"{type(exc).__name__}: {exc}"

            final_result = InterventionResult(
                records,
                recap_path=recap_path,
                recap_error=recap_error,
            )

        except Exception as exc:
            for journal in journals.values():
                journal.emit("batch.exception", "ERROR", exception=diag.exception_data(exc))
            self.batch_control.begin_finalization()

            processed_paths = {
                disk.path for disk, _ in records
            }

            unresolved = tuple(
                disk for disk in selected
                if disk.path not in processed_paths
            )

            final_result = InterventionResult(
                records,
                recap_path=recap_path,
                recap_error=recap_error,
                internal_error=(
                    f"{type(exc).__name__}: {exc}"
                ),
                unresolved=unresolved,
            )

        if self.document_recovery is not None:
            self.document_recovery.end = now()

        journal_errors = []
        try:
            outcomes = {disk.path: outcome for disk, outcome in final_result.records}
            for disk_path, journal in journals.items():
                outcome = outcomes.get(disk_path)
                success = bool(outcome and outcome.successful and not final_result.recap_failed
                               and not final_result.internal_error)
                try:
                    if success and outcome.technical_result=="SUCCÈS":
                        try:
                            from operation_report import confirm_physical_report_before_cleanup
                            report_id=confirm_physical_report_before_cleanup(outcome,storage_guard)
                            journal.emit("certificate.final_readback",report_id=report_id,exact=True)
                        except Exception as exc:
                            # Preserve evidence rather than treating an old export
                            # success as proof the final bytes remain on VANWA_DATA.
                            success=False
                            journal.emit("certificate.final_readback","ERROR",exception=diag.exception_data(exc,include_message=False))
                            journal_errors.append("Rapport physique final non confirmé ; journal conservé")
                    if not journal.finish(success, status=final_result.status,
                                          report_path=outcome.path if outcome else None,
                                          recap_path=final_result.recap_path,
                                          internal_error=final_result.internal_error,
                                          recap_error=final_result.recap_error):
                        journal_errors.append(journal.last_error or "Diagnostic incomplet")
                except Exception as exc:
                    journal_errors.append(str(exc))
                    journal.close()
        finally:
            logging.getLogger().removeHandler(handler)
            diag.CURRENT.reset(journal_scope)
        if journal_errors:
            final_result = replace(final_result, internal_error="; ".join(
                x for x in (final_result.internal_error, "Journal: " + "; ".join(journal_errors)) if x))
        self.events.put(("done", final_result))

    def poll(self):
        try:
            while True:
                k,v=self.events.get_nowait()
                if k=="progress":
                    self.update(*v)
                elif k=="batch":
                    percent, message, snapshot = v
                    self.progress_clock.update(percent)
                    self.update(percent, message)

                    failed = any(
                        state in ("ECHEC", "ANNULE")
                        for _, _, state in snapshot
                    )

                    self.detail.configure(
                        foreground=(
                            "#F07878" if failed else COPPER
                        )
                    )
                elif k=="finalizing":
                    self.estimate_allowed = False
                    self.cancel_button.configure(state="disabled")
                    self.cancel_button.pack_forget()
                    self.status.configure(text="FINALISATION")
                    self.clock_label.configure(
                        text=self.progress_clock.display(False)
                    )
                elif k=="done":
                    result = v
                    self.last_intervention_result = result
                    self.summary_failed = (
                        result.recap_failed
                        or bool(result.internal_error)
                    )
                    self.last_operation_records = result.records
                    if getattr(self, "physical_mode", False) and (result.unresolved_count or any(
                            outcome.technical_result in ("INDÉTERMINÉ", "ANNULATION") for _, outcome in result.records)):
                        self.previous_firmware_uncertain = True
                    self.running = False
                    self.progress_clock.update(result.final_percent)
                    self.update(
                        result.final_percent,
                        "Finalisation terminée"
                        if result.successful
                        else "Finalisation avec anomalies",
                    )
                    self.progress_clock.stop()

                    if self.clock_job is not None:
                        self.root.after_cancel(self.clock_job)
                        self.clock_job = None

                    self.clock_label.configure(
                        text=self.progress_clock.display()
                    )

                    self.stop_animation()

                    if hasattr(self, "cancel_button"):
                        self.cancel_button.configure(
                            state="disabled"
                        )
                        self.cancel_button.pack_forget()
                    good = result.successful

                    labels = {
                        "SUCCESS": ("TRAITEMENT TERMINÉ" if getattr(self, "physical_mode", False) else "SIMULATION TERMINÉE"),
                        "INTERNAL_ERROR": "ERREUR INTERNE",
                        "FAILED": ("TRAITEMENT AVEC ANOMALIES" if getattr(self, "physical_mode", False) else "SIMULATION AVEC ANOMALIES"),
                        "EXPORT_FAILED": "ERREUR D'ENREGISTREMENT",
                        "CANCELLED": ("TRAITEMENT ANNULÉ" if getattr(self, "physical_mode", False) else "SIMULATION ANNULÉE"),
                    }

                    color = (
                        "#74C69D" if good
                        else COPPER if result.status == "CANCELLED"
                        else "#F07878"
                    )

                    self.status.configure(
                        text=labels[result.status],
                        fg=color,
                    )

                    report_text = (
                        f"Rapports enregistrés : "
                        f"{result.exported}/{result.total}"
                    )

                    if result.recap_required:
                        report_text += (
                            " · Récapitulatif enregistré"
                            if result.recap_exported
                            else " · Récapitulatif non enregistré"
                        )

                    self.report.configure(text=report_text)

                    successful = result.successful_supports
                    failed = result.technical_failure
                    cancelled = result.cancelled
                    export_failed = result.export_failed

                    lines = [
                        f"{result.total} support(s) pris en charge",
                        f"{successful} traitement(s) réussi(s)",
                        "Vanwa reste ouvert : aucune extinction automatique.",
                    ]

                    if result.internal_error:
                        lines.append(
                            "Intervention interrompue : erreur interne"
                        )

                    if result.unresolved_count:
                        lines.append(
                            f"{result.unresolved_count} support(s) "
                            "sans résultat confirmé"
                        )

                        lines.extend(
                            f"  — {disk.model} ({disk.serial})"
                            for disk in result.unresolved
                        )

                    if failed:
                        lines.append(
                            f"{failed} échec(s) technique(s)"
                        )

                    from native_methods import ATA_CLEAR_METHOD
                    for disk, outcome in result.records:
                        if outcome.technical_result not in ("SIMULATION", "SUCCÈS"):
                            lines.append(f"{disk.model} : {outcome.technical_result} — {outcome.technical_detail}")
                        elif outcome.technical_result == "SUCCÈS" and outcome.method == ATA_CLEAR_METHOD:
                            lines.append(f"{disk.model} : CLEAR vérifié (capacité logique adressable uniquement ; "
                                         "les zones non accessibles peuvent subsister, aucune attestation PURGE). "
                                         "Consulter le journal technique conservé en cas de refus initial.")

                    if cancelled:
                        lines.append(
                            f"{cancelled} annulation(s)"
                        )

                    if export_failed:
                        lines.append(
                            f"{export_failed} erreur(s) d'enregistrement"
                        )

                    if result.recap_failed:
                        lines.append(
                            "Échec d'enregistrement du récapitulatif"
                        )

                    self.detail.configure(
                        text="\n".join(lines),
                        foreground=color,
                    )

                    errors = [
                        f"{disk.model} ({disk.serial}) : "
                        f"{outcome.display_result} — "
                        f"{'Réexport possible' if outcome.recoverable else 'Rapport non réexportable'} : "
                        f"{outcome.export_error}"
                        for disk, outcome in result.records
                        if not outcome.exported
                    ]

                    if result.recap_failed:
                        errors.append(
                            "Récapitulatif : " + result.recap_error
                        )

                    previous_actions = getattr(
                        self, "final_actions", None
                    )

                    if previous_actions is not None:
                        previous_actions.destroy()

                    final_actions = tk.Frame(
                        self.body, bg=BG
                    )

                    self.final_actions = final_actions
                    final_actions.pack(pady=5)

                    self.return_button = self.button(
                        final_actions, "Retour", self.home
                    )
                    self.return_button.pack(
                        side="left", padx=5
                    )

                    if result.records and not result.export_failed and not result.recap_failed and not result.internal_error:
                        self.button(final_actions, "Signer le rapport", lambda: App.sign_report(self)).pack(side="left", padx=5)

                    old_power = getattr(self, "final_power_actions", None)
                    if old_power is not None and old_power.winfo_exists():
                        old_power.destroy()
                    power_actions = self.final_power_actions = tk.Frame(self.body, bg=BG)
                    power_actions.pack(fill="x", pady=5)
                    App.add_power_buttons(self, power_actions)

                    from document_recovery import recovery_required, recovery_possible

                    # A blocked ATA attempt may be checked again without
                    # authorizing any erase. Link to the incident if available.
                    from ata_recheck import frozen_targets
                    frozen = frozen_targets(result.records) if getattr(self, "physical_mode", False) else ()
                    if len(frozen) == 1 and not recovery_required(result):
                        target, journal, report = frozen[0]
                        self.button(final_actions, "Vérifier de nouveau le SSD",
                            lambda: App.show_ata_recheck(self, target, journal, report)).pack(side="left", padx=5)
                    elif frozen:
                        lines.append("Pour vérifier un SSD gelé, retourne à l’inventaire et sélectionne-le seul.")
                        self.detail.configure(text="\n".join(lines))

                    if recovery_required(result):
                        if recovery_possible(result):
                            self.button(
                                final_actions,
                                "Reexporter les rapports",
                                lambda: App.retry_documents(self),
                            ).pack(side="left", padx=5)

                        self.return_button.configure(
                            state="disabled"
                        )

                        self.button(
                            final_actions,
                            "Abandonner les exports",
                            lambda: App.abandon_documents(self),
                        ).pack(side="left", padx=5)

                    recovery = getattr(
                        self, "document_recovery", None
                    )

                    if recovery is not None:
                        try:
                            pending = recovery.pending_files()

                            if pending:
                                errors.append(
                                    f"{len(pending)} fichier(s) "
                                    "temporaire(s) detecte(s). "
                                    "Aucune suppression automatique."
                                )
                        except Exception:
                            pass

                    if result.internal_error:
                        errors.insert(
                            0,
                            "Erreur interne : "
                            + result.internal_error,
                        )

                    if errors:
                        messagebox.showerror(
                            "Intervention interrompue"
                            if result.internal_error
                            else "Rapports non enregistrés",
                            "\n\n".join(errors),
                        )
        except queue.Empty: pass
        self.root.after(70,self.poll)
    def retry_documents(self):
        if self.running or getattr(self, "shutdown_pending", False):
            return

        recovery = getattr(self, "document_recovery", None)
        result = getattr(self, "last_intervention_result", None)

        if recovery is None or result is None:
            messagebox.showerror(
                "Recuperation",
                "Contexte documentaire indisponible.",
            )
            return

        from document_recovery import recovery_possible
        if not recovery_possible(result):
            messagebox.showwarning("Récupération", "Aucun rapport récupérable. Les journaux sont conservés.")
            return

        try:
            updated = recovery.retry(result)
        except Exception as exc:
            messagebox.showerror(
                "Stockage indisponible",
                str(exc),
            )
            return

        self.events.put(("done", updated))

    def abandon_documents(self):
        if self.running or getattr(self, "shutdown_pending", False):
            return
        if not messagebox.askyesno(
            "Abandon definitif",
            "Les rapports non exportes seront perdus. "
            "Les journaux conservés ne seront pas supprimés. "
            "Confirmer l'abandon ?",
        ):
            return

        self.last_intervention_result = None
        self.document_recovery = None
        self.home()

    def documents_pending(self):
        from document_recovery import recovery_required

        return recovery_required(
            getattr(self, "last_intervention_result", None)
        )

    def sign_report(self):
        from signature_dialog import show_signature
        show_signature(self)

    def shutdown(self, *, idle=False, action="poweroff", extra_buttons=()):
        if action not in ("poweroff", "reboot"):
            raise ValueError("Action système inconnue")
        restart = action == "reboot"
        noun = "Redémarrage" if restart else "Extinction"
        terminal = getattr(self, "last_intervention_result", None)
        if (
            self.running
            or self.shutdown_pending
            or getattr(self, "ata_recheck_active", False) is True
            or (not self.last_operation_records and terminal is None and not idle)
        ):
            return

        self.shutdown_pending = True
        accepted = False
        audit = None
        audit_error = ""
        audit_status = "SHUTDOWN_CANCELLED"

        buttons = []
        for widget in (getattr(self, "shutdown_button", None), getattr(self, "restart_button", None),
                       getattr(self, "return_button", None), *extra_buttons):
            if widget is not None and widget not in buttons and (not hasattr(widget, "winfo_exists") or widget.winfo_exists()):
                buttons.append(widget)
                widget.configure(state="disabled")

        try:
            if self.live_shutdown:
                try:
                    audit = ShutdownAudit(self.output, action=action)
                    audit.emit("shutdown.clicked", action=action,
                               outcome=getattr(terminal, "status", None),
                               missing_reports=sum(not o.exported for _, o in self.last_operation_records))
                    audit_error = audit.error
                except Exception as exc:
                    audit_error = str(exc)
            message = shutdown_message(
                self.last_operation_records,
                terminal.recap_failed if terminal is not None else self.summary_failed,
                terminal=terminal is not None, idle=idle, action=action,
                unresolved=getattr(terminal, "unresolved_count", 0),
            )
            if getattr(terminal, "internal_error", ""):
                message += "\n\nIntervention interrompue : erreur interne."
            if getattr(self, "previous_firmware_uncertain", False):
                message += "\n\nUne intervention antérieure n’a pas confirmé la fin du firmware. Vérifier son état avant toute action système."
            if App.documents_pending(self):
                message += "\n\nConfirmer cette action abandonne explicitement les exports en attente ; les journaux conservés ne sont pas supprimés."

            if audit_error:
                message += "\n\nDiagnostic de l’arrêt indisponible : " + audit_error

            if not self.live_shutdown:
                message += (
                    "\n\nMode recette : "
                    "aucune action système réelle."
                )

            if not messagebox.askyesno(
                noun + " de l’ordinateur",
                message,
                icon="warning",
                default="no",
            ):
                if audit is not None:
                    audit.emit("shutdown.declined")
                return

            if audit is not None:
                audit.emit("shutdown.confirmed", action=action,
                           abandoning_pending_documents=App.documents_pending(self))
            audit_status = "SHUTDOWN_FAILED"

            # Recheck after the modal confirmation (Tk nested event loop).
            if self.running or getattr(self, "ata_recheck_active", False) is True:
                raise RuntimeError("Opération encore active ; action système refusée.")
            power_state = getattr(self, "power_state", None)
            if power_state is not None and power_state.winfo_exists():
                power_state.configure(text="Synchronisation des données…")
                self.root.update_idletasks()
            result = request_poweroff(
                running=self.running,
                records=self.last_operation_records,
                requested=self.live_shutdown,
                application=__file__,
                output=self.output,
                terminal=terminal is not None,
                idle=idle, action=action,
                audit=audit,
            )

            if result == "SIMULATED":
                messagebox.showinfo(
                    noun + " simulé(e)",
                    "Demande validée.\n"
                    "L'ordinateur reste allumé "
                    "en mode recette.",
                )
            else:
                accepted = True
                audit_status = "SHUTDOWN_REQUEST_ACCEPTED"
                if power_state is not None and power_state.winfo_exists():
                    power_state.configure(text=noun + " demandé(e).")
                status = getattr(self, "status", None)
                if status is not None and (not hasattr(status, "winfo_exists") or status.winfo_exists()):
                    status.configure(text=noun.upper() + " DEMANDÉ(E)")
                if audit is not None:
                    audit.emit("shutdown.request_accepted", action=action, completion_confirmed=False)

        except Exception as exc:
            if audit is not None:
                audit.emit("shutdown.failed", "ERROR", exception=diag.exception_data(exc))
            error = str(exc)
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                error += "\n" + str(exc.stderr).strip()
            messagebox.showerror(
                noun + " impossible",
                error,
            )

        finally:
            if audit is not None:
                audit.finish(audit_status)
                if audit.error and audit.error != audit_error and not accepted:
                    messagebox.showwarning("Diagnostic d’arrêt incomplet", audit.error)
            if not accepted:
                self.shutdown_pending = False
                power_state = getattr(self, "power_state", None)
                if power_state is not None and power_state.winfo_exists():
                    power_state.configure(text="")
                for widget in buttons:
                    if not hasattr(widget, "winfo_exists") or widget.winfo_exists():
                        widget.configure(state="disabled" if widget is getattr(self, "return_button", None)
                                         and App.documents_pending(self) else "normal")

    def close(self):
        if App.documents_pending(self):
            messagebox.showwarning(
                "Rapports en attente",
                "Reexporter ou abandonner explicitement "
                "les documents avant de fermer Vanwa.",
            )
            return

        if self.shutdown_pending:
            return

        if self.running: messagebox.showwarning("Simulation","Attendre la génération des rapports.")
        else: self.root.destroy()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--inventory",action="store_true",help="Lire lsblk sans accès en écriture")
    parser.add_argument("--output",default=str(Path.home()/"Thorinux-Recette"/"certificat"))
    parser.add_argument(
        "--live-shutdown",
        action="store_true",
        help="Autoriser l'extinction en session Live",
    )
    args=parser.parse_args()
    root = tk.Tk()
    App(
        root,
        args.inventory,
        args.output,
        live_shutdown=args.live_shutdown,
    )
    root.mainloop()
