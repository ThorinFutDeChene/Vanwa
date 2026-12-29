#!/usr/bin/env python3
"""Inspect an existing binary capture only; never opens block devices or invokes tools."""
import argparse
import json
import os
import stat
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from tcg_discovery import MAX_RESPONSE, DiscoveryError, decode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', help='existing regular file with binary Level 0 response')
    args = parser.parse_args()
    try:
        # Linux O_PATH pins an inode without opening device I/O, even if a
        # concurrently replaced pathname points at a FIFO or block device.
        pin = os.open(args.capture, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            initial = os.fstat(pin)
            if not stat.S_ISREG(initial.st_mode) or initial.st_size > MAX_RESPONSE:
                raise DiscoveryError('capture must be a bounded regular file')
            fd = os.open(f'/proc/self/fd/{pin}', os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or (before.st_dev, before.st_ino) != (initial.st_dev, initial.st_ino):
                    raise DiscoveryError('capture changed')
                data = stream.read(MAX_RESPONSE + 1)
                after = os.fstat(stream.fileno())
                if len(data) != before.st_size or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                    raise DiscoveryError('capture changed')
        finally:
            os.close(pin)
        print(json.dumps(asdict(decode(data)), sort_keys=True))
    except (OSError, DiscoveryError, AttributeError):
        print('TCG_DISCOVERY_UNVERIFIED=1', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
