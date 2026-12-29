"""Storage of individual Vanwa technical reports."""

import os
from datetime import datetime
from pathlib import Path

from certificates import validate_destination
from document_storage import (
    save_document,
    load_document,
    list_documents,
)
from report_schema import (
    validate_report,
    serialize_report,
    deserialize_report,
)


def report_relative_path(report):
    """Return a validated relative storage path."""

    validate_report(report)

    started = datetime.fromisoformat(
        report["operation"]["started_at"]
    )

    return (
        Path(started.date().isoformat())
        / (report["report_id"] + ".json")
    )


def save_report(root, report):
    relative = report_relative_path(report)
    payload = serialize_report(report).encode("utf-8")

    return save_document(
        root,
        relative,
        payload,
        report,
        validate_destination=validate_destination,
        loader=load_report,
    )


def load_report(path):
    return load_document(
        path,
        deserialize=deserialize_report,
        relative_path=report_relative_path,
        strict_date=False,
    )


def load_report_snapshot(path):
    return load_document(path,deserialize=deserialize_report,
                         relative_path=report_relative_path,strict_date=False,with_payload=True)


def list_reports(root):
    return list_documents(
        root,
        lambda name: (
            name.startswith(("VANWA-", "TDE-"))
            and not name.startswith(("VANWA-RECAP-", "VANWA-SIGN-"))
        ),
    )
