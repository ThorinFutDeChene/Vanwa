"""Portable search and filtering of indexed reports."""

from datetime import date
import unicodedata


def normalize(value):
    text = unicodedata.normalize(
        "NFKD", str(value).casefold()
    )

    text = "".join(
        char for char in text
        if not unicodedata.combining(char)
    )

    return " ".join(text.split())


def search_reports(
    reports,
    *,
    query="",
    serial="",
    technology="",
    result="",
    client="",
    technician="",
    date_from=None,
    date_to=None,
):
    """Combine all supplied filters using AND semantics."""

    for value in (date_from, date_to):
        if value is not None and type(value) is not date:
            raise TypeError("Date de recherche invalide")

    if (
        date_from is not None
        and date_to is not None
        and date_from > date_to
    ):
        raise ValueError("Periode de recherche invalide")

    terms = normalize(query).split()

    serial = normalize(serial)
    technology = normalize(technology)
    result = normalize(result)
    client = normalize(client)
    technician = normalize(technician)

    matches = []

    for entry in reports:

        searchable = normalize(" ".join((
            entry.report_id,
            entry.manufacturer,
            entry.model,
            entry.serial,
            entry.technology,
            entry.transport,
            entry.method,
            entry.result,
            entry.client,
            entry.technician,
            entry.engine,
            entry.engine_version,
        )))

        if not all(
            term in searchable for term in terms
        ):
            continue

        if serial and serial not in normalize(
            entry.serial
        ):
            continue

        if technology and technology != normalize(
            entry.technology
        ):
            continue

        if result and result != normalize(
            entry.result
        ):
            continue

        if client and client not in normalize(
            entry.client
        ):
            continue

        if technician and technician not in normalize(
            entry.technician
        ):
            continue

        operation_date = entry.started_at.date()

        if (
            date_from is not None
            and operation_date < date_from
        ):
            continue

        if (
            date_to is not None
            and operation_date > date_to
        ):
            continue

        matches.append(entry)

    return tuple(matches)
