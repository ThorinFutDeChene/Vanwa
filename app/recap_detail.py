"""Read-only presentation of multisupport interventions."""

import tkinter as tk

from pathlib import Path
from tkinter import ttk, messagebox

from recap_schema import validate_recap
from recap_storage import load_recap
from report_storage import load_report
from report_index import build_index, RecapEntry, ReportEntry

from native_report import physical_proof_rows
from report_detail import (
    BG, PANEL, FG, MUTED, COPPER, GREEN, RED, ORANGE,
    DISCLAIMER, document_disclaimer,
    display_value,
    format_date,
    format_capacity,
    format_duration,
    system_disk_label,
    show_report,
)


REFERENCE_ISSUES = frozenset({
    "MISSING_REPORT_REFERENCE",
    "INCONSISTENT_REPORT_REFERENCE",
})


def reference_status(index, recap_entry, support):
    if not support.exported:
        return "ÉCHEC EXPORT", None

    candidates = [
        entry for entry in index.reports
        if entry.report_id == support.report_id
    ]

    if len(candidates) != 1:
        return "RAPPORT MANQUANT OU AMBIGU", None

    for issue in index.issues:
        if issue.path != recap_entry.path:
            continue

        if issue.code not in REFERENCE_ISSUES:
            continue

        reference = issue.detail.split(":", 1)[0]

        if reference == support.report_id:
            return "RAPPORT INCOHÉRENT", None

    report = candidates[0]

    for issue in index.issues:
        if (
            issue.path == report.path
            and issue.code == "DATE_MISMATCH"
        ):
            return "EMPLACEMENT INCOHÉRENT", None

    return "DISPONIBLE", report


def load_context(root, path):
    from history_view import checked_path

    root = Path(root)
    path = Path(path)

    checked = checked_path(root, path, ".json")
    recap = load_recap(checked)

    index = build_index(root)

    candidates = [
        entry for entry in index.recaps
        if entry.path == path
        and entry.recap_id == recap["recap_id"]
    ]

    if len(candidates) != 1:
        raise ValueError(
            "Intervention absente, invalide ou ambiguë."
        )

    entry = candidates[0]

    if RecapEntry.from_recap(path, recap) != entry:
        raise ValueError(
            "Intervention modifiée pendant la consultation."
        )

    return recap, entry, index


def load_reference(root, recap_path, report_id):
    from history_view import checked_path

    recap, entry, index = load_context(root, recap_path)

    supports = [
        support for support in entry.supports
        if support.report_id == report_id
        and support.exported
    ]

    if len(supports) != 1:
        raise ValueError("Référence individuelle non autorisée.")

    status, report_entry = reference_status(
        index, entry, supports[0]
    )

    if report_entry is None:
        raise ValueError(status)

    path = checked_path(
        root, report_entry.path, ".json"
    )

    report = load_report(path)

    if (
        ReportEntry.from_report(report_entry.path, report)
        != report_entry
    ):
        raise ValueError(
            "Rapport modifié pendant la consultation."
        )

    return report


def build_recap_sections(recap):
    validate_recap(recap)

    operation = recap["operation"]
    intervention = recap["intervention"]
    engine = recap["engine"]
    counts = recap["counts"]

    sections = [
        (
            "Identification de l'intervention",
            (
                ("Identifiant", recap["recap_id"]),
                ("Moteur", engine["name"]),
                ("Version", engine["version"]),
                ("Version du schéma", recap["schema_version"]),
                ("Client", intervention["client"]),
                ("Technicien", intervention["technician"]),
            ),
        ),
        (
            "Durée et capacité",
            (
                ("Début", format_date(operation["started_at"])),
                ("Fin", format_date(operation["ended_at"])),
                (
                    "Durée totale",
                    format_duration(operation["duration_seconds"]),
                ),
                ("Nombre de supports", counts["total"]),
                (
                    "Capacité cumulée",
                    format_capacity(counts["total_capacity_bytes"]),
                ),
            ),
        ),
        (
            "Bilan technique et documentaire",
            (
                ("Simulations réussies" if recap["simulation"] else "Traitements réussis", counts["technical_success"]),
                ("Échecs techniques", counts["technical_failure"]),
                ("Annulations", counts["cancelled"]),
                ("Rapports enregistrés", counts["exported"]),
                ("Échecs export", counts["export_failed"]),
                ("Succès complets", counts["successful"]),
                ("Simulation", "Oui" if recap["simulation"] else "Non"),
                ("Effacement physique vérifié", "Oui" if recap["physical_verified"] else "Non"),
            ),
        ),
    ]

    if "computer" in recap:
        pc = recap["computer"]
        sections.append(("Ordinateur de traitement", (
            ("Marque", pc["Marque"]), ("Modèle", pc["Modèle"]),
            ("Numéro de série", pc["N° de série"]),
            ("UUID de l’ordinateur", pc.get("UUID système", "Non disponible")),
        )))

    for number, support in enumerate(recap["supports"], 1):
        sections.append((
            f"Support {number} — {support['model']}",
            (
                ("Fabricant", support["manufacturer"]),
                ("Modèle", support["model"]),
                ("Numéro de série", support["serial"]),
                (
                    "Capacité",
                    format_capacity(support["capacity_bytes"]),
                ),
                ("Technologie", support["technology"]),
                ("Interface", support["transport"]),
                (
                    "Disque système",
                    system_disk_label(support["system_disk"]),
                ),
                ("Méthode envisagée" if "physical_attempt" in support else "Méthode physique" if "native_ssd_metrics" in support or "physical_hdd_metrics" in support else "Méthode simulée", support["method"]),
                ("Résultat technique", support["technical_result"]),
                ("Détail du contrôle", support["technical_detail"]),
                *physical_proof_rows(support.get("native_ssd_metrics"),support.get("physical_hdd_metrics"),
                                    capacity=support["capacity_bytes"],exported=support["exported"]),
                *((("Journal de diagnostic", support["physical_attempt"]["journal_id"]), ("Code de cause", support["physical_attempt"]["code"])) if "physical_attempt" in support else ()),
                (
                    "Export JSON",
                    "Enregistré" if support["exported"] else "Échec",
                ),
                ("Erreur export", support["export_error"] or "Aucune"),
                ("Rapport individuel", support["report_id"]),
            ),
        ))

    return tuple(
        (
            title,
            tuple(
                (label, display_value(value))
                for label, value in rows
            ),
        )
        for title, rows in sections
    )


