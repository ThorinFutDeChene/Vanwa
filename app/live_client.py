"""Unprivileged GUI transport for the fixed Live worker."""
import json
import subprocess
import threading
from dataclasses import asdict
from hdd_measurements import validate_measurements
from core import live_environment, fixtures
from diagnostic_journal import event as diagnostic_event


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
                if 'diagnostic' in event:
                    packet = event['diagnostic']
                    diagnostic_event(packet['event'], packet['severity'], durable=packet.get('durable', True), **packet['data'])
                    continue
                if 'diagnostic_error' in event:
                    diagnostic_event('hdd.worker.exception', 'WARNING' if result is not None else 'ERROR', exception=event['diagnostic_error'], result_already_received=result is not None)
                    if result is None:
                        raise RuntimeError('Worker HDD: exception interne (voir diagnostic)')
                    continue
                if 'result' in event:
                    diagnostic_event('hdd.worker.result', result=event['result'])
                    result = validate_measurements(event['result'], disk.size)
                else:
                    progress(event['progress'], event['phase'])
        finally:
            done.set()
            watcher.join()
            proc.stdin.close()
        returncode = proc.wait()
        diagnostic_event('hdd.worker.exit', 'WARNING' if returncode or result is None else 'INFO',
                         returncode=returncode, result_received=result is not None)
        if result is None:
            raise RuntimeError('Worker physique interrompu : resultat inconnu')
        if returncode:
            diagnostic_event('hdd.worker.nonzero_exit_after_result', 'WARNING', returncode=returncode)
        return result
