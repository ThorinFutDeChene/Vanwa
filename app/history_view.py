"""Read-only graphical history of Vanwa reports."""

import stat
import subprocess
import tkinter as tk

from datetime import date
from pathlib import Path
from tkinter import ttk, messagebox

from report_index import build_index
from report_search import search_reports
from recap_search import search_recaps
from report_detail import format_duration


BG = "#171B22"
PANEL = "#222831"
FG = "#F2F1EE"
MUTED = "#ACB3BE"
COPPER = "#C47A2C"
GREEN = "#74C69D"
RED = "#F07878"
ORANGE = "#E8A45C"

TECHNOLOGIES = ("Toutes", "HDD", "SSD", "NVMe")
RESULTS = ("Tous", "SIMULATION", "SUCCÈS", "ÉCHEC", "ANNULATION", "BLOQUÉ", "INDÉTERMINÉ")

RECAP_RESULTS = (
    "Tous",
    "SUCCÈS",
    "ANOMALIES",
    "ÉCHEC TECHNIQUE",
    "ANNULATION",
    "ÉCHEC EXPORT",
)

ISSUE_LABELS = {
    "UNREADABLE": "Lecture impossible",
    "INVALID_ROOT": "Dossier invalide",
    "SYMLINK": "Lien symbolique ignoré",
    "INVALID_FILE": "Fichier non régulier",
    "INVALID_REPORT": "Rapport invalide",
    "DATE_MISMATCH": "Date incohérente",
    "DUPLICATE_ID": "Identifiant dupliqué",
    "INVALID_RECAP": "Récapitulatif invalide",
    "DUPLICATE_RECAP_ID": "Intervention dupliquée",
    "MISSING_REPORT_REFERENCE": "Rapport manquant",
    "INCONSISTENT_REPORT_REFERENCE": "Rapport incohérent",
}


def parse_date(value):
    value = value.strip()

    if not value:
        return None

    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(
            "Utiliser le format AAAA-MM-JJ."
        ) from None

    if parsed.isoformat() != value:
        raise ValueError(
            "Utiliser le format AAAA-MM-JJ."
        )

    return parsed


def filter_reports(
    reports,
    query="",
    technology="Toutes",
    result="Tous",
    start="",
    end="",
):
    if technology not in TECHNOLOGIES:
        raise ValueError("Technologie inconnue.")

    if result not in RESULTS:
        raise ValueError("Résultat inconnu.")

    return search_reports(
        reports,
        query=query,
        technology="" if technology == "Toutes" else technology,
        result="" if result == "Tous" else result,
        date_from=parse_date(start),
        date_to=parse_date(end),
    )


def filter_recaps(
    recaps,
    query="",
    technology="Toutes",
    result="Tous",
    start="",
    end="",
):
    if technology not in TECHNOLOGIES:
        raise ValueError("Technologie inconnue.")

    if result not in RECAP_RESULTS:
        raise ValueError("Résultat inconnu.")

    return search_recaps(
        recaps,
        query=query,
        technology="" if technology == "Toutes" else technology,
        status="" if result == "Tous" else result,
        date_from=parse_date(start),
        date_to=parse_date(end),
    )


def recap_values(entry):
    capacity = entry.total_capacity_bytes

    if capacity >= 10**12:
        capacity_text = f"{capacity / 10**12:g} To"
    else:
        capacity_text = f"{capacity / 10**9:g} Go"

    return (
        entry.started_at.strftime("%d/%m/%Y %H:%M"),
        entry.client or "—",
        entry.technician or "—",
        entry.total,
        capacity_text,
        format_duration(entry.duration_seconds),
        ("SIMULATION OK" if entry.simulation else "TRAITEMENT OK")
        if entry.successful_intervention
        else "ANOMALIES",
        f"{entry.exported}/{entry.total}",
    )


def recap_tag(entry):
    return (
        "success"
        if entry.successful_intervention
        else "failure"
    )


def report_values(entry):
    return (
        entry.started_at.strftime("%d/%m/%Y %H:%M"),
        entry.model,
        entry.serial,
        entry.technology,
        f"{entry.capacity_bytes / 1e9:g} Go",
        entry.result,
        entry.client or "—",
        entry.technician or "—",
    )


