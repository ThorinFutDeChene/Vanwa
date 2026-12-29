"""Read-only presentation of validated technical reports."""

from datetime import datetime
import tkinter as tk
from tkinter import ttk

from report_schema import validate_report
from native_report import physical_proof_rows


BG = "#171B22"
PANEL = "#222831"
FG = "#F2F1EE"
MUTED = "#ACB3BE"
COPPER = "#C47A2C"
GREEN = "#74C69D"
RED = "#F07878"
ORANGE = "#E8A45C"

DISCLAIMER = (
    "RAPPORT DE SIMULATION — NON VALABLE "
    "COMME CERTIFICAT D'EFFACEMENT PHYSIQUE"
)


def document_disclaimer(doc):
    if doc["simulation"]:
        return DISCLAIMER
    if not doc["physical_verified"]:
        return "RAPPORT D’INTERVENTION NON CERTIFIÉ — EFFACEMENT PHYSIQUE NON ATTESTÉ"
    from native_methods import ATA_CLEAR_METHOD
    if doc.get("native_ssd_metrics", {}).get("method") == ATA_CLEAR_METHOD:
        return "RAPPORT PHYSIQUE VÉRIFIÉ — CLEAR, capacité adressable uniquement ; aucune attestation PURGE."
    if any(s.get("native_ssd_metrics", {}).get("method") == ATA_CLEAR_METHOD for s in doc.get("supports", ())):
        return "RAPPORT PHYSIQUE — contient CLEAR ; aucune attestation PURGE globale."
    if "physical_hdd_metrics" in doc:
        return "RAPPORT PHYSIQUE VÉRIFIÉ — CLEAR, capacité adressable uniquement ; aucune attestation PURGE."
    if "native_ssd_metrics" in doc:
        return "RAPPORT PHYSIQUE — achèvement natif vérifié ; aucune attestation PURGE."
    if doc.get("supports"):
        return "RAPPORT PHYSIQUE — preuves par support ; aucune attestation PURGE globale."
    return "RAPPORT PHYSIQUE — capacité adressable uniquement"


def display_value(value):
    if value is None or value == "":
        return "Non renseigné"

    return str(value)


def system_disk_label(value):
    return "Non déterminé" if value is None else "Oui" if value else "Non"


def format_date(value):
    return datetime.fromisoformat(value).strftime(
        "%d/%m/%Y à %H:%M:%S %z"
    )


def format_capacity(value):
    if value >= 10**12:
        return f"{value / 10**12:g} To ({value:,} octets)".replace(",", " ")

    return f"{value / 10**9:g} Go ({value:,} octets)".replace(",", " ")


def format_duration(value):
    seconds = int(value)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)

    return f"{hours:02d} h {minutes:02d} min {seconds:02d} s"


def result_color(result):
    return {
        "SIMULATION": GREEN,
        "SUCCÈS": GREEN,
        "ÉCHEC": RED,
        "ANNULATION": ORANGE,
        "INDÉTERMINÉ": ORANGE,
        "BLOQUÉ": ORANGE,
    }.get(result, FG)


