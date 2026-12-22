"""Independent signature documents, without modifying technical reports."""
import json
import re
from datetime import datetime
from pathlib import Path
from certificates import validate_destination
from document_storage import save_document, load_document, list_documents

def signature_relative_path(doc):
    if doc["schema_version"] != 1 or doc["document_type"] != "disk_erasure_signature":
        raise ValueError("Signature incompatible")
    stamp = datetime.fromisoformat(doc["signed_at"])
    ident = doc["signature_id"]
    if stamp.tzinfo is None or not re.fullmatch(
        f"VANWA-SIGN-{stamp:%Y%m%d}-[0-9A-F]{{32}}", ident
    ):
        raise ValueError("Identifiant invalide")
    if not doc["documents"] or any(
        not re.fullmatch(r"VANWA-(?:RECAP-)?[0-9]{8}-[0-9A-F]{32}", key)
        or not re.fullmatch(r"[0-9a-f]{64}", value)
        for key, value in doc["documents"].items()
    ):
        raise ValueError("References invalides")
    return Path(stamp.date().isoformat()) / (ident + ".json")

def deserialize_signature(payload):
    doc = json.loads(payload)
    signature_relative_path(doc)
    return doc

def load_signature(path):
    return load_document(path, deserialize=deserialize_signature,
                         relative_path=signature_relative_path, strict_date=True)

def save_signature(root, doc):
    relative = signature_relative_path(doc)
    payload = (json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False)+"\n").encode()
    return save_document(root, relative, payload, doc,
                         validate_destination=validate_destination, loader=load_signature)

def list_signatures(root):
    return list_documents(root, lambda name: name.startswith("VANWA-SIGN-"))
