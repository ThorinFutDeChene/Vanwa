"""Record a verified ISO staging ticket without modifying the native boot area."""
import json
from pathlib import Path
from portable_update import _save_json
from update_service import STATE, Candidate, asset_name, file_digest, iso_state, usb_identity, version_key, _regular, validate_iso_candidate, digest_stream

def save_ticket(candidate, path, root, *, guard=usb_identity, progress=None):
    root=Path(root).resolve(strict=True);path=Path(path);identity=guard(root)
    def check():
        if guard(root)!=identity:raise RuntimeError('Support Vanwa change')
    current=iso_state(root)
    if (not isinstance(candidate,Candidate) or candidate.component!='iso' or current is None
            or version_key(candidate.version)<=version_key(current)):
        raise ValueError('Version ISO non compatible')
    if (path!=root/STATE/'downloads'/asset_name(candidate.version,'iso') or not _regular(path)
            or path.stat().st_size!=candidate.size or digest_stream(path,progress=progress,metric='iso_verify',check=check)!=candidate.digest):
        raise ValueError('ISO telechargee invalide')
    validate_iso_candidate(candidate,root)
    record={'schema':1,'version':candidate.version,'name':path.name,'sha256':candidate.digest,
            'size':candidate.size,'current':current}
    check()
    if progress is not None: progress.begin_commit('iso_commit')
    _save_json(path.with_suffix('.ticket.json'),record,check)
    return path.with_suffix('.ticket.json')
