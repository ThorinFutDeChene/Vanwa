"""Unprivileged GUI transport for the fixed Live worker."""
import json
import subprocess
import threading
from dataclasses import asdict
from hdd_measurements import validate_measurements
from core import live_environment, fixtures


def execute(disk, progress, cancelled):
    if not live_environment() or disk in fixtures():
        raise PermissionError('Session Live physique obligatoire')
    with subprocess.Popen(
        ['/usr/bin/sudo', '-n', '/usr/bin/python3', '-I', '/opt/vanwa/live_hdd.py'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as proc:
        proc.stdin.write(json.dumps(asdict(disk)) + '\n')
        proc.stdin.flush()
        done = threading.Event()
        def watch():
            while not done.wait(.2):
                if cancelled():
                    try:
                        proc.stdin.write('cancel\n')
                        proc.stdin.flush()
                    except OSError:
                        pass
                    return
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        result = None
        try:
            for line in proc.stdout:
                event = json.loads(line)
                if 'result' in event:
                    result = validate_measurements(event['result'], disk.size)
                else:
                    progress(event['progress'], event['phase'])
        finally:
            done.set()
            watcher.join()
            proc.stdin.close()
        if proc.wait() or result is None:
            raise RuntimeError('Worker physique interrompu : resultat inconnu')
        return result
