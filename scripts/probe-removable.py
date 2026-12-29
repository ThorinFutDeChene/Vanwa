#!/usr/bin/env python3
"""USB/SD metadata; optional explicit receive-only exposed-LUN diagnostic."""
import argparse
import json
from dataclasses import asdict
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from core import discover, live_environment
from removable_evidence import collect


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--path',required=True)
    parser.add_argument('--major-minor',required=True)
    parser.add_argument('--serial',required=True,help='Exact inventory serial; Non disponible for missing')
    parser.add_argument("--scsi-lun",action="store_true",help="Explicit USB exposed-LUN receive-only diagnostic; root Live required")
    args=parser.parse_args()
    try:
        if not live_environment():
            raise PermissionError('Vanwa Live required')
        selected=[d for d in discover() if (d.path,d.major_minor,d.serial)==(args.path,args.major_minor,args.serial)]
        if len(selected)!=1:
            raise PermissionError('protected or absent target')
        if args.scsi_lun:
            from usb_lun_probe import collect as collect_lun
            result=collect_lun(selected[0])
        else:
            result=collect(selected[0])
        print(json.dumps(asdict(result),sort_keys=True))
    except (OSError,ValueError,RuntimeError):
        print('REMOVABLE_DISCOVERY_UNVERIFIED=1',file=sys.stderr)
        return 2
    return 0


if __name__=='__main__':
    raise SystemExit(main())
