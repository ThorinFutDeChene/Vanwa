#!/usr/bin/env python3
"""Explicit candidate SAS/SSP read-only diagnostic; no erasure execution."""
import argparse
import json
from dataclasses import asdict
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import discover, live_environment
from sas_probe import collect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--path', required=True)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--major-minor', required=True)
    args = parser.parse_args()
    try:
        if not live_environment():
            raise PermissionError('Vanwa Live required')
        hits = [d for d in discover() if (d.path, d.serial, d.major_minor) == (args.path, args.serial, args.major_minor)]
        if len(hits) != 1:
            raise PermissionError('exact selected SAS target unavailable')
        print(json.dumps(asdict(collect(hits[0])), sort_keys=True))
    except (OSError, RuntimeError, ValueError):
        print('SAS_DISCOVERY_UNVERIFIED=1', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
