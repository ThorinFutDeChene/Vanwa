"""Nonblocking Manager update panel. Offline consultation remains available."""
from pathlib import Path
import os
import shlex
import tempfile
from queue import Queue, Empty
from threading import Thread
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from identity import VERSION
from update_service import MARKER, _regular, iso_state
from portable_update import install_root_launcher
from update_preparation import (Preparation, PHASES, outcome_text, execute_preparation,
                                execute_discovery, latest_preparation, export_preparation, format_duration)
from export_destination import downloads_directory
from native_update_progress import latest_update, recover_result, result_summary, export_journal, privileged_journal_path

def native_command(helper, root, iso):
    """The pasted block stops at the first failure and never runs from USB."""
    helper = Path(helper)
    files = (helper, helper.with_name('native_update_journal.py'),
             helper.with_name('native_update_progress.py'))
    copies = ''.join(f'cp -- {shlex.quote(str(item))} "$W/{item.name}" || exit $?\n'
                     for item in files)
    target_version = iso.name.removeprefix('Vanwa-v').removesuffix('-amd64.iso')
    # Explicit propagation of each setup failure: POSIX shells may disable
    # errexit inside a subshell on the left of ||.
    return ('(\numask 077\nrc=0\n(\nW=$(mktemp -d "$HOME/Vanwa-ISO-install.XXXXXXXX") || exit $?\n'
            + copies +
            'cd "$W" || exit $?\n'
            f'python3 native_iso_apply.py {shlex.quote(str(root))} '
            f'{shlex.quote(iso.with_suffix(".ticket.json").name)}\n'
            ') || rc=$?\n'
            'printf "\\nCode de sortie du script : %s (le journal confirme le résultat).\\n" "$rc" >&2 || :\n'
            f'printf "%s\\n" {shlex.quote("ISO cible : "+target_version)} >&2 || :\n'
            'printf "%s\\n" "Preuves locales : $HOME/.local/state/vanwa/native-updates/" >&2 || :\n'
            'if [ -t 0 ] && [ -t 1 ]; then\n'
            '  printf "%s" "Appuyer sur Entrée pour fermer cette étape. " >&2 || :\n'
            '  IFS= read -r pause || :\n'
            'fi\nexit "$rc"\n)')



def save_native_command(command, root, *, destination=None):
    """Save an explicit, non-executable host script, without overwriting anything."""
    root = Path(root).resolve(strict=True)
    folder = Path(destination if destination is not None else downloads_directory()).resolve(strict=True)
    if not folder.is_dir() or folder.is_relative_to(root):
        raise ValueError('Choisir un dossier sur le PC, hors de la clé Vanwa.')
    # Reject aliases to the same mounted USB filesystem when it is a separate mount.
    if root.is_mount() and folder.stat().st_dev == root.stat().st_dev:
        raise ValueError('Choisir un dossier sur le PC, hors de la clé Vanwa.')
    path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n',
                                         prefix='Vanwa-installer-ISO-', suffix='.sh',
                                         dir=folder, delete=False) as out:
            path = Path(out.name)
            out.write('#!/bin/sh\n# Fermer Vanwa Manager avant de lancer ce script.\n' + command + '\n')
            out.flush(); os.fsync(out.fileno())
        return path
    except OSError:
        if path is not None:
            path.unlink(missing_ok=True)
        raise


def copy_native_command(window, command):
    """Check Tk's clipboard while its owner is alive; not a persistence promise."""
    window.clipboard_clear()
    window.clipboard_append(command)
    window.update_idletasks()
    if window.clipboard_get() != command:
        raise RuntimeError('Le presse-papiers ne contient pas la commande complète.')


