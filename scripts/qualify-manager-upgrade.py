#!/usr/bin/env python3
"""Exercise the exact earlier version's updater with the new combined ZIP.

Linux CI, regular files only: a synthetic volume identity replaces the
hardware detection callback. The legacy updater, archive extraction, readback,
activation, smoke-test and old launcher are otherwise unmodified.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def qualify(legacy_source, previous_version, archive, target_version="0.1.0-dev12"):
    legacy_source = Path(legacy_source).resolve(strict=True)
    archive = Path(archive).resolve(strict=True)
    if os.name != 'posix':
        raise ValueError('Linux qualification required')
    sys.path.insert(0, str(legacy_source / 'app'))
    import identity
    import portable_update as update
    import update_service as service
    assert identity.VERSION == previous_version in ('0.1.0-dev7', '0.1.0-dev8', '0.1.0-dev9', '0.1.0-dev10', '0.1.0-dev11', '0.1.0-dev12')
    version = target_version
    assert service.version_key(version)>service.version_key(previous_version)
    assert archive.name == service.asset_name(version, 'manager')
    digest = service.file_digest(archive)
    url = f'https://github.com/{service.REPO}/releases/download/v{version}/{archive.name}'
    asset = dict(name=archive.name, state='uploaded', size=archive.stat().st_size,
                 digest='sha256:' + digest, browser_download_url=url)
    with tempfile.TemporaryDirectory(prefix='Vanwa migration exacte ') as d:
        parent = Path(d)
        root = parent / 'Clé Vanwa synthétique'
        root.mkdir()
        (root / service.MARKER).touch()
        # The real legacy launcher imports the really installed legacy code.
        shutil.copytree(legacy_source / 'app', root / 'Manager',
                        ignore=shutil.ignore_patterns('__pycache__'))
        for launcher in ('Vanwa-Manager.py', 'Vanwa-Manager-Linux.sh'):
            shutil.copy2(legacy_source / 'packaging' / launcher, root / launcher)
        metadata = {'schema': 1, 'layout': 'native-mbr', 'iso_version': '0.1.0-dev8',
                    'iso_sha256': 'a' * 64, 'iso_bytes': 512,
                    'data_start_sector': 2048, 'capacity_bytes': 4096 * 512}
        (root / service.NATIVE).write_text(json.dumps(metadata), encoding='utf-8')
        for folder in ('certificat', 'configuration', 'diagnostics'):
            (root / folder).mkdir()
            (root / folder / 'keep.bin').write_bytes(('protected:' + folder).encode())
        def snapshot():
            top = [root / service.NATIVE, root / service.MARKER, root / 'Vanwa-Manager.py',
                   root / 'Vanwa-Manager-Linux.sh']
            top += [p for n in ('Manager', 'certificat', 'configuration', 'diagnostics')
                    for p in (root/n).rglob('*') if p.is_file()]
            return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest() for p in top}
        before = snapshot()
        release = {'draft': False, 'prerelease': True, 'tag_name': 'v' + version, 'assets': [asset]}
        installed, available = service.check_updates(root, previous_version, fetch=lambda: [release])
        assert installed == {'manager': previous_version, 'iso': '0.1.0-dev8'}
        assert set(available) == {'manager'}
        candidate = available['manager']
        guard = lambda p: ('fixture', p.stat().st_dev, p.stat().st_ino)
        # Exact artifact read, no download network; still exercises legacy SHA/re-read code.
        path = service.download_asset(candidate, root, guard=guard, opener=lambda _: archive.open('rb'))
        assert service.file_digest(path) == digest
        target = update.activate(candidate, path, root, previous_version, guard=guard)
        assert update.active_payload(root) == target
        assert update._version_from_identity(target/'Manager/identity.py') == version
        env = os.environ.copy()
        env.update(HOME=str(parent), XDG_DOWNLOAD_DIR=str(parent), PIP_NO_INDEX='1',
                   PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1')
        command = [sys.executable, '-B', str(root/'Vanwa-Manager.py')]
        for arg in ('--version', '--qualification'):
            result = subprocess.run(command+[arg], cwd=parent, env=env, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    check=True, timeout=180)
            print(result.stdout, end='')
            expected = version if arg == '--version' else 'VANWA_MANAGER_QUALIFICATION_OK=1'
            assert expected in result.stdout.splitlines()
        assert service.iso_state(root) == '0.1.0-dev8'
        assert snapshot() == before, 'Existing payload and user data were modified'
    print(f'VANWA_MANAGER_MIGRATION_OK={previous_version}->{version}')


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('legacy_source', type=Path)
    args.add_argument('previous_version')
    args.add_argument('archive', type=Path)
    args.add_argument('--target-version', default='0.1.0-dev12')
    a = args.parse_args()
    qualify(a.legacy_source, a.previous_version, a.archive, a.target_version)
