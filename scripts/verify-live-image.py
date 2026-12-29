#!/usr/bin/env python3
"""Verify actual extracted ISO payload against exact build manifest (read-only)."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat


def sha(path):
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'Fichier non régulier : {path}')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(embedded, manifest, boot_report, expected_commit=None):
    embedded=Path(embedded)
    manifest=Path(manifest)
    if sha(embedded/'build-info.json') != sha(manifest):
        raise ValueError('Manifeste embarqué différent')
    data=json.loads(manifest.read_text(encoding='utf-8'))
    if data.get('schema') != 1 or data.get('repository') != 'ThorinFutDeChene/Vanwa':
        raise ValueError('Contrat de manifeste invalide')
    if not re.fullmatch(r'[0-9a-f]{40}',data.get('commit','')):
        raise ValueError('Commit de compilation invalide')
    if expected_commit is not None and data['commit'] != expected_commit:
        raise ValueError('Commit de compilation différent')
    if data.get('working_tree_dirty') is not False:
        raise ValueError('Compilation DEV depuis une source non propre')
    sources=data['source_manifest']
    calculated=hashlib.sha256(json.dumps(sources,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if calculated != data.get('source_manifest_sha256'):
        raise ValueError('Empreinte de manifeste incohérente')
    expected={}
    for key,value in sources.items():
        path=PurePosixPath(key)
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('Chemin de manifeste interdit')
        if path.parts[0]=='app':
            rel=PurePosixPath(*path.parts[1:]);expected[rel.as_posix()]=value
    if not {'identity.py','ui.py','diagnostic_journal.py','assets/thorinux_logo.png'} <= set(expected):
        raise ValueError('Manifeste applicatif incomplet')
    actual={}
    for path in embedded.rglob('*'):
        if path.is_symlink(): raise ValueError(f'Lien embarqué non autorisé : {path}')
        if path.is_dir(): continue
        actual[path.relative_to(embedded).as_posix()]=sha(path)
    actual.pop('build-info.json')
    if actual != expected:
        diff=sorted(name for name in set(actual)|set(expected) if actual.get(name)!=expected.get(name))
        raise ValueError(f'Fichiers applicatifs embarqués différents : {diff}')
    identity=(embedded/'identity.py').read_text(encoding='utf-8')
    if 'VERSION = "0.1.0-dev13"' not in identity or 'CHECKPOINT = "P08.18"' not in identity:
        raise ValueError('Identité DEV13 embarquée incorrecte')
    lines=Path(boot_report).read_text(encoding='utf-8',errors='replace').splitlines()
    entries=[line for line in lines if re.search(r'El Torito boot img\s*:',line)]
    if not any(re.search(r'\bBIOS\b',x) for x in entries) or not any(re.search(r'\b(?:UEFI|EFI)\b',x) for x in entries):
        raise ValueError('Entrées de boot El Torito BIOS/UEFI incomplètes')
    return len(expected),data['commit']


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('embedded',type=Path);parser.add_argument('manifest',type=Path);parser.add_argument('boot_report',type=Path)
    parser.add_argument('--commit');args=parser.parse_args()
    count,commit=verify(args.embedded,args.manifest,args.boot_report,args.commit)
    print(f'VANWA_EMBEDDED_SOURCE_OK={count}')
    print(f'VANWA_EMBEDDED_COMMIT={commit}')
    print('VANWA_EL_TORITO_BIOS_UEFI_OK=1')
