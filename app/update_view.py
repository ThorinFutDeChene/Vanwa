"""Nonblocking Manager update panel. Offline consultation remains available."""
from pathlib import Path
from queue import Queue, Empty
from threading import Thread
import tkinter as tk
from tkinter import ttk, messagebox
from identity import VERSION
from update_service import MARKER, _regular, check_updates, download_asset, iso_state
from portable_update import activate, install_root_launcher

class UpdatePanel:
    def __init__(self,window,root):
        self.window=window;self.root=Path(root);self.results=Queue();self.busy=False
        self.current={'manager':VERSION,'iso':iso_state(root)}
        self.available={}
        self.state=tk.StringVar(master=window,value='Mises à jour : contrôle au démarrage')
        ttk.Label(window,textvariable=self.state).pack(fill='x',padx=10)
        self.dialog=None
        self.completed={}
    def _background(self,kind,action):
        if self.busy:
            return
        self.busy=True
        def run():
            try:self.results.put((kind,action(),None))
            except Exception as exc:self.results.put((kind,None,str(exc)))
        Thread(target=run,daemon=True,name='vanwa-update').start()
        self.window.after(100,self._poll)
    def start_check(self):
        if self.busy:
            return
        if not _regular(self.root/MARKER):
            self.state.set('Mises à jour : clé VANWA_DATA préparée non détectée')
            return
        self.available={}
        self.state.set('Mises à jour : vérification en cours…')
        self._background('check',lambda:check_updates(self.root,VERSION))
    def _poll(self):
        try:kind,result,error=self.results.get_nowait()
        except Empty:
            self.window.after(150,self._poll);return
        self.busy=False
        if error is not None:
            self.state.set('Mises à jour : indisponibles ou refusées ; consultation toujours disponible.')
            if kind!='check':
                messagebox.showerror('Mises à jour',error,parent=self.dialog or self.window)
        elif kind=='check':
            self.current,self.available=result
            self.state.set(f'Mises à jour : {len(self.available)} disponible(s)' if self.available
                           else 'Mises à jour : aucune version qualifiée détectée')
        elif kind=='launcher':
            self.state.set('Lanceur Python prêt : ouvrir Vanwa-Manager.py à la racine de la clé.')
            messagebox.showinfo('Lanceur Python', f'Lanceur disponible : {result}\nOuvrir avec Python. Sous Windows sans Python, conserver le lanceur Windows de secours.',parent=self.dialog or self.window)
        else:
            component,path=result;self.completed[component]=self.available[component].version
            if component=='manager':
                self.state.set('Manager préparé : fermer et relancer Vanwa Manager.')
                messagebox.showinfo('Mise à jour Manager','Nouvelle version préparée. Ferme puis relance Vanwa Manager. La version précédente et les rapports restent sur la clé.',parent=self.dialog or self.window)
            else:
                self.state.set('ISO vérifiée téléchargée ; installation native à effectuer séparément.')
                self.native_instructions(path)
        if self.dialog is not None and self.dialog.winfo_exists():
            self._draw()
    def native_instructions(self,path):
        import os,shlex
        if os.name=='nt':
            messagebox.showinfo('Mise à jour ISO','ISO téléchargée et vérifiée. Brancher la clé sur un PC Linux pour appliquer la mise à jour native protégée. Ne pas reformater.',parent=self.dialog or self.window)
            return
        dialog=tk.Toplevel(self.window);dialog.title('Installer la nouvelle ISO native depuis Linux')
        ttk.Label(dialog,text='Ferme Vanwa Manager puis exécute ce bloc depuis un terminal. Il sauvegarde la partition de données et demande confirmation avant toute écriture.',wraplength=550,padding=10).pack()
        helper=Path(__file__).resolve().parent/'native_iso_apply.py'
        command=('W=$(mktemp -d "$HOME/Vanwa-ISO-install.XXXXXXXX")\n'
                 f'cp -- {shlex.quote(str(helper))} "$W/native_iso_apply.py"\n'
                 f'cd "$W" && python3 native_iso_apply.py {shlex.quote(str(self.root))} {shlex.quote(path.with_suffix(".ticket.json").name)}')
        text=tk.Text(dialog,width=75,height=5);text.insert('1.0',command);text.configure(state='disabled');text.pack(padx=10,pady=10)
        def copy():
            dialog.clipboard_clear();dialog.clipboard_append(command)
        ttk.Button(dialog,text='Copier la commande',command=copy).pack(pady=5)
    def show(self):
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift();return
        self.dialog=tk.Toplevel(self.window);self.dialog.title('Mises à jour Vanwa')
        self.dialog.transient(self.window)
        self._draw()
    def _draw(self):
        for widget in self.dialog.winfo_children():widget.destroy()
        frame=ttk.Frame(self.dialog,padding=16);frame.pack(fill='both',expand=True)
        ttk.Label(frame,textvariable=self.state,wraplength=500).pack(anchor='w',pady=6)
        for component,label in [('manager','Vanwa Manager'),('iso','Vanwa Eraser — ISO native')]:
            installed=self.current.get(component) or 'version non identifiée'
            ttk.Label(frame,text=f'{label} : {installed}').pack(anchor='w')
            c=self.available.get(component)
            if c:
                done=self.completed.get(component)==c.version
                text=f'{c.version} — {c.size/1024**2:.1f} Mio'
                ttk.Label(frame,text=text).pack(anchor='w')
                ttk.Button(frame,text='Préparer' if component=='manager' else 'Télécharger ISO',
                    state='disabled' if self.busy or done else 'normal',
                    command=lambda item=component:self.prepare(item)).pack(anchor='w',pady=(0,8))
            else:
                ttk.Label(frame,text='Aucune version complète plus récente disponible.').pack(anchor='w',pady=(0,8))
        ttk.Label(frame,text='Aucun effacement ni formatage automatique. Les rapports et les journaux ne sont pas transmis.',wraplength=500).pack(anchor='w',pady=6)
        if not (self.root/'Vanwa-Manager.py').exists():
            ttk.Button(frame,text='Créer le lanceur Python sur la clé',command=self.create_launcher,
                       state='disabled' if self.busy else 'normal').pack(anchor='w',pady=6)
        ttk.Button(frame,text='Vérifier maintenant',command=self.start_check,
                   state='disabled' if self.busy else 'normal').pack(anchor='w')
    def create_launcher(self):
        if self.busy:
            return
        if not messagebox.askyesno('Lanceur Python',
                'Créer Vanwa-Manager.py à la racine de cette clé à partir de la version vérifiée ? Les lanceurs de secours restent en place.',
                parent=self.dialog or self.window, default='no'):
            return
        self.state.set('Vérification du lanceur Python…')
        self._background('launcher',lambda:install_root_launcher(self.root,Path(__file__).resolve().parent.parent))
        self._draw()
    def prepare(self,component):
        if self.busy or component not in self.available:
            return
        c=self.available[component]
        if not messagebox.askyesno('Mise à jour Vanwa',f'Préparer {c.version} ({c.size/1024**2:.1f} Mio) sur cette clé ? Les journaux, certificats et paramètres restent inchangés.',parent=self.dialog or self.window,default='no'):
            return
        self.state.set('Téléchargement et vérification en cours…')
        def work():
            p=download_asset(c,self.root)
            if component=='manager':
                p=activate(c,p,self.root,VERSION)
            else:
                from native_update_ticket import save_ticket
                save_ticket(c,p,self.root)
            return component,p
        self._background('prepare',work)
        self._draw()
