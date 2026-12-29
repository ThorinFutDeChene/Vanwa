#!/usr/bin/env python3
"""Read-only candidate ATA discovery; Vanwa Live, explicitly selected SSD only."""
import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from core import discover, live_environment
from tcg_ata_probe import collect


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--path', required=True)
    p.add_argument('--serial', required=True)
    p.add_argument('--major-minor', required=True)
    args = p.parse_args()
    try:
        if not live_environment():
            raise PermissionError('Vanwa Live required')
        hits = [d for d in discover() if (d.path, d.serial, d.major_minor) == (args.path, args.serial, args.major_minor)]
        if len(hits) != 1:
            raise PermissionError('exact target not found')
        print(json.dumps(asdict(collect(hits[0])), sort_keys=True))
    except (OSError, RuntimeError, ValueError):
        print('TCG_ATA_DISCOVERY_UNVERIFIED=1', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
