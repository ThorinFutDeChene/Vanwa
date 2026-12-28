"""Tk guidance for a read-only ATA check. Does not launch the erase path."""
import queue
import threading
import tkinter as tk
from tkinter import ttk

from ata_recheck import GUIDANCE, MAX_ATTEMPTS, Reading, recheck


class ATARecheckView:
    def __init__(self, app, disk, *, previous_journal='', previous_report='', check=recheck):
        self.app, self.disk, self.check = app, disk, check
        self.previous_journal, self.previous_report = previous_journal, previous_report
        self.attempts = 0
        self.active = False
        self.cancel = threading.Event()
        self.results = queue.Queue()
        self.window = tk.Toplevel(app.root)
        self.window.title('Protection ATA — contrôle du SSD')
        self.window.transient(app.root)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.grab_set()
        frame = ttk.Frame(self.window, padding=16);frame.pack(fill='both', expand=True)
        ttk.Label(frame, text=f'{disk.model} — {disk.serial}\n{disk.capacity}', wraplength=620).pack(anchor='w', pady=(0,8))
        ttk.Label(frame, text=GUIDANCE, wraplength=620, justify='left').pack(anchor='w')
        self.status = tk.StringVar(master=self.window, value='Vérification en lecture seule : aucune modification du SSD.')
        ttk.Label(frame, textvariable=self.status, wraplength=620, justify='left').pack(anchor='w', pady=10)
        actions=ttk.Frame(frame);actions.pack(fill='x')
        self.start_button=ttk.Button(actions,text='Vérifier de nouveau',command=self.start)
        self.start_button.pack(side='left',padx=4)
        self.close_button=ttk.Button(actions,text='Fermer',command=self.close)
        self.close_button.pack(side='left',padx=4)
        self.home_button=ttk.Button(actions,text='Retour à l’inventaire',command=self.home)
        self.home_button.pack(side='left',padx=4)
        self.power_buttons = ()
        if getattr(app, 'physical_mode', False):
            power = ttk.Frame(frame);power.pack(fill='x', pady=(8,0))
            shutdown = ttk.Button(power,text='Éteindre le PC',command=lambda:self.power('poweroff'))
            restart = ttk.Button(power,text='Redémarrer le PC',command=lambda:self.power('reboot'))
            restart.pack(side='right',padx=4);shutdown.pack(side='right',padx=4)
            self.power_buttons = (shutdown,restart)

    def power(self, action):
        if self.active or self.app.running or self.app.shutdown_pending:
            return
        self.app.shutdown(idle=True, action=action, extra_buttons=self.power_buttons)
        if self.app.shutdown_pending:
            self.status.set('Demande système acceptée ; attendre la fin.')
            for b in (self.start_button,self.close_button,self.home_button,*self.power_buttons):
                b.configure(state='disabled')


    def start(self):
        if self.active or self.attempts >= MAX_ATTEMPTS or self.app.running or self.app.shutdown_pending:
            return
        self.attempts += 1
        self.active = self.app.running = self.app.ata_recheck_active = True
        self.cancel.clear()
        self.start_button.configure(state='disabled');self.home_button.configure(state='disabled')
        for b in self.power_buttons:b.configure(state='disabled')
        self.close_button.configure(text='Annuler la vérification')
        self.status.set(f'Vérification {self.attempts}/{MAX_ATTEMPTS} en cours… aucune écriture sur le SSD.')
        def work():
            try:
                res = self.check(self.disk, self.app.output, self.cancel.is_set,
                                 previous_journal=self.previous_journal, previous_report=self.previous_report)
            except Exception:
                res = Reading('REFUSED', 'Vérification non confirmée. Aucun effacement lancé.')
            self.results.put(res)
        threading.Thread(target=work, daemon=True, name='vanwa-ata-recheck').start()
        self.window.after(100, self.poll)

    def poll(self):
        try: result=self.results.get_nowait()
        except queue.Empty:
            self.window.after(100,self.poll);return
        self.active = self.app.running = self.app.ata_recheck_active = False
        self.close_button.configure(text='Fermer');self.home_button.configure(state='normal')
        for b in self.power_buttons:b.configure(state='normal')
        if self.cancel.is_set():
            result=Reading('CANCELLED', 'Vérification annulée ; aucun effacement lancé.', result.journal)
        message=result.message
        if result.journal:
            message += '\nJournal conservé : '+result.journal
        if self.attempts >= MAX_ATTEMPTS:
            message += '\nLimite de vérifications atteinte. Retour à l’inventaire.'
        if result.status not in ('READY','REFUSED') and self.attempts < MAX_ATTEMPTS:
            self.start_button.configure(state='normal')
        self.status.set(message)

    def close(self):
        if self.app.shutdown_pending:return
        if self.active:
            self.cancel.set()
            self.status.set('Annulation demandée. Fin de la vérification en lecture seule en attente (délai borné).')
            return
        self.window.grab_release();self.window.destroy()

    def home(self):
        if self.active or self.app.shutdown_pending:return
        self.close();self.app.home()