def result_tag(result):
    return {
        "SIMULATION": "success",
        "SUCCÈS": "success",
        "BLOQUÉ": "failure",
        "INDÉTERMINÉ": "failure",
        "ÉCHEC": "failure",
        "ANNULATION": "cancelled",
    }.get(result, "unknown")


def checked_path(root, path, extension):
    """Reject paths outside the indexed report directory."""

    root = Path(root)
    path = Path(path)

    if extension not in (".json", ".pdf"):
        raise ValueError("Extension interdite.")

    if path.suffix.lower() != extension:
        raise ValueError("Extension incohérente.")

    relative = path.relative_to(root)

    if len(relative.parts) != 2:
        raise ValueError("Emplacement non autorisé.")

    if any(part in (".", "..") for part in relative.parts):
        raise ValueError("Chemin non autorisé.")

    for directory in (root, path.parent):
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise OSError("Dossier non autorisé.")

    if not stat.S_ISREG(path.lstat().st_mode):
        raise OSError("Fichier non autorisé.")

    return path.resolve(strict=True)


class HistoryView:

    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.output = app.output
        self.parent = app.body

        self.index = None
        self.visible = {}
        self.pdf_entries = {}
        self.recap_entries = {}

        self.query = tk.StringVar(master=self.parent)
        self.technology = tk.StringVar(
            master=self.parent, value="Toutes"
        )
        self.result = tk.StringVar(
            master=self.parent, value="Tous"
        )
        self.start = tk.StringVar(master=self.parent)
        self.end = tk.StringVar(master=self.parent)

        self.build()
        self.refresh()

    def label(self, parent, text, size=11, color=FG):
        return self.app.label(
            parent, text, size, color
        )

    def build(self):
        self.app.label(
            self.parent,
            "Historique des certificats",
            17,
            FG,
            True,
        ).pack(anchor="w", pady=(0, 5))

        self.label(
            self.parent,
            "Rapports techniques — consultation en lecture seule",
            10,
            MUTED,
        ).pack(anchor="w")

        filters = tk.Frame(self.parent, bg=BG)
        self.filters = filters
        filters.pack(fill="x", pady=6)

        self.label(filters, "Recherche").grid(
            row=0, column=0, sticky="w"
        )

        query_entry = tk.Entry(
            filters,
            textvariable=self.query,
            bg=PANEL,
            fg=FG,
            insertbackground=FG,
            relief="flat",
        )

        query_entry.grid(
            row=0, column=1, columnspan=5,
            sticky="ew", padx=5, pady=3,
            ipady=4,
        )

        query_entry.bind(
            "<Return>", lambda event: self.apply_filters()
        )

        self.label(filters, "Technologie").grid(
            row=1, column=0, sticky="w"
        )

        technology_box = ttk.Combobox(
            filters,
            textvariable=self.technology,
            values=TECHNOLOGIES,
            state="readonly",
            width=9,
        )

        technology_box.grid(
            row=1, column=1, sticky="w",
            padx=5, pady=3,
        )

        technology_box.bind(
            "<<ComboboxSelected>>",
            lambda event: self.apply_filters(),
        )

        self.label(filters, "Résultat").grid(
            row=1, column=2, sticky="e"
        )

        result_box = ttk.Combobox(
            filters,
            textvariable=self.result,
            values=RESULTS,
            state="readonly",
            width=13,
        )

        self.result_box = result_box
        result_box.grid(
            row=1, column=3, sticky="w",
            padx=5, pady=3,
        )

        result_box.bind(
            "<<ComboboxSelected>>",
            lambda event: self.apply_filters(),
        )

        self.label(filters, "Du").grid(
            row=2, column=0, sticky="w"
        )

        self.label(filters, "Au").grid(
            row=2, column=2, sticky="e"
        )

        for column, variable in (
            (1, self.start),
            (3, self.end),
        ):
            entry = tk.Entry(
                filters,
                textvariable=variable,
                width=12,
                bg=PANEL,
                fg=FG,
                insertbackground=FG,
                relief="flat",
            )

            entry.grid(
                row=2, column=column,
                sticky="w", padx=5, pady=3,
                ipady=4,
            )

            entry.bind(
                "<Return>",
                lambda event: self.apply_filters(),
            )

        self.label(
            filters, "AAAA-MM-JJ", 9, MUTED
        ).grid(row=2, column=4, sticky="w")

        filters.columnconfigure(5, weight=1)

        controls = tk.Frame(self.parent, bg=BG)
        controls.pack(fill="x", pady=(0, 5))

        self.filter_buttons = []

        for text, command in (
            ("Rechercher", self.apply_filters),
            ("Réinitialiser", self.reset_filters),
            ("Actualiser", self.refresh),
        ):
            button = self.app.button(
                controls, text, command
            )
            button.pack(side="left", padx=(0, 5))

            if text != "Actualiser":
                self.filter_buttons.append(button)

        self.counter = self.label(
            controls, "", 10, MUTED
        )
        self.counter.pack(side="right")

        self.error = self.label(
            self.parent, "", 10, RED
        )
        self.error.pack(anchor="w")

        self.tabs = ttk.Notebook(self.parent)
        self.tabs.pack(fill="both", expand=True)

        report_tab = tk.Frame(self.tabs, bg=BG)
        recap_tab = tk.Frame(self.tabs, bg=BG)
        pdf_tab = tk.Frame(self.tabs, bg=BG)
        issue_tab = tk.Frame(self.tabs, bg=BG)

        self.tabs.add(report_tab, text="Rapports JSON")
        self.tabs.add(
            recap_tab, text="Interventions multisupport"
        )
        self.tabs.add(pdf_tab, text="Anciens PDF")
        self.tabs.add(issue_tab, text="Anomalies")

        self.report_tab = report_tab
        self.pdf_tab = pdf_tab
        self.recap_tab = recap_tab
        self.issue_tab = issue_tab

        self.table = self.make_table(
            report_tab,
            (
                ("date", "Date", 145),
                ("model", "Support", 165),
                ("serial", "N° de série", 160),
                ("type", "Type", 65),
                ("capacity", "Capacité", 90),
                ("result", "Résultat", 115),
                ("client", "Client", 150),
                ("technician", "Technicien", 130),
            ),
        )

        self.table.tag_configure(
            "success", foreground=GREEN
        )
        self.table.tag_configure(
            "failure", foreground=RED
        )
        self.table.tag_configure(
            "cancelled", foreground=ORANGE
        )

        self.recap_table = self.make_table(
            recap_tab,
            (
                ("date", "Date", 145),
                ("client", "Client", 150),
                ("technician", "Technicien", 130),
                ("total", "Supports", 75),
                ("capacity", "Capacité", 90),
                ("duration", "Durée", 145),
                ("result", "Résultat", 130),
                ("reports", "Rapports", 85),
            ),
        )

        self.recap_table.tag_configure(
            "success", foreground=GREEN
        )
        self.recap_table.tag_configure(
            "failure", foreground=RED
        )

        self.pdf_table = self.make_table(
            pdf_tab,
            (
                ("date", "Date du dossier", 140),
                ("file", "Document", 400),
                ("type", "Type", 130),
            ),
        )

        self.issue_table = self.make_table(
            issue_tab,
            (
                ("file", "Fichier", 320),
                ("issue", "Anomalie", 180),
                ("detail", "Détail", 400),
            ),
        )

        actions = tk.Frame(self.parent, bg=BG)
        actions.pack(fill="x", pady=6)

        self.app.button(
            actions, "Retour", self.app.home
        ).pack(side="left")

        self.open_button = self.app.button(
            actions,
            "Ouvrir le document",
            self.open_selected,
        )

        self.open_button.pack(side="right")

        self.tabs.bind(
            "<<NotebookTabChanged>>",
            self.tab_changed,
        )

        self.table.bind(
            "<Double-1>", self.open_from_row
        )

        self.pdf_table.bind(
            "<Double-1>", self.open_from_row
        )

        self.recap_table.bind(
            "<Double-1>", self.open_from_row
        )

    def make_table(self, parent, columns):
        frame = tk.Frame(parent, bg=BG)
        frame.pack(fill="both", expand=True)

        table = ttk.Treeview(
            frame,
            columns=tuple(c[0] for c in columns),
            show="headings",
            selectmode="browse",
        )

        for key, title, width in columns:
            table.heading(key, text=title)
            table.column(
                key, width=width,
                minwidth=55, stretch=False,
            )

        vertical = ttk.Scrollbar(
            frame,
            orient="vertical",
            command=table.yview,
        )

        horizontal = ttk.Scrollbar(
            frame,
            orient="horizontal",
            command=table.xview,
        )

        table.configure(
            yscrollcommand=vertical.set,
            xscrollcommand=horizontal.set,
        )

        table.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")

        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        return table

    @staticmethod
    def clear_table(table):
        children = table.get_children()

        if children:
            table.delete(*children)

    def refresh(self):
        try:
            self.index = build_index(self.output)
        except Exception as exc:
            self.index = None
            self.visible.clear()
            self.pdf_entries.clear()
            self.recap_entries.clear()

            for table in (
                self.table,
                self.recap_table,
                self.pdf_table,
                self.issue_table,
            ):
                self.clear_table(table)

            self.counter.configure(text="Index indisponible")
            self.error.configure(text=str(exc))

            for tab, title in (
                (self.report_tab, "Rapports JSON"),
                (self.recap_tab, "Interventions multisupport"),
                (self.pdf_tab, "Anciens PDF"),
                (self.issue_tab, "Anomalies"),
            ):
                self.tabs.tab(tab, text=title)

            return

        self.fill_pdfs()
        self.fill_issues()

        self.tabs.tab(
            self.report_tab,
            text=f"Rapports JSON ({len(self.index.reports)})",
        )
        self.tabs.tab(
            self.recap_tab,
            text=(
                "Interventions multisupport "
                f"({len(self.index.recaps)})"
            ),
        )

        self.tab_changed()

    def tab_changed(self, event=None):
        selected = self.tabs.select()

        is_report = selected == str(self.report_tab)
        is_recap = selected == str(self.recap_tab)
        enabled = is_report or is_recap

        allowed = RECAP_RESULTS if is_recap else RESULTS
        self.result_box.configure(values=allowed)

        if self.result.get() not in allowed:
            self.result.set("Tous")

        for widget in self.filters.winfo_children():
            if isinstance(widget, ttk.Combobox):
                widget.configure(
                    state="readonly" if enabled else "disabled"
                )
            elif isinstance(widget, tk.Entry):
                widget.configure(
                    state="normal" if enabled else "disabled"
                )

        for button in self.filter_buttons:
            button.configure(
                state="normal" if enabled else "disabled"
            )

        self.update_open_button()
        self.apply_filters()

    def apply_filters(self):
        if self.index is None:
            return

        selected = self.tabs.select()

        if selected == str(self.recap_tab):
            self.apply_recap_filters()
            return

        if selected == str(self.pdf_tab):
            self.error.configure(text="")
            self.counter.configure(
                text=f"{len(self.index.pdfs)} document(s)"
            )
            return

        if selected == str(self.issue_tab):
            self.error.configure(text="")
            self.counter.configure(
                text=f"{len(self.index.issues)} anomalie(s)"
            )
            return

        self.clear_table(self.table)
        self.visible.clear()

        if self.index is None:
            return

        try:
            reports = filter_reports(
                self.index.reports,
                query=self.query.get(),
                technology=self.technology.get(),
                result=self.result.get(),
                start=self.start.get(),
                end=self.end.get(),
            )
        except ValueError as exc:
            self.error.configure(text=str(exc))
            self.counter.configure(text="Filtres invalides")
            return

        self.error.configure(text="")

        for number, entry in enumerate(reports):
            key = str(number)
            self.visible[key] = entry

            self.table.insert(
                "",
                "end",
                iid=key,
                values=report_values(entry),
                tags=(result_tag(entry.result),),
            )

        self.counter.configure(
            text=f"{len(reports)}/{len(self.index.reports)} rapport(s)"
        )

        self.tabs.tab(
            self.report_tab,
            text=f"Rapports JSON ({len(reports)})",
        )

    def apply_recap_filters(self):
        self.clear_table(self.recap_table)
        self.recap_entries.clear()

        if self.index is None:
            return

        try:
            recaps = filter_recaps(
                self.index.recaps,
                query=self.query.get(),
                technology=self.technology.get(),
                result=self.result.get(),
                start=self.start.get(),
                end=self.end.get(),
            )
        except ValueError as exc:
            self.error.configure(text=str(exc))
            self.counter.configure(text="Filtres invalides")
            self.tabs.tab(
                self.recap_tab,
                text="Interventions multisupport (0)",
            )
            return

        self.error.configure(text="")

        for number, entry in enumerate(recaps):
            key = str(number)
            self.recap_entries[key] = entry

            self.recap_table.insert(
                "",
                "end",
                iid=key,
                values=recap_values(entry),
                tags=(recap_tag(entry),),
            )

        self.counter.configure(
            text=(
                f"{len(recaps)}/{len(self.index.recaps)} "
                "intervention(s)"
            )
        )

        self.tabs.tab(
            self.recap_tab,
            text=f"Interventions multisupport ({len(recaps)})",
        )

    def reset_filters(self):
        self.query.set("")
        self.technology.set("Toutes")
        self.result.set("Tous")
        self.start.set("")
        self.end.set("")
        self.apply_filters()

    def fill_pdfs(self):
        self.clear_table(self.pdf_table)
        self.pdf_entries.clear()

        for number, entry in enumerate(self.index.pdfs):
            key = str(number)
            self.pdf_entries[key] = entry

            self.pdf_table.insert(
                "",
                "end",
                iid=key,
                values=(
                    entry.folder_date.isoformat()
                    if entry.folder_date else "—",
                    entry.path.name,
                    "Récapitulatif" if entry.recap else "Rapport",
                ),
            )

        self.tabs.tab(
            self.pdf_tab,
            text=f"Anciens PDF ({len(self.index.pdfs)})",
        )

    def fill_issues(self):
        self.clear_table(self.issue_table)

        for issue in self.index.issues:
            try:
                name = str(
                    issue.path.relative_to(self.output)
                )
            except ValueError:
                name = issue.path.name

            self.issue_table.insert(
                "",
                "end",
                values=(
                    name or ".",
                    ISSUE_LABELS.get(
                        issue.code, issue.code
                    ),
                    issue.detail,
                ),
            )

        self.tabs.tab(
            self.issue_tab,
            text=f"Anomalies ({len(self.index.issues)})",
        )

    def update_open_button(self, event=None):
        selected = self.tabs.select()

        self.open_button.configure(
            state="disabled"
            if selected == str(self.issue_tab)
            else "normal"
        )

    def open_from_row(self, event):
        row = event.widget.identify_row(event.y)

        if row:
            event.widget.selection_set(row)
            self.open_selected()

    def open_selected(self):
        selected = self.tabs.select()

        if selected == str(self.report_tab):
            table = self.table
            entries = self.visible
            extension = ".json"

        elif selected == str(self.recap_tab):
            table = self.recap_table
            entries = self.recap_entries
            extension = ".json"

        elif selected == str(self.pdf_tab):
            table = self.pdf_table
            entries = self.pdf_entries
            extension = ".pdf"

        else:
            return

        selection = table.selection()

        if not selection:
            messagebox.showwarning(
                "Historique",
                "Sélectionner un document.",
                parent=self.root,
            )
            return

        entry = entries.get(selection[0])

        if entry is None:
            return

        try:
            path = checked_path(
                self.output, entry.path, extension
            )

            if selected == str(self.recap_tab):
                self.open_recap(entry.path)

            elif extension == ".json":
                self.open_json(path)
            else:
                subprocess.Popen(
                    ["xdg-open", str(path)]
                )

        except (
            OSError, ValueError, TypeError,
            OverflowError, RecursionError,
        ) as exc:
            messagebox.showerror(
                "Ouverture impossible",
                str(exc),
                parent=self.root,
            )

    def open_recap(self, path):
        from recap_detail import show_recap

        show_recap(self.root, self.output, path)

    def open_json(self, path):
        from report_storage import load_report
        from report_detail import show_report

        report = load_report(path)
        show_report(self.root, report)
