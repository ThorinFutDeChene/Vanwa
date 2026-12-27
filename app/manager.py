"""Read-only document manager and printable PDF export."""
import json

import PIL._tkinter_finder
import PIL._imagingtk
import hashlib
import os
import sys
import tempfile
from PIL import Image as PILImage, ImageTk
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from xml.sax.saxutils import escape
from report_index import build_index
from report_storage import load_report
from recap_storage import load_recap
from report_detail import build_sections
from recap_detail import build_recap_sections
from signature_storage import list_signatures, load_signature
from diagnostic_view import show_diagnostics
from update_view import UpdatePanel

def portable_root():
    # Frozen executables must use their actual location, not the extraction directory.
    location = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
    shared = os.environ.get('VANWA_DATA_ROOT')
    if shared and not getattr(sys, 'frozen', False):
        root = Path(shared).resolve()
        expected = root / '.vanwa-updates' / 'manager'
        if location.is_relative_to(expected) and location.name == 'Manager':
            from update_service import version_key
            version_key(location.parent.name)
            if location.parent.parent != expected or not (root/'.vanwa-recette').is_file():
                raise ValueError('Racine portable invalide')
            return root
    if location.name.casefold() in ('app', 'manager', 'vanwa-manager'):
        return location.parent
    return location


def documents_directory():
    """Resolve the user's configured Documents folder without creating it."""
    import subprocess
    candidate = None
    if os.name == 'nt':
        try:
            import ctypes
            from ctypes import wintypes
            import uuid
            folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(
                uuid.UUID('FDD39AD0-238F-46AF-ADB4-6C85480369C7').bytes_le)
            result = ctypes.c_void_p()
            shell = ctypes.windll.shell32
            get_folder = shell.SHGetKnownFolderPath
            get_folder.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                                   ctypes.POINTER(ctypes.c_void_p)]
            get_folder.restype = ctypes.c_long
            free = ctypes.windll.ole32.CoTaskMemFree
            free.argtypes = [ctypes.c_void_p]
            free.restype = None
            try:
                if get_folder(ctypes.byref(folder_id), 0x4000, None, ctypes.byref(result)) == 0 and result.value:
                    candidate = Path(ctypes.wstring_at(result.value))
            finally:
                if result.value:
                    free(result)
        except (OSError, AttributeError, ValueError):
            pass
    else:
        try:
            value = subprocess.check_output(['xdg-user-dir', 'DOCUMENTS'],
                                            text=True, timeout=3).strip()
            if value and Path(value).is_absolute():
                candidate = Path(value)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
    for folder in (candidate, Path.home() / 'Documents', Path.home()):
        try:
            if folder is not None and folder.is_dir():
                return folder
        except OSError:
            pass
    return Path.home()


CONFIG = portable_root() / 'configuration' / 'entreprise.json'
BG = '#171B22'
PANEL = '#222831'
FG = '#F2F1EE'
COPPER = '#C47A2C'

FIELDS = ('nom', 'adresse', 'SIRET', 'telephone', 'email', 'site', 'logo')


def export_pdf(path, destination, company, root):
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    if not company.get('nom', '').strip():
        raise ValueError('Nom entreprise obligatoire')
    path = Path(path)
    recap = path.name.startswith('VANWA-RECAP-')
    doc = (load_recap if recap else load_report)(path)
    ident = doc['recap_id' if recap else 'report_id']
    sections = (build_recap_sections if recap else build_sections)(doc)
    styles = getSampleStyleSheet()
    story = []
    def line(value, style='BodyText'):
        story.append(Paragraph(escape(str(value)), styles[style]))
    logo = company.get('logo')
    if logo:
        img = Image(logo)
        img._restrictSize(45*mm, 22*mm)
        story.append(img)
    line(company['nom'], 'Heading1')
    for key in FIELDS[1:-1]:
        if company.get(key): line(company[key])
    line('Rapport technique Vanwa', 'Title')
    line('SIMULATION - aucun effacement physique attesté' if doc['simulation'] else 'Rapport physique - voir résultat et périmètre de vérification', 'Heading2')
    for title, rows in sections:
        line(title, 'Heading2')
        for label, value in rows:
            line(f'{label} : {value}')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    line('Signatures associées', 'Heading2')
    found = False
    for candidate in list_signatures(root):
        try:
            sig = load_signature(candidate)
            if sig['documents'].get(ident) != digest: continue
            signer = sig['signer']
            line(f"{signer['given_name']} {signer['surname']} - {signer['role']} - {sig['signed_at']}")
            line(sig['signature_id'])
            found = True
        except (ValueError, OSError, KeyError, TypeError):
            continue
    if not found: line('Rapport non signé')
    line('SHA-256 : ' + digest)
    def footer(canvas, document):
        canvas.setFont('Helvetica', 8)
        canvas.drawString(18*mm, 12*mm, ident)
        canvas.drawRightString(192*mm, 12*mm, str(document.page))
    SimpleDocTemplate(str(destination), pagesize=A4, bottomMargin=22*mm).build(story, onFirstPage=footer, onLaterPages=footer)


