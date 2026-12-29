#!/usr/bin/env python3
"""Reuse ONLY the exact previously qualified runtime for a DEV13 test candidate.

This never installs software, accesses a physical disk or publishes a release.
The current Manager source is freshly assembled, not copied from the old ZIP.
No claim is made that the new Manager code has already run under Windows.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_SHA256 = 'b0379c8714aeb98fa53966efbf9f8dfdace05899b4e593dc87b770c07fc7f1cb'
REFERENCE_BYTES = 65955777
REFERENCE_COMMIT = '756c5a368ebe7451562bc2e7c63fd6cb849878e2'
REFERENCE_ARTIFACT = 'DEV12 exact candidate (not published)'
sys.path.insert(0, str(ROOT / 'app'))
from portable_update import _zip_entries


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def load_script(name):
    path = ROOT / 'scripts' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assemble(reference, output, archive):
    reference = Path(reference).resolve(strict=True)
    output, archive = Path(output).resolve(), Path(archive).resolve()
    if (output.exists() or archive.exists() or output == archive or
            archive.is_relative_to(output) or output.is_relative_to(ROOT) or
            archive.is_relative_to(ROOT)):
        raise ValueError('Utiliser des destinations neuves hors du dépôt.')
    if reference.stat().st_size != REFERENCE_BYTES or digest(reference) != REFERENCE_SHA256:
        raise ValueError('Archive de référence DEV12 différente ; refus.')
    with zipfile.ZipFile(reference) as z:
        entries = _zip_entries(z)
        if z.testzip() is not None:
            raise ValueError('Archive de référence corrompue.')
        expected = (ROOT / 'packaging/requirements-manager.txt').read_bytes().replace(b'\r\n', b'\n')
        if z.read('Manager/requirements-manager.txt').replace(b'\r\n', b'\n') != expected:
            raise ValueError('Les dépendances Manager ont changé ; reconstruire les runtimes.')
        load_script('build-manager').assemble(output)
        runtime_rows = []
        for info, rel in entries:
            if rel.parts[0] != 'Runtime':
                continue
            dest = output.joinpath(*rel.parts)
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as inp, dest.open('xb') as out:
                    shutil.copyfileobj(inp, out, length=1024 * 1024)
                dest.chmod((info.external_attr >> 16) & 0o777 or 0o644)
                runtime_rows.append([rel.as_posix(), info.file_size, digest(dest)])
        # Every runtime file subsequently included in the candidate must exactly
        # match the reference bytes, including names. No old Manager code reused.
        expected_rows = sorted(runtime_rows)
        actual_rows = sorted([p.relative_to(output).as_posix(), p.stat().st_size, digest(p)]
                             for p in (output / 'Runtime').rglob('*') if p.is_file())
        if actual_rows != expected_rows:
            raise ValueError('Inventaire runtime différent après préparation.')
        for name, size, wanted in expected_rows:
            with z.open(name) as f:
                if hashlib.file_digest(f, 'sha256').hexdigest() != wanted:
                    raise ValueError('Un fichier runtime diffère de la référence.')
    load_script('package-dev-manager').pack(output, archive)
    with zipfile.ZipFile(archive) as z:
        actual = []
        for info in z.infolist():
            if info.filename.startswith('Runtime/') and not info.is_dir():
                with z.open(info) as f:
                    actual.append([info.filename, info.file_size, hashlib.file_digest(f, 'sha256').hexdigest()])
        if sorted(actual) != expected_rows:
            raise ValueError('Inventaire runtime modifié dans le ZIP candidat.')
    proof = dict(reference_commit=REFERENCE_COMMIT, reference_artifact=REFERENCE_ARTIFACT,
                 reference_sha256=REFERENCE_SHA256, runtime_files=len(expected_rows),
                 candidate_sha256=digest(archive), candidate_bytes=archive.stat().st_size,
                 windows_candidate_tested=False, publication=False)
    print(json.dumps(proof, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('reference', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('archive', type=Path)
    a = p.parse_args()
    assemble(a.reference, a.output, a.archive)
