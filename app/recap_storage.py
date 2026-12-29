"""Non-destructive multisupport recap storage."""

import os
import stat

from pathlib import Path
from certificates import validate_destination
from document_storage import (
    save_document,
    load_document,
    list_documents,
)
from recap_schema import (
    validate_recap,
    serialize_recap,
    deserialize_recap,
    parse_date,
)


def recap_relative_path(recap):
    validate_recap(recap)

    started = parse_date(
        recap["operation"]["started_at"]
    )

    return (
        Path(started.date().isoformat())
        / (recap["recap_id"] + ".json")
    )


def load_recap(path):
    return load_document(
        path,
        deserialize=deserialize_recap,
        relative_path=recap_relative_path,
        strict_date=True,
    )


def save_recap(root, recap):
    relative = recap_relative_path(recap)
    payload = serialize_recap(recap).encode("utf-8")

    return save_document(
        root,
        relative,
        payload,
        recap,
        validate_destination=validate_destination,
        loader=load_recap,
    )


def load_recap_snapshot(path):
    return load_document(path,deserialize=deserialize_recap,
                         relative_path=recap_relative_path,strict_date=True,with_payload=True)


def list_recaps(root):
    return list_documents(
        root,
        lambda name: name.startswith("VANWA-RECAP-"),
    )