def main():
    window = tk.Tk()
    window.title('Vanwa Manager')
    window.geometry('1100x700')
    window.configure(bg=BG)
    window.minsize(850, 550)
    style = ttk.Style(window)
    style.theme_use('clam')
    style.configure('.', background=BG, foreground=FG, font=('Sans', 11))
    style.configure('TButton', background=PANEL, foreground=FG, padding=8)
    style.map('TButton', background=[('active', COPPER)])
    style.configure('TEntry', fieldbackground=PANEL, foreground=FG, insertcolor=FG)
    style.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=32)
    style.configure('Treeview.Heading', background=BG, foreground=FG, padding=8)
    style.map('Treeview', background=[('selected', COPPER)], foreground=[('selected', '#171B22')])
    header = ttk.Frame(window, padding=14)
    header.pack(fill='x')
    asset = Path(__file__).parent / 'assets' / 'thorinux_logo.png'
    if asset.is_file():
        with PILImage.open(asset) as image:
            image.thumbnail((72, 72))
            window.brand_image = ImageTk.PhotoImage(image)
        ttk.Label(header, image=window.brand_image).pack(side='left', padx=(0, 16))
    ttk.Label(header, text='VANWA  /  MANAGER', foreground=COPPER, font=('Sans', 22, 'bold')).pack(anchor='w')
    ttk.Label(header, text='Consultation et certification des effacements').pack(anchor='w')
    root = portable_root() / 'certificat'
    query = tk.StringVar()
    company = {}
    if CONFIG.exists():
        try: company.update(json.loads(CONFIG.read_text(encoding="utf-8")))
        except (ValueError, OSError): pass
    if company.get('logo'):
        company['logo'] = str(CONFIG.parent / Path(company['logo']).name)
    ttk.Label(window, text='Rechercher un rapport', padding=(10, 4)).pack(anchor='w')
    ttk.Entry(window, textvariable=query).pack(fill='x', padx=10, pady=(0, 10))
    tree = ttk.Treeview(window, columns=('date','client','support','result'), show='headings', selectmode='extended')
    for key, label in zip(tree['columns'], ('Date', 'Client', 'Support', 'Résultat')): tree.heading(key, text=label)
    tree.pack(fill='both', expand=True, padx=10)
    paths = {}
    def refresh(*args):
        tree.delete(*tree.get_children()); paths.clear()
        if not root.is_dir():
            status.set("Dossier certificat absent sur le support Vanwa")
            return
        index = build_index(root)
        for entry in (*index.reports, *index.recaps):
            values = (str(entry.started_at), entry.client, getattr(entry,'model','Intervention multisupport'), getattr(entry,'result','Récapitulatif'))
            if query.get().casefold() not in (' '.join(values)+str(entry.path)).casefold(): continue
            key = tree.insert('', 'end', values=values); paths[key] = entry.path
        status.set(f'{len(paths)} documents - {len(index.issues)} anomalies indexées')
    def settings():
        dialog = tk.Toplevel(window)
        dialog.title('Paramètres de l’entreprise')
        dialog.configure(bg=BG)
        dialog.transient(window)
        dialog.grab_set()
        entries = {}
        labels = ('Raison sociale *', 'Adresse', 'SIRET', 'Téléphone', 'E-mail', 'Site web')
        for i, (key, label) in enumerate(zip(FIELDS[:-1], labels)):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky='w', padx=12, pady=5)
            e = ttk.Entry(dialog, width=48)
            e.grid(row=i, column=1, sticky='ew', padx=12, pady=5)
            e.insert(0, company.get(key, ''))
            entries[key] = e
        selected = [company.get('logo', '')]
        preview = ttk.Label(dialog, text='Aucun logo')
        preview.grid(row=6, column=1, pady=12)
        def display_logo():
            preview.configure(image='', text='Aucun logo')
            if selected[0]:
                try:
                    with PILImage.open(selected[0]) as image:
                        image.thumbnail((220, 100))
                        preview.photo = ImageTk.PhotoImage(image.convert('RGBA'))
                    preview.configure(image=preview.photo, text='')
                except (OSError, ValueError):
                    preview.configure(text='Logo indisponible')
        def choose_logo():
            path = filedialog.askopenfilename(parent=dialog, filetypes=[('Images PNG/JPEG', '*.png *.jpg *.jpeg')])
            if not path: return
            try:
                with PILImage.open(path) as image:
                    if image.format not in ('PNG', 'JPEG'): raise ValueError('Format non accepté')
                    image.verify()
                selected[0] = path
                display_logo()
            except Exception as exc:
                messagebox.showerror('Logo', str(exc), parent=dialog)
        def remove_logo():
            selected[0] = ''
            display_logo()
        actions = ttk.Frame(dialog)
        actions.grid(row=7, column=1, pady=8)
        ttk.Button(actions, text='Importer / remplacer', command=choose_logo).pack(side='left', padx=4)
        ttk.Button(actions, text='Supprimer', command=remove_logo).pack(side='left', padx=4)
        display_logo()
        def save():
            data = {k: e.get().strip() for k, e in entries.items()}
            if not data['nom']:
                messagebox.showerror('Entreprise', 'Raison sociale obligatoire', parent=dialog)
                return
            try:
                CONFIG.parent.mkdir(parents=True, exist_ok=True)
                data['logo'] = ''
                if selected[0]:
                    with PILImage.open(selected[0]) as image:
                        image.thumbnail((1600, 1600))
                        image = image.convert('RGBA')
                        with tempfile.NamedTemporaryFile(dir=CONFIG.parent, suffix='.png', delete=False) as tmp:
                            image.save(tmp, format='PNG')
                            logo_path = Path(tmp.name)
                    data['logo'] = str(logo_path)
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=CONFIG.parent, delete=False) as tmp:
                    json.dump({**data, 'logo': Path(data['logo']).name if data['logo'] else ''}, tmp, ensure_ascii=False, indent=2)
                    config_path = tmp.name
                os.replace(config_path, CONFIG)
                company.clear()
                company.update(data)
                dialog.destroy()
            except Exception as exc:
                messagebox.showerror('Entreprise', str(exc), parent=dialog)
        ttk.Button(dialog, text='Enregistrer', command=save).grid(row=8, column=1, sticky='e', padx=12, pady=12)
        ttk.Button(dialog, text='Annuler', command=dialog.destroy).grid(row=8, column=0, padx=12, pady=12)
    def export():
        folder = filedialog.askdirectory(parent=window, initialdir=str(documents_directory()), mustexist=True)
        if not folder: return
        try:
            for key in tree.selection():
                path = paths[key]; dest = Path(folder)/(path.stem+'.pdf')
                if dest.exists(): raise FileExistsError(str(dest))
                export_pdf(path,dest,company,root)
        except Exception as exc: messagebox.showerror('Export',str(exc))
    def view():
        from report_detail import show_report
        from recap_detail import show_recap
        for key in tree.selection():
            path=paths[key]
            if path.name.startswith('VANWA-RECAP-'): show_recap(window,root,path)
            else: show_report(window,load_report(path))
    buttons=ttk.Frame(window, padding=10); buttons.pack(fill='x')
    for label, action in [('Actualiser',refresh),('Entreprise',settings),('Consulter',view),('Exporter PDF',export),('Diagnostics IA',lambda: show_diagnostics(window, portable_root()))]: ttk.Button(buttons,text=label,command=action).pack(side='left')
    status=tk.StringVar(); ttk.Label(window,textvariable=status).pack(fill='x')
    updates = UpdatePanel(window, portable_root())
    ttk.Button(buttons,text='Mises à jour',command=updates.show).pack(side='left')
    query.trace_add('write',refresh); refresh(); updates.start_check(); window.mainloop()

