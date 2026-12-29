#!/usr/bin/env python3
"""Read only kernel MMC/UFS metadata for an exact live inventory target."""
import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import discover, live_environment
from embedded_evidence import collect


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--path',required=True)
    parser.add_argument('--major-minor',required=True)
    parser.add_argument('--serial',required=True)
    args=parser.parse_args()
    try:
        if not live_environment():
            raise PermissionError('Vanwa Live required')
        targets=[d for d in discover() if (d.path,d.major_minor,d.serial)==(args.path,args.major_minor,args.serial)]
        if len(targets)!=1:
            raise PermissionError('target absent or protected')
        print(json.dumps(asdict(collect(targets[0])),sort_keys=True))
    except (OSError,ValueError,RuntimeError):
        print('EMBEDDED_DISCOVERY_UNVERIFIED=1',file=sys.stderr)
        return 2
    return 0


if __name__=='__main__':
    raise SystemExit(main())
