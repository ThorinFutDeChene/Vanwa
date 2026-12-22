"""Read-only search of multisupport interventions."""

from datetime import date
import unicodedata


STATUSES = (
    "SUCCES",
    "ANOMALIES",
    "ECHEC TECHNIQUE",
    "ANNULATION",
    "ECHEC EXPORT",
)

TECHNOLOGIES = ("HDD", "SSD", "NVME")


def normalize(value):
    text = unicodedata.normalize(
        "NFKD", str(value).casefold()
    )
    text = "".join(
        char for char in text
        if not unicodedata.combining(char)
    )
    return " ".join(text.split())


def contains(value, query):
    return normalize(query) in normalize(value)


def matches_status(entry, status):
    if not status:
        return True

    if status == "succes":
        return entry.successful_intervention

    if status == "anomalies":
        return not entry.successful_intervention

    if status == "echec technique":
        return entry.technical_failure > 0

    if status == "annulation":
        return entry.cancelled > 0

    if status == "echec export":
        return entry.export_failed > 0

    return False


def search_recaps(
    recaps,
    *,
    query="",
    serial="",
    client="",
    technician="",
    technology="",
    status="",
    date_from=None,
    date_to=None,
):
    for value in (date_from, date_to):
        if value is not None and type(value) is not date:
            raise ValueError("Date de recherche invalide")

    if (
        date_from is not None
        and date_to is not None
        and date_from > date_to
    ):
        raise ValueError("Periode de recherche invalide")

    status = normalize(status)
    technology = normalize(technology)

    if status and status not in {
        normalize(value) for value in STATUSES
    }:
        raise ValueError("Statut inconnu")

    if technology and technology not in {
        normalize(value) for value in TECHNOLOGIES
    }:
        raise ValueError("Technologie inconnue")

    terms = normalize(query).split()
    results = []

    for entry in recaps:
        day = entry.started_at.date()

        if date_from is not None and day < date_from:
            continue

        if date_to is not None and day > date_to:
            continue

        if not contains(entry.client, client):
            continue

        if not contains(entry.technician, technician):
            continue

        if not matches_status(entry, status):
            continue

        if serial or technology:
            matching_supports = [
                support for support in entry.supports
                if contains(support.serial, serial)
                and (
                    not technology
                    or normalize(support.technology)
                    == technology
                )
            ]

            if not matching_supports:
                continue

        fields = [
            entry.recap_id,
            entry.client,
            entry.technician,
            entry.engine,
            entry.engine_version,
            day.isoformat(),
        ]

        for support in entry.supports:
            fields.extend((
                support.manufacturer,
                support.model,
                support.serial,
                support.technology,
                support.transport,
                support.method,
                support.technical_result,
                support.report_id or "",
            ))

        haystack = normalize(" ".join(fields))

        if not all(term in haystack for term in terms):
            continue

        results.append(entry)

    return tuple(results)
