#!/usr/bin/env python3
"""Write reproducible source/build identity metadata for the Vanwa Live ISO."""
import argparse
import datetime as dt
import hashlib
import json
import subprocess
from pathlib import Path


def git(root, *args):
    return subprocess.run(
        ['git', '-C', str(root), '-c', f'safe.directory={root}', *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace',
    ).stdout


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(root):
    result = {}
    for folder in ('app', 'scripts', 'packaging'):
        base = root / folder
        for path in sorted(base.rglob('*')):
            if not path.is_file() or '__pycache__' in path.parts or path.suffix in ('.pyc', '.pyo'):
                continue
            relative = path.relative_to(root).as_posix()
            result[relative] = digest(path.read_bytes())
    for name in ('README.md', 'CHANGELOG.md', 'requirements-test.txt', 'LICENSE', 'NOTICE'):
        path = root / name
        if path.is_file():
            result[name] = digest(path.read_bytes())
    return result


def write(root, destination):
    root = Path(root).resolve(strict=True)
    destination = Path(destination).resolve()
    status = git(root, 'status', '--porcelain=v1', '--untracked-files=all')
    diff = git(root, 'diff', '--binary', 'HEAD').encode()
    sources = manifest(root)
    payload = {
        'schema': 1,
        'repository': 'ThorinFutDeChene/Vanwa',
        'branch': git(root, 'branch', '--show-current').strip(),
        'commit': git(root, 'rev-parse', 'HEAD').strip(),
        'built_at_utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='microseconds'),
        'working_tree_dirty': bool(status),
        'working_tree_status_sha256': digest(status.encode()),
        'tracked_source_diff_sha256': digest(diff),
        'source_manifest_sha256': digest(json.dumps(sources, sort_keys=True, separators=(',', ':')).encode()),
        'source_manifest': sources,
    }
    encoded = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('xb') as stream:
        stream.write(encoded)
        stream.flush()
        import os
        os.fsync(stream.fileno())
    os.chmod(destination, 0o600)
    return payload


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = write(args.repository, args.output)
    print('VANWA_BUILD_COMMIT=' + result['commit'])
    print('VANWA_BUILD_BRANCH=' + result['branch'])
    print('VANWA_BUILD_DIRTY=' + str(result['working_tree_dirty']).lower())
    print('VANWA_BUILD_MANIFEST_SHA256=' + result['source_manifest_sha256'])