def self_test():
    """Check GUI and PDF dependencies without creating an application window."""
    import io
    from reportlab.pdfgen import canvas
    interpreter = tk.Tcl()
    interpreter.eval('info patchlevel')
    with PILImage.open(Path(__file__).parent / 'assets/thorinux_logo.png') as image:
        image.verify()
    output = io.BytesIO()
    pdf = canvas.Canvas(output)
    pdf.drawString(10, 10, 'Vanwa Manager')
    pdf.save()
    if not output.getvalue().startswith(b'%PDF-'):
        raise RuntimeError('PDF invalide')
    build_index(portable_root() / 'certificat')
    print('VANWA_MANAGER_SELF_TEST_OK=1')


def qualification(gui=False):
    """Exercise the actual PDF path on isolated synthetic data, never real reports."""
    from datetime import datetime, timedelta, timezone
    from core import fixtures
    from report_schema import create_report, serialize_report
    from report_storage import report_relative_path
    self_test()
    if os.name == 'nt':
        runtime = Path(__file__).resolve().parent.parent / 'Runtime/Windows'
        if Path(sys.executable).resolve().parent != runtime.resolve() or not sys.flags.isolated:
            raise RuntimeError('Runtime Windows non isole')
    with tempfile.TemporaryDirectory(prefix='qualification-', dir=portable_root()) as tmp:
        root = Path(tmp) / 'certificat'
        start = datetime.now(timezone.utc)
        report = create_report(fixtures()[0], False, {}, start, start + timedelta(seconds=1),
                               'Simulation', 'SIMULATION', 'Aucun octet ecrit', 'Client de recette')
        source = root / report_relative_path(report)
        source.parent.mkdir(parents=True)
        source.write_text(serialize_report(report), encoding='utf-8')
        original = source.read_bytes()
        if load_report(source) != report or len(build_index(root).reports) != 1:
            raise RuntimeError('Lecture ou indexation JSON incorrecte')
        target = Path(tmp) / 'qualification.pdf'
        export_pdf(source, target, {'nom': 'Entreprise de recette',
                   'logo': str(Path(__file__).parent / 'assets/thorinux_logo.png')}, root)
        if not target.read_bytes().startswith(b'%PDF-') or source.read_bytes() != original:
            raise RuntimeError('Export PDF incorrect ou rapport modifie')
        # Test the new unclassified role through the relocated Manager as well.
        from recap_schema import create_recap, serialize_recap
        from recap_storage import recap_relative_path
        from report_detail import build_sections
        host = {'Marque': 'Recette fictive', 'Modèle': 'PC de recette', 'N° de série': 'HOST-QUALIFICATION'}
        reports = []
        supports = []
        for disk in fixtures()[:2]:
            doc = create_report(disk, None, host, start, start + timedelta(seconds=1),
                                'Simulation', 'SIMULATION', 'Aucun octet ecrit', 'Client de recette')
            path = root / report_relative_path(doc)
            path.write_text(serialize_report(doc), encoding='utf-8')
            reports.append((path, doc))
            supports.append({**doc['support'], 'method': doc['operation']['method'],
                'technical_metrics': doc['technical_metrics'], 'technical_result': 'SIMULATION',
                'technical_detail': doc['operation']['verification_detail'],
                'exported': True, 'export_error': '', 'report_id': doc['report_id']})
        recap = create_recap(supports, start, start + timedelta(seconds=1), 'Client de recette', computer=host)
        recap_path = root / recap_relative_path(recap)
        recap_path.write_text(serialize_recap(recap), encoding='utf-8')
        index = build_index(root)
        if len(index.reports) != 3 or len(index.recaps) != 1 or index.issues:
            raise RuntimeError('Index de traçabilité invalide')
        for path, doc in reports:
            if load_report(path) != doc or doc['computer'] != host or doc['support']['system_disk'] is not None:
                raise RuntimeError('Rapport de traçabilité invalide')
            if 'Ordinateur de traitement' not in dict(build_sections(doc)):
                raise RuntimeError('Ordinateur absent de la présentation')
        for number, path in enumerate([reports[0][0], recap_path]):
            out = Path(tmp) / f'tracabilite-{number}.pdf'
            before = path.read_bytes()
            export_pdf(path, out, {'nom': 'Entreprise de recette'}, root)
            if not out.read_bytes().startswith(b'%PDF-') or path.read_bytes() != before:
                raise RuntimeError('Export de traçabilité incorrect')
        if not documents_directory().is_dir():
            raise RuntimeError('Dossier Documents indisponible')
        if gui:
            window = tk.Tk()
            try:
                window.withdraw()
                with PILImage.open(Path(__file__).parent / 'assets/thorinux_logo.png') as image:
                    photo = ImageTk.PhotoImage(image, master=window)
                ttk.Label(window, image=photo).pack()
                window.update_idletasks()
            finally:
                window.destroy()
    print('VANWA_MANAGER_QUALIFICATION_OK=1')


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        self_test()
    elif sys.argv[1:] in (['--qualification'], ['--qualification-gui']):
        qualification(sys.argv[1] == '--qualification-gui')
    else:
        main()
