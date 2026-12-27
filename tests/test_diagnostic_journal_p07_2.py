"""P07.2 tests for system-wide telemetry and build provenance."""
import contextlib
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

import diagnostic_journal as diag
from diagnostic_journal import Journal, CURRENT, WIRE
from diagnostic_view import entries


class DiagnosticJournalP072Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.journal = Journal(
            self.root / 'certificat', 'batch-p07-2',
            {'model': 'Test HDD', 'serial': 'SERIAL-001'},
            {'version': 'test', 'build_info': {'available': True}},
        )
        self.current_token = CURRENT.set(self.journal)
        self.addCleanup(CURRENT.reset, self.current_token)
        self.addCleanup(self.journal.close)

    def rows(self):
        path = self.journal.root / self.journal.name
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]

    def test_critical_battery_on_mains_retains_journal(self):
        self.journal.live_power_monitor = True
        snapshot = {'ACAD': {'type': 'Mains', 'online': '1'},
                    'BAT1': {'type': 'Battery', 'capacity': '0', 'status': 'Charging'}}
        with patch.object(diag, 'power_snapshot', return_value=snapshot):
            self.journal.progress(1, 'write')
            self.journal.progress(100, 'read')
        rows = [r for r in self.rows() if r['event'] == 'power.reserve.warning']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['data']['code'], 'LOW_RESERVE_ON_MAINS')
        self.assertEqual(rows[0]['data']['percent'], 0)
        self.assertTrue(self.journal.anomaly)
        snapshot['BAT1']['capacity'] = '80'
        with patch.object(diag, 'power_snapshot', return_value=snapshot):
            self.journal.progress(100, 'read')
        self.assertTrue(any(r['event'] == 'power.reserve.warning_cleared' for r in self.rows()))
        self.assertTrue(self.journal.finish(True))
        self.assertTrue((self.journal.root / self.journal.name).exists())

    def test_simulation_does_not_log_host_battery_risk(self):
        self.journal.record_power_risk({'BAT1': {'type': 'Battery', 'capacity': '0'}})
        self.assertFalse(any(r['event'] == 'power.reserve.warning' for r in self.rows()))

    def test_build_metadata_gate(self):
        self.assertTrue(diag.validate_build_metadata({'build_info': {'available': False}}, live=False))
        with self.assertRaises(OSError):
            diag.validate_build_metadata({'build_info': {'available': False}}, live=True)
        self.assertTrue(diag.validate_build_metadata({'build_info': {'available': True}}, live=True))

    def test_build_manifest_matches_embedded_source(self):
        import hashlib
        source = 'c' * 64
        manifest = {'app/diagnostic_journal.py': source}
        digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        payload = {
            'schema': 1,
            'source_manifest': manifest,
            'source_manifest_sha256': digest,
            'commit': 'a' * 40,
            'branch': 'feature/test',
            'working_tree_dirty': True,
            'working_tree_status_sha256': 'b' * 64,
            'tracked_source_diff_sha256': 'd' * 64,
            'built_at_utc': '2026-12-27T10:00:00+00:00',
        }
        self.assertEqual(diag.validate_build_manifest(payload, {'diagnostic_journal.py': source}), (True, 'OK'))
        self.assertEqual(diag.validate_build_manifest(payload, {'diagnostic_journal.py': 'e' * 64})[1],
                         'RUNTIME_SOURCE_MISMATCH:diagnostic_journal.py')

    def test_kernel_priority_parser(self):
        warning = diag.KernelMonitor.parse('4,12,123456,;ata1: link is slow')
        error = diag.KernelMonitor.parse('3,13,123457,;I/O error')
        debug = diag.KernelMonitor.parse('6,14,123458,;ordinary kernel message')
        self.assertEqual(warning['priority'], 4)
        self.assertEqual(warning['sequence'], 12)
        self.assertEqual(error['priority'], 3)
        self.assertIsNone(debug)
        self.assertIsNone(diag.KernelMonitor.parse('malformed'))

    def test_runtime_snapshot_has_diagnostic_metrics(self):
        snapshot = diag.runtime_snapshot({'path': '/dev/nonexistent-vanwa-test'})
        self.assertIn('loadavg', snapshot)
        self.assertIn('meminfo', snapshot)
        self.assertIn('thermal', snapshot)
        self.assertIn('hwmon_temperatures', snapshot)
        self.assertIn('collection_warnings', snapshot)

    def test_command_argument_redaction(self):
        secret = 'a' * 32
        argv = diag._safe_argv(['hdparm', '--security-set-pass', secret, '/dev/sda'])
        self.assertEqual(argv[2], '[ATA PASSWORD REDACTED]')
        self.assertNotIn(secret, json.dumps(argv))
        self.assertNotIn(secret, diag.clean('password=' + secret))
        self.assertIn('[REDACTED]', diag.clean('token=abc123'))

    def test_build_hashes_remain_verifiable_after_redaction(self):
        commit = 'a' * 40
        digest = 'b' * 64
        result = diag.clean({
            'commit': commit,
            'source_manifest_sha256': digest,
            'source_manifest': {'app/main.py': digest},
        })
        self.assertEqual(result['commit'], commit)
        self.assertEqual(result['source_manifest_sha256'], digest)
        self.assertEqual(result['source_manifest']['app/main.py'], digest)

    def test_subprocess_run_captures_output_and_return_code(self):
        result = subprocess.run(
            [sys.executable, '-c', 'print("vanwa-subprocess-test")'],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.returncode, 0)
        rows = self.rows()
        self.assertTrue(any(row['event'] == 'command.start' for row in rows))
        self.assertTrue(any(row['event'] == 'command.end' and row['data']['returncode'] == 0 for row in rows))
        output = ''.join(row['data']['text'] for row in rows if row['event'] == 'command.output')
        self.assertIn('vanwa-subprocess-test', output)

    def test_direct_popen_is_audited(self):
        proc = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.assertEqual(proc.wait(), 0)
        self.assertTrue(any(row['event'] == 'process.spawn' for row in self.rows()))

    def test_nonzero_command_exit_is_retained_as_warning(self):
        result = subprocess.run(
            [sys.executable, '-c', 'raise SystemExit(7)'],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 7)
        row = next(row for row in self.rows()
                   if row['event'] == 'command.end' and row['data']['returncode'] == 7)
        self.assertEqual(row['severity'], 'WARNING')
        self.assertTrue(self.journal.anomaly)

    def test_python_warning_is_retained(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            warnings.warn('token=abc123', RuntimeWarning)
        self.assertTrue(any(row['event'] == 'python.warning' for row in self.rows()))
        warning = next(row for row in self.rows() if row['event'] == 'python.warning')
        self.assertIn('[REDACTED]', warning['data']['message'])

    def test_logging_warning_is_retained(self):
        logging.getLogger('vanwa.test').warning('non-blocking diagnostic warning')
        row = next(row for row in self.rows() if row['event'] == 'python.logging')
        self.assertEqual(row['severity'], 'WARNING')

    def test_smart_snapshot_nonzero_is_anomaly(self):
        from types import SimpleNamespace
        packets = []
        token = WIRE.set(packets.append)
        try:
            with patch.object(diag.shutil, 'which', return_value='/usr/sbin/smartctl'), \
                 patch('execution_guard.authorize_execution'), \
                 patch('execution_guard.authorize_probe'), \
                 patch.object(diag.subprocess, 'run', return_value=subprocess.CompletedProcess([], 8, '{"smartctl":{}}', 'health warning')):
                self.assertFalse(diag.smart_snapshot(SimpleNamespace(path='/dev/sda', kind='HDD'), 'before'))
        finally:
            WIRE.reset(token)
        self.assertTrue(any(item['event'] == 'smart.snapshot.result' and item['severity'] == 'WARNING' for item in packets))

    def test_smart_unavailable_is_anomaly(self):
        from types import SimpleNamespace
        packets = []
        token = WIRE.set(packets.append)
        try:
            with patch.object(diag.shutil, 'which', return_value=None):
                self.assertFalse(diag.smart_snapshot(SimpleNamespace(path='/dev/sda', kind='HDD'), 'after'))
        finally:
            WIRE.reset(token)
        self.assertEqual(packets[-1]['event'], 'smart.snapshot.unavailable')
        self.assertEqual(packets[-1]['severity'], 'WARNING')

    def test_subsecond_events_are_synced_within_one_second(self):
        calls = []
        self.journal.last_sync = 0
        with patch.object(diag.os, 'fsync', side_effect=lambda fd: calls.append(fd)), \
             patch.object(diag.time, 'monotonic', return_value=2.0):
            self.assertTrue(self.journal.emit('hdd.io.chunk', durable=False, offset=0))
        self.assertTrue(calls)

    def test_uncaught_thread_exception_hook(self):
        errors = []
        def fail():
            raise RuntimeError('thread diagnostic failure')
        thread = __import__('threading').Thread(target=fail, name='vanwa-test-failure')
        # threading.excepthook is process-global and records the exception.
        with contextlib.redirect_stderr(io.StringIO()):
            thread.start()
            thread.join()
        self.assertTrue(any(row['event'] == 'python.thread_exception' for row in self.rows()))

    def test_finish_never_deletes_after_warning(self):
        self.journal.emit('operation.warning', 'WARNING', detail='non-blocking')
        path = self.journal.root / self.journal.name
        self.assertTrue(self.journal.finish(True))
        self.assertTrue(path.exists())

    def test_success_terminal_left_by_power_loss_is_cleaned_on_next_pc(self):
        journal = self.journal
        path = journal.root / journal.name
        journal.emit('intervention.end', 'INFO', retained=False)
        journal.close()
        self.assertTrue(path.exists())
        self.assertEqual(entries(self.root), [])
        self.assertFalse(path.exists())

    def test_warning_journal_is_never_auto_cleaned(self):
        self.journal.emit('nonblocking.warning', 'WARNING')
        path = self.journal.root / self.journal.name
        self.journal.finish(True)
        self.assertEqual(entries(self.root), [path])
        self.assertTrue(path.exists())

    def test_truncated_journal_is_never_auto_cleaned(self):
        path = self.journal.root / self.journal.name
        self.journal.close()
        with path.open('ab') as stream:
            stream.write(b'{"partial":')
        self.assertEqual(entries(self.root), [path])
        self.assertTrue(path.exists())


if __name__ == '__main__':
    unittest.main()