class UpdatePanel:
    def __init__(self,window,root):
        self.window=window;self.root=Path(root);self.results=Queue();self.busy=False
        self.current={'manager':VERSION,'iso':iso_state(root)}
        self.available={}
        self.state=tk.StringVar(master=window,value='Mises à jour : contrôle au démarrage')
        ttk.Label(window,textvariable=self.state).pack(fill='x',padx=10)
        self.dialog=None
        self.completed={}
        self.iso_prepared=None
        self.preparation=None
        self.progress_label=self.progress_bar=self.progress_cancel=None
        self.progress_mode=None
        self.close_after=None
        self.window.protocol('WM_DELETE_WINDOW',lambda:self._close(self.window))
    def _background(self,kind,action,preparation=None):
        if self.busy:
            return
        self.busy=True
        if preparation is not None: self.preparation=preparation
        def run():
            try:self.results.put((kind,action(),None))
            except Exception as exc:self.results.put((kind,None,exc))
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
        progress=Preparation('discovery',VERSION)
        self._background('check',lambda:execute_discovery(self.root,VERSION,progress),progress)
        if self.dialog is not None and self.dialog.winfo_exists(): self._draw()
    def _poll(self):
        try:kind,result,error=self.results.get_nowait()
        except Empty:
            self._render_progress()
            self.window.after(150,self._poll);return
        self.busy=False
        if error is not None:
            if kind in ('check','prepare') and self.preparation is not None:
                snapshot=self.preparation.snapshot()
                if snapshot.get('outcome')=='cancelled':
                    self.state.set(outcome_text(snapshot))
                    if self.dialog is not None and self.dialog.winfo_exists():self._draw()
                    self._finish_close()
                    return

            self.state.set('Assistant graphique indisponible ; parcours terminal séparé, sur choix explicite. Manager ouvert.' if kind=='graphical' else 'Mises à jour : indisponibles ou refusées ; consultation toujours disponible.')
            if kind!='check':
                messagebox.showerror('Mises à jour',outcome_text(self.preparation.snapshot()) if kind=='prepare' else str(error),parent=self.dialog or self.window)
        elif kind=='check':
            self.current,self.available=result
            self.state.set(f'Mises à jour : {len(self.available)} disponible(s)' if self.available
                           else 'Mises à jour : aucune version qualifiée détectée')
        elif kind=='graphical':
            handoff=result
            try:
                handoff.release()
            except Exception as exc:
                handoff.abort()
                self.state.set('Transfert non confirmé ; le Manager reste ouvert.')
                messagebox.showerror('Mise à jour graphique',str(exc),parent=self.dialog or self.window)
            else:
                # The child has acknowledged its private host modules and
                # native Tk window. GO cannot authorize a physical write;
                # it only permits the assistant to continue after we exit.
                self.window.destroy()
                return
        elif kind=='launcher':
            self.state.set('Lanceur Python prêt : ouvrir Vanwa-Manager.py à la racine de la clé.')
            messagebox.showinfo('Lanceur Python', f'Lanceur disponible : {result}\nOuvrir avec Python. Sous Windows sans Python, conserver le lanceur Windows de secours.',parent=self.dialog or self.window)
        else:
            component,path=result;self.completed[component]=self.available[component].version
            if component=='manager':
                self.state.set('Manager préparé : fermer et relancer Vanwa Manager.')
                messagebox.showinfo('Mise à jour Manager','Nouvelle version préparée. Ferme puis relance Vanwa Manager. La version précédente et les rapports restent sur la clé.',parent=self.dialog or self.window)
            else:
                self.state.set('ISO vérifiée téléchargée ; installation native à confirmer.')
                self.iso_prepared=path
                if os.name=='nt':
                    self.native_instructions(path)
                else:
                    self.start_native_graphical(path)
        if self.dialog is not None and self.dialog.winfo_exists():
            self._draw()
        self._finish_close()

    def _close(self,target):
        if not self.busy:
            target.destroy()
            return
        if self.preparation is None or self.preparation.snapshot()['outcome'] is not None or self.preparation.snapshot()['commit'] or self.preparation.snapshot()['finishing']:
            messagebox.showinfo('Mises à jour','Une étape de finalisation ou un transfert est en cours. Attends son résultat.',parent=self.dialog or self.window)
            return
        if messagebox.askyesno('Mises à jour','Annuler la préparation et fermer après son arrêt confirmé ?',parent=self.dialog or self.window,default='no'):
            if self.preparation.cancel():
                self.close_after=target
                self._render_progress()
            else:
                messagebox.showinfo('Mises à jour','La finalisation a commencé. Attends son résultat.',parent=self.dialog or self.window)

    def _finish_close(self):
        target=self.close_after
        if target is not None and not self.busy:
            self.close_after=None
            if target.winfo_exists():target.destroy()

    def cancel_preparation(self):
        if self.preparation is not None and self.busy:
            self.preparation.cancel()
            self._render_progress()

    def _render_progress(self):
        if self.preparation is None or self.dialog is None or not self.dialog.winfo_exists() or self.progress_bar is None:
            return
        p=self.preparation.snapshot()
        label={'manager':'Vanwa Manager','iso':'Vanwa Eraser — ISO','discovery':'Recherche des versions'}[p['component']]
        text=f'{label} {p["version"] or ""} — {PHASES[p["phase"]]}'
        text+=f'\nTemps écoulé : {format_duration(p["elapsed"])} | Phase : {format_duration(p["phase_elapsed"])}'
        total,done=p['total'],p['done']
        running=self.busy and not p['outcome'] and not p['commit'] and not p['finishing']
        if total is not None:
            percent=(100*done/total if total else 100)
            text+=f'\nPhase : {done:,} / {total:,} octets ({percent:.1f} %)'
            text+=f'\nDébit lissé : {p["rate"]/1024**2:.2f} Mio/s' if p['rate'] else '\nDébit lissé : indisponible'
            text+=f' | Restant : {format_duration(p["eta"])}' if p['eta'] is not None else ' | Restant : non estimé'
            if running and p['idle']>=15 and done<total:
                text+='\nAucun nouvel octet depuis '+format_duration(p['idle'])+' ; attente/traitement, pas de panne déduite.'
            mode='determinate';value=percent
        else:
            mode='indeterminate' if self.busy and not p['outcome'] else 'determinate';value=0
            text+='\nProgression mesurée indisponible pour cette phase.'
        if p['cancel_requested'] and not p['outcome']:
            text+='\nAnnulation demandée ; attente du prochain point sûr.'
        if p['commit'] and not p['outcome']:
            text+='\nFinalisation atomique en cours ; annulation indisponible.'
        if p['outcome']:
            text+='\n'+outcome_text(p)
        if p['journal_ready']:
            text+='\nJournal local disponible dans Dernière préparation sur ce PC.'
        self.progress_label.configure(text=text)
        if mode!=self.progress_mode:
            self.progress_bar.stop();self.progress_bar.configure(mode=mode)
            if mode=='indeterminate':self.progress_bar.start(100)
            self.progress_mode=mode
        if mode=='determinate':self.progress_bar.configure(value=value)
        if p['outcome'] and total is None:self.progress_bar.pack_forget()
        self.progress_cancel.configure(state='normal' if running and not p['cancel_requested'] else 'disabled')

    def start_native_graphical(self,path):
        if self.busy or os.name=='nt':
            return
        from native_graphical_update import start_handoff
        path=Path(path)
        self.state.set('Préparation de l’assistant graphique sur le PC hôte…')
        self._background('graphical',lambda:start_handoff(
            self.root,Path(__file__).resolve().parent,path.with_suffix('.ticket.json').name))
        if self.dialog is not None and self.dialog.winfo_exists():
            self._draw()
    def native_instructions(self,path):
        if os.name=='nt':
            messagebox.showinfo('Mise à jour ISO','ISO téléchargée et vérifiée. Brancher la clé sur un PC Linux pour appliquer la mise à jour native protégée. Ne pas reformater.',parent=self.dialog or self.window)
            return
        dialog=tk.Toplevel(self.window);dialog.title('Installer la nouvelle ISO native depuis Linux')
        ttk.Label(dialog,text='Parcours terminal de secours, sélectionné explicitement. Enregistre le script sur ce PC, puis ferme Vanwa Manager avant de le lancer. La confirmation et sudo restent dans le terminal. Aucun basculement automatique.',wraplength=550,padding=10).pack()
        helper=Path(__file__).resolve().parent/'native_iso_apply.py'
        command=native_command(helper,self.root,path)
        text=tk.Text(dialog,width=75,height=8,wrap='word');text.insert('1.0',command);text.configure(state='disabled');text.pack(padx=10,pady=10)
        feedback=tk.StringVar(master=dialog,value='Si tu copies la commande, colle-la dans le terminal AVANT de fermer Vanwa Manager. Ne la lance qu’après fermeture.')
        ttk.Label(dialog,textvariable=feedback,wraplength=550,padding=10).pack(fill='x')
        def copy():
            try:
                copy_native_command(dialog,command)
            except (tk.TclError, RuntimeError) as exc:
                feedback.set(f'Copie impossible : {exc}. Enregistre plutôt le script sur le PC.')
            else:
                feedback.set('Commande copiée et relue. Colle-la dans le terminal maintenant, ferme le Manager puis exécute-la.')
        def save():
            try:
                script=save_native_command(command,self.root)
            except (OSError,ValueError) as exc:
                feedback.set(f'Enregistrement impossible : {exc}')
                return
            feedback.set(f'Script enregistré : {script}\nFerme Vanwa Manager, puis lance : bash {shlex.quote(str(script))}')
        ttk.Button(dialog,text='Enregistrer le script sur le PC',command=save).pack(pady=5)
        ttk.Button(dialog,text='Copier la commande',command=copy).pack(pady=5)
        ttk.Button(dialog,text='Fermer',command=dialog.destroy).pack(pady=5)
    def show(self):
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift();return
        self.dialog=tk.Toplevel(self.window);self.dialog.title('Mises à jour Vanwa')
        self.dialog.transient(self.window)
        self.dialog.protocol('WM_DELETE_WINDOW',lambda:self._close(self.dialog))
        self._draw()
    def _draw(self):
        if self.progress_bar is not None:
            try: self.progress_bar.stop()
            except tk.TclError: pass
        self.progress_label=self.progress_bar=self.progress_cancel=None
        self.progress_mode=None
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
                if component=='iso' and done and self.iso_prepared is not None:
                    if os.name!='nt':
                        ttk.Button(frame,text='Mettre à jour Vanwa Eraser (graphique)',
                            state='disabled' if self.busy else 'normal',
                            command=lambda:self.start_native_graphical(self.iso_prepared)).pack(anchor='w',pady=(0,4))
                    ttk.Button(frame,text='Parcours terminal de secours' if os.name!='nt' else 'Instructions Linux',
                        state='disabled' if self.busy else 'normal',
                        command=lambda:self.native_instructions(self.iso_prepared)).pack(anchor='w',pady=(0,8))
                else:
                    ttk.Button(frame,text='Préparer' if component=='manager' else 'Mettre à jour Vanwa Eraser' if os.name!='nt' else 'Télécharger ISO',
                        state='disabled' if self.busy or done else 'normal',
                        command=lambda item=component:self.prepare(item)).pack(anchor='w',pady=(0,8))
            else:
                ttk.Label(frame,text='Aucune version complète plus récente disponible.').pack(anchor='w',pady=(0,8))
        if self.preparation is not None:
            section=ttk.LabelFrame(frame,text='Préparation — progression réelle',padding=8)
            section.pack(fill='x',pady=8)
            self.progress_label=ttk.Label(section,text='',wraplength=550)
            self.progress_label.pack(fill='x')
            self.progress_bar=ttk.Progressbar(section,maximum=100,mode='determinate')
            self.progress_bar.pack(fill='x',pady=5)
            self.progress_cancel=ttk.Button(section,text='Annuler la préparation',command=self.cancel_preparation)
            self.progress_cancel.pack(anchor='w')
            self._render_progress()
        ttk.Label(frame,text='Aucun effacement ni formatage automatique. Les rapports et les journaux ne sont pas transmis.',wraplength=500).pack(anchor='w',pady=6)
        if not (self.root/'Vanwa-Manager.py').exists():
            ttk.Button(frame,text='Créer le lanceur Python sur la clé',command=self.create_launcher,
                       state='disabled' if self.busy else 'normal').pack(anchor='w',pady=6)
        ttk.Button(frame,text='Vérifier maintenant',command=self.start_check,
                   state='disabled' if self.busy else 'normal').pack(anchor='w')
        ttk.Button(frame,text='Dernière préparation sur ce PC',command=self.show_preparation_result,state='disabled' if self.busy else 'normal').pack(anchor='w',pady=6)
        ttk.Button(frame,text='Dernier résultat ISO sur ce PC',command=self.show_native_result).pack(anchor='w',pady=6)

    def show_preparation_result(self):
        window=tk.Toplevel(self.dialog or self.window);window.title('Dernière préparation sur ce PC (toutes clés)')
        frame=ttk.Frame(window,padding=16);frame.pack(fill='both',expand=True)
        status=tk.StringVar(master=window,value='Lecture du journal local…')
        ttk.Label(frame,textvariable=status,wraplength=550).pack(fill='x')
        button=ttk.Button(frame,text='Exporter le journal de préparation',state='disabled');button.pack(anchor='e',pady=5)
        ttk.Button(frame,text='Fermer',command=window.destroy).pack(anchor='e')
        def background(action,finish):
            results=Queue(maxsize=1)
            def work():
                try:results.put((action(),None))
                except Exception:results.put((None,True))
            def poll():
                if not window.winfo_exists():return
                try:value,error=results.get_nowait()
                except Empty:window.after(100,poll);return
                finish(value,error)
            Thread(target=work,daemon=True,name='vanwa-preparation-history').start()
            window.after(100,poll)
        def ready(value,error):
            if error or value is None:
                status.set('Journal local indisponible.' if error else 'Aucune preuve locale de préparation trouvée.')
                return
            path,result=value
            status.set(f'Dernière préparation sur cet hôte, pas nécessairement cette clé.\n{result["component"]} {result["version"] or ""} — {outcome_text(result)}\n'
                       f'Dernière phase : {PHASES[result["phase"]]}\nJournal : {path}')
            def export():
                folder=filedialog.askdirectory(parent=window,initialdir=str(downloads_directory()),mustexist=True)
                if not folder:return
                button.configure(state='disabled')
                def exported(target,failed):
                    button.configure(state='normal')
                    if failed:messagebox.showerror('Mises à jour','Export impossible ; choisir un dossier sur le PC hôte.',parent=window)
                    else:messagebox.showinfo('Mises à jour',f'Journal exporté : {target}',parent=window)
                background(lambda:export_preparation(path,folder,self.root),exported)
            button.configure(state='normal',command=export)
        background(latest_preparation,ready)
    def show_native_result(self):
        window=tk.Toplevel(self.dialog or self.window);window.title('Dernier résultat ISO sur ce PC')
        frame=ttk.Frame(window,padding=16);frame.pack(fill='both',expand=True)
        status=tk.StringVar(master=window,value='Lecture des preuves locales…')
        ttk.Label(frame,textvariable=status,wraplength=620).pack(fill='x',pady=8)
        export_button=ttk.Button(frame,text='Exporter le journal de mise à jour',state='disabled')
        export_button.pack(anchor='e',pady=4)
        root_export_button=ttk.Button(frame,text='Exporter le journal privilégié',state='disabled')
        root_export_button.pack(anchor='e',pady=4)
        ttk.Button(frame,text='Fermer',command=window.destroy).pack(anchor='e',pady=4)
        def background(action, finish):
            results=Queue(maxsize=1)
            def work():
                try:results.put((action(),None))
                except (OSError,ValueError) as exc:results.put((None,str(exc)))
            def poll():
                if not window.winfo_exists():return
                try:value,error=results.get_nowait()
                except Empty:window.after(100,poll);return
                finish(value,error)
            Thread(target=work,daemon=True,name='vanwa-native-result').start()
            window.after(100,poll)
        def read():
            journal=latest_update()
            if journal is None:return (None,None,None,False)
            reader=recover_result(journal)
            privileged=privileged_journal_path(journal,reader.model)
            independent=False
            if privileged and reader.model.terminal!='SUCCÈS':
                from native_graphical_update import recovered_privileged_success
                independent=recovered_privileged_success(journal,reader.model)
            return journal,reader,privileged,independent
        def ready(value,error):
            if error is not None:
                status.set(f'Preuves locales indisponibles : {error}')
                return
            journal,reader,privileged,independent=value
            if journal is None:
                status.set('Aucun journal local de mise à jour ISO trouvé sur ce PC. Une ancienne mise à jour sans journal ne peut pas être déclarée réussie.')
                return
            summary=result_summary(reader.model)+f'\nJournal : {journal}'
            if independent:
                summary+='\nPreuve indépendante privilégiée : migration vérifiée. Le résultat local reste non confirmé.'
            status.set(summary)
            def export(source=journal,button=export_button):
                try:
                    folder=filedialog.askdirectory(parent=window,initialdir=str(downloads_directory()),mustexist=True)
                    if not folder:return
                    dest=Path(folder).resolve(strict=True)
                    root=self.root.resolve(strict=True)
                    if dest.is_relative_to(root) or (root.is_mount() and dest.stat().st_dev==root.stat().st_dev):
                        raise ValueError('Choisir un dossier sur le PC hôte, hors de la clé Vanwa.')
                except (OSError,ValueError) as exc:
                    messagebox.showerror('Mise à jour ISO',str(exc),parent=window)
                    return
                button.configure(state='disabled')
                def exported(result,error):
                    button.configure(state='normal')
                    if error is not None:
                        messagebox.showerror('Mise à jour ISO',f'Export impossible : {error}',parent=window)
                    else:
                        messagebox.showinfo('Mise à jour ISO',f'Journal local exporté : {result}',parent=window)
                background(lambda:export_journal(source,dest),exported)
            export_button.configure(state='normal',command=export)
            if privileged:
                root_export_button.configure(state='normal',command=lambda:export(privileged,root_export_button))
        background(read,ready)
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
        # Clicking ISO update authorizes only the download; the assistant
        # presents the exact USB + image and separate physical consent later.
        if component=='manager' and not messagebox.askyesno('Mise à jour Vanwa',f'Préparer {c.version} ({c.size/1024**2:.1f} Mio) sur cette clé ? Les journaux, certificats et paramètres restent inchangés.',parent=self.dialog or self.window,default='no'):
            return
        self.state.set('Préparation de la nouvelle version…')
        progress=Preparation(component,c.version)
        self._background('prepare',lambda:execute_preparation(c,self.root,VERSION,progress),progress)
        self._draw()
