"""Non-destructive integration tests for HDD chunk telemetry."""
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

import hdd_physical
from diagnostic_journal import WIRE


class HDDDiagnosticIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.packets = []
        self.token = WIRE.set(self.packets.append)
        self.addCleanup(WIRE.reset, self.token)
        self.disk = SimpleNamespace(size=8 * 1024 * 1024, path='/dev/fake', serial='TEST', kind='HDD')

    @contextmanager
    def evidence(self, disk, writable=False):
        yield 99, {'capacity': disk.size, 'logical_sector_size': 512,
                   'visible_sectors': disk.size // 512,
                   'native_sectors': disk.size // 512,
                   'real_sectors': disk.size // 512,
                   'hpa_present': False, 'dco_present': False}

    def run_engine(self, pwrite=None, pread=None):
        with patch.object(hdd_physical.os, 'geteuid', return_value=0), \
             patch.object(hdd_physical, 'inspect_exclusive', side_effect=self.evidence), \
             patch.object(hdd_physical, 'verify_hdd_target'), \
             patch.object(hdd_physical, 'verify_hdd_capacity'), \
             patch.object(hdd_physical.os, 'pwrite', side_effect=pwrite or (lambda fd, data, offset: len(data))), \
             patch.object(hdd_physical.os, 'pread', side_effect=pread or (lambda fd, size, offset: bytes(size))), \
             patch.object(hdd_physical.os, 'fsync'), \
             patch.object(hdd_physical.fcntl, 'ioctl'):
            return hdd_physical.execute_hdd(self.disk, lambda percent, phase: None, lambda: False)

    def test_each_write_and_read_chunk_is_recorded(self):
        result = self.run_engine()
        self.assertEqual(result.state, 'completed')
        chunks = [item for item in self.packets if item['event'] == 'hdd.io.chunk']
        writes = [item for item in chunks if item['data']['phase'] == 'write']
        reads = [item for item in chunks if item['data']['phase'] == 'verify']
        self.assertEqual(len(writes), 2)
        self.assertEqual(len(reads), 2)
        self.assertEqual(writes[-1]['data']['completed_bytes'], self.disk.size)
        self.assertTrue(all(item.get('durable') is False for item in chunks))
        self.assertTrue(any(item['event'] == 'hdd.sync.complete' for item in self.packets))

    def test_write_failure_records_exact_phase_and_progress(self):
        def fail_write(fd, data, offset):
            raise OSError(5, 'simulated I/O failure')
        result = self.run_engine(pwrite=fail_write)
        self.assertEqual(result.state, 'failed')
        failure = next(item for item in self.packets if item['event'] == 'hdd.engine.exception')
        self.assertEqual(failure['severity'], 'ERROR')
        self.assertEqual(failure['data']['phase'], 'write')
        self.assertEqual(failure['data']['written'], 0)
        self.assertEqual(failure['data']['exception'][0]['errno'], 5)

    def test_verification_mismatch_records_offset_without_data(self):
        def mismatch(fd, size, offset):
            return b'X' + bytes(size - 1)
        result = self.run_engine(pread=mismatch)
        self.assertEqual(result.state, 'failed')
        mismatch_event = next(item for item in self.packets if item['event'] == 'hdd.verification.mismatch')
        self.assertEqual(mismatch_event['data']['offset'], 0)
        self.assertNotIn('content', mismatch_event['data'])


if __name__ == '__main__':
    unittest.main()