def build_sections(report):
    validate_report(report)

    support = report["support"]
    operation = report["operation"]
    intervention = report["intervention"]
    engine = report["engine"]

    sections = [
        (
            "Identification du rapport",
            (
                ("Identifiant", report["report_id"]),
                ("Moteur", engine["name"]),
                ("Version", engine["version"]),
                ("Version du schéma", report["schema_version"]),
            ),
        ),
        (
            "Intervention",
            (
                ("Client", intervention["client"]),
                ("Technicien", intervention["technician"]),
            ),
        ),
        (
            "Identification du support",
            (
                ("Fabricant", support["manufacturer"]),
                ("Modèle", support["model"]),
                ("Numéro de série", support["serial"]),
                ("Capacité", format_capacity(
                    support["capacity_bytes"]
                )),
                ("Technologie", support["technology"]),
                ("Interface", support["transport"]),
                (
                    "Disque système",
                    system_disk_label(support["system_disk"]),
                ),
            ),
        ),
    ]

    if support["system_disk"] is not False:
        computer = report["computer"]
        rows = (
            ("Marque", computer["Marque"]),
            ("Modèle", computer["Modèle"]),
            ("Numéro de série", computer["N° de série"]),
        )
        if support["system_disk"] is None:
            rows += (("UUID de l’ordinateur", computer.get("UUID système", "Non disponible")),)
        sections.append((
            "Ordinateur de traitement" if support["system_disk"] is None else "Identification de l'ordinateur",
            rows,
        ))

    sections.extend((
        (
            "Opération",
            (
                (
                    "Méthode envisagée" if "physical_attempt" in report else "Méthode simulée" if report["simulation"] else "Méthode physique",
                    operation["method"],
                ),
                ("Début", format_date(operation["started_at"])),
                ("Fin", format_date(operation["ended_at"])),
                ("Durée", format_duration(
                    operation["duration_seconds"]
                )),
            ),
        ),
        (
            "Résultat et vérification",
            (
                ("Résultat technique", operation["result"]),
                ("Détail du contrôle", operation["verification_detail"]),
                ("Simulation", "Oui" if report["simulation"] else "Non"),
                (
                    "Effacement physique vérifié",
                    "Oui" if report["physical_verified"] else "Non",
                ),
            ),
        ),
    ))

    if "physical_attempt" in report:
        attempt = report["physical_attempt"]
        sections.append((
            "Rapport d’intervention — NON CERTIFIÉ",
            (
                ("État", "Effacement non démarré" if attempt["status"] == "not_started" else "Exécution non confirmée"),
                ("Code de cause", attempt["code"]),
                ("Phase", attempt["phase"]),
                ("Journal de diagnostic", attempt["journal_id"]),
            ),
        ))

    if report["schema_version"] >= 2:
        labels = (
            "UUID système", "Capacité apparente (octets)", "Capacité réelle (octets)",
            "Algorithme PRNG", "Dernière passe", "Mode de vérification",
            "Octets effacés", "Pourcentage effacé", "Passes demandées", "Passes réalisées",
            "HPA présent", "Taille HPA (octets)", "DCO présent", "Taille DCO (octets)",
            "Erreurs d'écriture", "Erreurs de synchronisation", "Erreurs de vérification",
            "Débit moyen (octets/s)", "État final natif", "Code retour contrôleur",
        )
        from report_schema import TECHNICAL_FIELDS
        statuses = {"unavailable": "Non disponible", "not_applicable": "Sans objet",
                    "simulation": "Simulation", "measured": "Mesuré"}
        rows = []
        for key, label in zip(TECHNICAL_FIELDS, labels):
            metric = report["technical_metrics"][key]
            status = statuses[metric["status"]]
            value = metric["value"]
            rows.append((label, status if value is None else f"{value} — {status}"))
        # Keep the existing section structure for legacy consumers.
        sections[-1] = (sections[-1][0], sections[-1][1] + tuple(rows))

    proof_rows = physical_proof_rows(report.get("native_ssd_metrics"),report.get("physical_hdd_metrics"),
                                     capacity=support["capacity_bytes"])
    if proof_rows:
        from native_methods import ATA_CLEAR_METHOD
        title=("Assainissement logique CLEAR — preuves et limites"
               if report.get("native_ssd_metrics",{}).get("method")==ATA_CLEAR_METHOD or "physical_hdd_metrics" in report
               else "Achèvement natif — preuves et limites")
        sections.append((title,proof_rows))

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


def show_report(parent, report):
    sections = build_sections(report)

    window = tk.Toplevel(parent)
    window.title("Vanwa — Rapport technique")
    window.geometry("820x650")
    window.minsize(600, 450)
    window.configure(bg=BG)
    window.transient(parent)

    header = tk.Frame(window, bg=BG)
    header.pack(fill="x", padx=18, pady=12)

    tk.Label(
        header,
        text="VANWA — RAPPORT TECHNIQUE",
        font=("Orbitron", 16, "bold"),
        fg=COPPER,
        bg=BG,
    ).pack(anchor="w")

    tk.Label(
        header,
        text=document_disclaimer(report),
        font=("DejaVu Sans", 10, "bold"),
        fg=ORANGE,
        bg=BG,
        wraplength=540,
        justify="left",
    ).pack(anchor="w", pady=6)

    result = report["operation"]["result"]

    tk.Label(
        header,
        text=result,
        font=("Orbitron", 14, "bold"),
        fg=result_color(result),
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

    for title, rows in sections:
        text.insert("end", title + "\n", "section")

        for label, value in rows:
            text.insert("end", label + "\n", "label")
            text.insert("end", value + "\n", "value")

        text.insert("end", "\n")

    text.configure(state="disabled")

    window.bind(
        "<Escape>",
        lambda event: window.destroy(),
    )

    return window