def show_recap(parent, root, path):
    recap, entry, index = load_context(root, path)
    sections = build_recap_sections(recap)

    references = tuple(
        reference_status(index, entry, support)
        for support in entry.supports
    )

    good = (
        entry.successful_intervention
        and all(status == "DISPONIBLE"
                for status, _ in references)
    )

    window = tk.Toplevel(parent)
    window.title("Vanwa — Intervention multisupport")
    window.geometry("900x700")
    window.minsize(650, 450)
    window.configure(bg=BG)
    window.transient(parent)

    header = tk.Frame(window, bg=BG)
    header.pack(fill="x", padx=18, pady=12)

    tk.Label(
        header,
        text="VANWA — INTERVENTION MULTISUPPORT",
        font=("Orbitron", 16, "bold"),
        fg=COPPER,
        bg=BG,
    ).pack(anchor="w")

    tk.Label(
        header,
        text=document_disclaimer(recap),
        font=("DejaVu Sans", 10, "bold"),
        fg=ORANGE,
        bg=BG,
        wraplength=600,
        justify="left",
    ).pack(anchor="w", pady=6)

    tk.Label(
        header,
        text=("SIMULATION OK" if recap["simulation"] else "TRAITEMENT OK") if good else "ANOMALIES",
        font=("Orbitron", 14, "bold"),
        fg=GREEN if good else RED,
        bg=BG,
    ).pack(anchor="w")

    footer = tk.Frame(window, bg=BG)
    footer.pack(side="bottom", fill="x", padx=18, pady=10)

    ttk.Button(
        footer,
        text="Fermer",
        command=window.destroy,
    ).pack(side="right")

    tk.Label(
        footer,
        text="Consultation en lecture seule",
        fg=MUTED,
        bg=BG,
    ).pack(side="left")

    frame = tk.Frame(window, bg=BG)
    frame.pack(fill="both", expand=True, padx=18)

    text = tk.Text(
        frame,
        bg=PANEL,
        fg=FG,
        font=("DejaVu Sans", 11),
        relief="flat",
        wrap="word",
        padx=14,
        pady=12,
        spacing3=4,
    )

    scrollbar = ttk.Scrollbar(
        frame,
        orient="vertical",
        command=text.yview,
    )

    text.configure(yscrollcommand=scrollbar.set)

    scrollbar.pack(side="right", fill="y")
    text.pack(fill="both", expand=True)

    text.tag_configure(
        "section",
        foreground=COPPER,
        font=("DejaVu Sans", 13, "bold"),
        spacing1=12,
        spacing3=8,
    )

    text.tag_configure(
        "label",
        foreground=MUTED,
        font=("DejaVu Sans", 10, "bold"),
    )

    text.tag_configure(
        "value",
        foreground=FG,
        lmargin1=12,
        lmargin2=12,
    )

    text.tag_configure("success", foreground=GREEN)
    text.tag_configure("failure", foreground=RED)

    def open_individual(report_id):
        try:
            report = load_reference(root, path, report_id)
            show_report(window, report)

        except (
            OSError, ValueError, TypeError,
            OverflowError, RecursionError,
        ) as exc:
            messagebox.showerror(
                "Rapport indisponible",
                str(exc),
                parent=window,
            )

    for number, (title, rows) in enumerate(sections):
        text.insert("end", title + "\n", "section")

        for label, value in rows:
            text.insert("end", label + "\n", "label")
            text.insert("end", value + "\n", "value")

        if number >= 3:
            support = entry.supports[number - 3]
            status, report_entry = references[number - 3]

            text.insert(
                "end",
                "Disponibilité du rapport : " + status + "\n",
                "success" if report_entry else "failure",
            )

            if report_entry is not None:
                button = ttk.Button(
                    text,
                    text="Consulter le rapport individuel",
                    command=lambda rid=support.report_id:
                        open_individual(rid),
                )

                text.window_create("end", window=button)
                text.insert("end", "\n")

        text.insert("end", "\n")

    text.configure(state="disabled")

    window.bind(
        "<Escape>",
        lambda event: window.destroy(),
    )

    return window
