"""Independent signature session; never modifies technical reports."""
import hashlib
import json
import secrets
import threading
import time
import uuid
from datetime import datetime, timezone

class SignatureSession:
    def __init__(self, documents, ttl=900):
        self.documents = {}
        for payload in documents:
            doc = json.loads(payload)
            if doc.get("document_type") == "disk_erasure_report":
                from report_schema import validate_report
                validate_report(doc)
                ident = doc["report_id"]
            elif doc.get("document_type") == "disk_erasure_recap":
                from recap_schema import validate_recap
                validate_recap(doc)
                ident = doc["recap_id"]
            else:
                raise ValueError("Document incompatible")
            if ident in self.documents:
                raise ValueError("Document duplique")
            self.documents[ident] = hashlib.sha256(payload).hexdigest()
        if not self.documents or not 0 < ttl <= 3600:
            raise ValueError("Session invalide")
        self.token = secrets.token_urlsafe(32)
        self.deadline = time.monotonic() + ttl
        self.lock = threading.Lock()
        self.closed = False

    def cancel(self):
        with self.lock:
            self.closed = True

    def submit(self, token, surname, given_name, role, strokes, accepted, persist):
        with self.lock:
            if self.closed or time.monotonic() >= self.deadline:
                raise PermissionError("Session fermee")
            if not isinstance(token, str) or not secrets.compare_digest(token, self.token):
                raise PermissionError("Jeton invalide")
            if role not in ("technician", "client_representative") or accepted is not True:
                raise ValueError("Attestation invalide")
            names = []
            for name in (surname, given_name):
                if not isinstance(name, str) or not 0 < len(name.strip()) <= 120:
                    raise ValueError("Identite invalide")
                names.append(name.strip())
            if not isinstance(strokes, list) or not 0 < len(strokes) <= 128:
                raise ValueError("Signature invalide")
            points = []
            for stroke in strokes:
                if not isinstance(stroke, list) or not 1 <= len(stroke) <= 4096:
                    raise ValueError("Trace invalide")
                for point in stroke:
                    if not isinstance(point, list) or len(point) != 2 or any(
                        type(v) not in (int, float) or not 0 <= v <= 1 for v in point
                    ):
                        raise ValueError("Coordonnees invalides")
                    points.append(tuple(point))
            if len(points) > 16000 or len(set(points)) < 2:
                raise ValueError("Trace insuffisante")
            now = datetime.now(timezone.utc)
            document = {
                "schema_version": 1,
                "document_type": "disk_erasure_signature",
                "signature_id": f"VANWA-SIGN-{now:%Y%m%d}-{uuid.uuid4().hex.upper()}",
                "signed_at": now.isoformat(),
                "signer": {"surname": names[0], "given_name": names[1], "role": role},
                "documents": dict(self.documents),
                "attestation": "Prise de connaissance des rapports references",
                "strokes": strokes,
            }
            persist(document)
            self.closed = True
            return document
