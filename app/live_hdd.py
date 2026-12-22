"""Privileged HDD worker; JSON protocol, no shell or arbitrary command."""
import json
import os
import sys
import threading
from dataclasses import asdict
sys.path.insert(0, "/opt/vanwa")
from core import Disk, live_environment
from certificates import validate_destination
from storage_guard import StorageGuard
from hdd_physical import execute_hdd


def main():
    if os.geteuid() != 0 or not live_environment():
        raise PermissionError('Vanwa Live requis')
    request = json.loads(sys.stdin.readline(16384))
    disk = Disk(**request)
    root = '/run/vanwa-data/certificat'
    validate_destination(root)
    guard = StorageGuard.capture(root)
    stop = threading.Event()
    def listen():
        sys.stdin.readline()
        stop.set()
    threading.Thread(target=listen, daemon=True).start()
    def cancelled():
        guard.check()
        return stop.is_set()
    def progress(p, phase):
        print(json.dumps({'progress': p, 'phase': phase}), flush=True)
    result = execute_hdd(disk, progress, cancelled)
    print(json.dumps({'result': asdict(result)}), flush=True)


if __name__ == '__main__':
    main()
