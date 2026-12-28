"""Persistent, append-only intervention diagnostics (Linux writer)."""
import atexit
import contextvars
import dataclasses
import datetime as dt
import errno
import hashlib
import json
import logging
import os
import platform
import re
import select
import shutil
import stat
import subprocess
import sys
import threading
import warnings
import time
import traceback
import uuid
from pathlib import Path

from document_storage import open_directory_chain, verify_directory_identity
from storage_guard import mount_id

SCHEMA = 1
CURRENT = contextvars.ContextVar('vanwa_diagnostic', default=None)
WIRE = contextvars.ContextVar('vanwa_diagnostic_wire', default=None)
TRACE_DEPTH = contextvars.ContextVar('vanwa_diagnostic_trace_depth', default=0)
BUILD_INFO = Path(__file__).with_name('build-info.json')
# Never serialize arbitrary object repr, locals, credentials or command arguments.
SECRET = re.compile(r'(?i)\b[0-9a-f]{32,64}\b')
SECRET_TEXT = re.compile(r'(?i)\b(password|passwd|token|secret|authorization|api[_-]?key|access[_-]?key|credential)\s*[:=]\s*([^\s,;]+)')
PRIVATE_KEYS = {'password', 'passwd', 'secret', 'token', 'confirmation_token',
                'authorization', 'client', 'technician', 'email', 'payload',
                'private_key', 'api_key', 'access_key', 'credential', 'cookie', 'session'}
_ACTIVE = set()
_ACTIVE_LOCK = threading.RLock()
_HOOKS_INSTALLED = False
_ORIGINAL_RUN = None
_ORIGINAL_SHOWWARNING = None
_ORIGINAL_EXCEPTHOOK = None
_ORIGINAL_THREAD_EXCEPTHOOK = None
_LOGGING_HANDLER = None


def clean(value, key=None):
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    if isinstance(value, dict):
        result = {}
        for name, item in value.items():
            label = str(name)
            lower = label.lower()
            if lower in PRIVATE_KEYS:
                result[label] = '[REDACTED]'
            elif lower in ('source_sha256', 'source_manifest') and isinstance(item, dict):
                result[label] = {
                    str(path): digest for path, digest in item.items()
                    if isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest)
                }
            elif (lower.endswith('_sha256') and isinstance(item, str)
                  and re.fullmatch(r'[0-9a-f]{64}', item)):
                result[label] = item
            elif lower == 'commit' and isinstance(item, str) and re.fullmatch(r'[0-9a-f]{40,64}', item):
                result[label] = item
            else:
                result[label] = clean(item, label)
        return result
    if isinstance(value, (tuple, list)):
        return [clean(item, key) for item in value]
    if isinstance(value, (str, Path)):
        text = str(value)
        text = SECRET_TEXT.sub(lambda match: match.group(1) + '=[REDACTED]', text)
        if key and (key.lower().endswith('_sha256') or key.lower() == 'commit'):
            if re.fullmatch(r'[0-9a-f]{40,64}', text):
                return text
        return SECRET.sub(lambda match: match.group() if re.search(r'(?:VANWA|TDE)-\d{8}-$', text[:match.start()]) else '[HEX-REDACTED]', text)
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        import math
        return value if math.isfinite(value) else str(value)
    return {'type': type(value).__name__}


def exception_data(exc, include_message=True):
    # Full stack and exception chain, no source lines or local variables.
    chain = []
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        chain.append({'type': type(exc).__name__, 'module': type(exc).__module__,
                      'message': ('[MESSAGE OMITTED]' if not include_message or type(exc).__name__ in ('CalledProcessError', 'TimeoutExpired') else clean(str(exc))),
                      'errno': getattr(exc, 'errno', None), 'strerror': clean(getattr(exc, 'strerror', None)),
                      'returncode': getattr(exc, 'returncode', None),
                      'filename': clean(getattr(exc, 'filename', None)) if include_message else None,
                      'filename2': clean(getattr(exc, 'filename2', None)) if include_message else None,
                      'frames': [{'file': f.filename, 'line': f.lineno, 'function': f.name,
                                  'source': clean(f.line) if f.line else None}
                                 for f in traceback.extract_tb(exc.__traceback__)]})
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return chain


def source_manifest():
    root = Path(__file__).parent
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.glob('*.py')) if p.is_file()}


def hardware_snapshot():
    values = {}
    unavailable = []
    collection_warnings = []
    base = Path('/sys/class/dmi/id')
    from host_identity import read_live_snapshot
    snapshot = read_live_snapshot()
    fallback = snapshot.get('values', {})
    restricted_unavailable = snapshot.get('unavailable', {})
    privileged_fields = []
    for key in ('sys_vendor','product_name','product_version','product_serial','product_uuid','bios_vendor','bios_version','bios_date','board_name'):
        try:
            values[key] = (base/key).read_text().strip()
        except FileNotFoundError:
            unavailable.append({'source': 'dmi', 'field': key, 'reason': 'NOT_EXPOSED'})
        except OSError as exc:
            if isinstance(exc, PermissionError) and key in fallback:
                values[key] = fallback[key]
                privileged_fields.append(key)
            elif isinstance(exc, PermissionError) and restricted_unavailable.get(key) in ('NOT_EXPOSED', 'INVALID_OR_EMPTY'):
                unavailable.append({'source': 'dmi', 'field': key, 'reason': restricted_unavailable[key]})
            else:
                collection_warnings.append({'source': 'dmi', 'field': key, 'exception': exception_data(exc)})
    values['dmi_from_live_snapshot'] = privileged_fields
    values['boot_mode'] = 'UEFI' if Path('/sys/firmware/efi').is_dir() else 'BIOS/unknown'
    try:
        cpu = Path('/proc/cpuinfo').read_text(errors='replace')
        values['cpu_model'] = next((line.split(':',1)[1].strip() for line in cpu.splitlines() if line.startswith('model name') and ':' in line),None)
        values['logical_cpus'] = os.cpu_count()
    except OSError as exc:
        collection_warnings.append({'source': 'cpuinfo', 'exception': exception_data(exc)})
    block = {}
    try:
        devices = sorted(Path('/sys/class/block').glob('*'))
    except OSError as exc:
        devices = []
        collection_warnings.append({'source': 'sysfs.block_inventory', 'exception': exception_data(exc)})
    for dev in devices:
        item = {}
        missing = []
        try:
            item['sysfs_path'] = str(dev.resolve(strict=True))
        except OSError as exc:
            collection_warnings.append({'source': 'sysfs.block_device', 'device': dev.name,
                                        'field': 'sysfs_path', 'exception': exception_data(exc)})
        for field in ('dev','size','ro','removable','queue/logical_block_size','queue/physical_block_size','queue/rotational','device/model','device/rev','device/serial'):
            try:
                item[field] = (dev/field).read_text().strip()
            except FileNotFoundError:
                missing.append(field)
            except OSError as exc:
                collection_warnings.append({'source': 'sysfs.block_device', 'device': dev.name,
                                            'field': field, 'exception': exception_data(exc)})
        if missing:
            item['unavailable_fields'] = missing
        block[dev.name] = item
    values['block_devices'] = block
    values['unavailable_fields'] = unavailable

    thermal = {}
    try:
        zones = sorted(Path('/sys/class/thermal').glob('thermal_zone*'))
    except OSError as exc:
        zones = []
        collection_warnings.append({'source': 'thermal.inventory', 'exception': exception_data(exc)})
    for zone in zones:
        item = {}
        for field in ('type', 'temp', 'mode', 'policy'):
            try:
                item[field] = (zone / field).read_text().strip()
            except FileNotFoundError:
                pass
            except OSError as exc:
                collection_warnings.append({'source': 'thermal', 'device': zone.name,
                                            'field': field, 'exception': exception_data(exc)})
        thermal[zone.name] = item
    values['thermal_zones'] = thermal

    sensors = {}
    try:
        hwmons = sorted(Path('/sys/class/hwmon').glob('hwmon*'))
    except OSError as exc:
        hwmons = []
        collection_warnings.append({'source': 'hwmon.inventory', 'exception': exception_data(exc)})
    for sensor in hwmons:
        item = {}
        try:
            item['name'] = (sensor / 'name').read_text().strip()
        except FileNotFoundError:
            item['name'] = 'NOT_EXPOSED'
        except OSError as exc:
            collection_warnings.append({'source': 'hwmon', 'device': sensor.name,
                                        'field': 'name', 'exception': exception_data(exc)})
        sensors[sensor.name] = item
    values['hwmon_sensors'] = sensors
    values['collection_warnings'] = collection_warnings
    return values

def validate_build_manifest(parsed, runtime_sources):
    if not isinstance(parsed, dict) or parsed.get('schema') != 1:
        return False, 'INVALID_BUILD_INFO_SCHEMA'
    manifest = parsed.get('source_manifest')
    if not isinstance(manifest, dict) or not manifest:
        return False, 'SOURCE_MANIFEST_MISSING'
    if any(not isinstance(name, str) or not isinstance(value, str)
           or not re.fullmatch(r'[0-9a-f]{64}', value)
           for name, value in manifest.items()):
        return False, 'SOURCE_MANIFEST_INVALID'
    expected_digest = parsed.get('source_manifest_sha256')
    actual_digest = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()
    ).hexdigest()
    if expected_digest != actual_digest:
        return False, 'SOURCE_MANIFEST_DIGEST_MISMATCH'
    if not isinstance(runtime_sources, dict) or not runtime_sources:
        return False, 'RUNTIME_SOURCE_MANIFEST_UNAVAILABLE'
    for name, digest in runtime_sources.items():
        expected = manifest.get(name) or manifest.get('app/' + name)
        if expected != digest:
            return False, 'RUNTIME_SOURCE_MISMATCH:' + str(name)
    if not isinstance(parsed.get('commit'), str) or not re.fullmatch(r'[0-9a-f]{40}', parsed['commit']):
        return False, 'BUILD_COMMIT_INVALID'
    if not isinstance(parsed.get('branch'), str):
        return False, 'BUILD_BRANCH_INVALID'
    if type(parsed.get('working_tree_dirty')) is not bool:
        return False, 'BUILD_TREE_STATE_INVALID'
    for key in ('working_tree_status_sha256', 'tracked_source_diff_sha256'):
        if not isinstance(parsed.get(key), str) or not re.fullmatch(r'[0-9a-f]{64}', parsed[key]):
            return False, 'BUILD_HASH_INVALID:' + key
    if not isinstance(parsed.get('built_at_utc'), str):
        return False, 'BUILD_TIMESTAMP_INVALID'
    return True, 'OK'


def validate_build_metadata(metadata, live=False):
    if live and not isinstance(metadata, dict):
        raise OSError('Métadonnées de compilation invalides')
    if live and not metadata.get('build_info', {}).get('available'):
        raise OSError('Métadonnées de compilation absentes ou invalides')
    return True


def environment(live=False):
    from identity import VERSION, CHECKPOINT
    build_info = {'available': False}
    collection_warnings = []
    try:
        sources = source_manifest()
    except OSError as exc:
        sources = {}
        collection_warnings.append({'source': 'source_manifest', 'exception': exception_data(exc)})
    try:
        parsed = json.loads(BUILD_INFO.read_text(encoding='utf-8'))
        valid, reason = validate_build_manifest(parsed, sources)
        if valid:
            build_info = {'available': True, 'data': clean(parsed)}
        else:
            build_info = {'available': False, 'reason': reason}
            collection_warnings.append({'source': 'build_info', 'reason': reason})
    except (OSError, ValueError, TypeError) as exc:
        build_info = {'available': False, 'reason': type(exc).__name__}
        if live:
            collection_warnings.append({'source': 'build_info', 'exception': exception_data(exc)})
    hardware = hardware_snapshot()
    collection_warnings.extend(hardware.get('collection_warnings', []))
    data = {'version': VERSION, 'checkpoint': CHECKPOINT, 'build_info': build_info, 'python': platform.python_version(),
            'kernel': platform.release(), 'architecture': platform.machine(),
            'system': platform.system(), 'uid': os.getuid(), 'cwd': os.getcwd(),
            'source_sha256': sources, 'hardware': hardware}
    for key, path in {'os_release': '/etc/os-release', 'mountinfo': '/proc/self/mountinfo',
                      'meminfo': '/proc/meminfo', 'boot_id': '/proc/sys/kernel/random/boot_id'}.items():
        try:
            raw = Path(path).read_text(errors='replace')
            data[key] = raw.splitlines() if key == 'mountinfo' else raw
        except OSError as exc:
            data[key] = {'unavailable': exception_data(exc)}
            collection_warnings.append({'source': key, 'exception': exception_data(exc)})
    data['collection_warnings'] = collection_warnings
    return data



def runtime_snapshot(disk=None):
    result = {}
    warnings_list = []
    for key, path in (('loadavg', '/proc/loadavg'), ('meminfo', '/proc/meminfo'),
                      ('pressure_cpu', '/proc/pressure/cpu'),
                      ('pressure_memory', '/proc/pressure/memory'),
                      ('pressure_io', '/proc/pressure/io')):
        try:
            raw = Path(path).read_text(errors='replace')
            if key == 'meminfo':
                wanted = ('MemAvailable', 'MemFree', 'Buffers', 'Cached',
                          'SwapFree', 'Dirty', 'Writeback')
                result[key] = {line.split(':', 1)[0]: line.split(':', 1)[1].strip()
                               for line in raw.splitlines()
                               if line.split(':', 1)[0] in wanted and ':' in line}
            else:
                result[key] = raw.splitlines()[:4] if key.startswith('pressure_') else raw.strip()
        except FileNotFoundError:
            result[key] = {'available': False}
        except OSError as exc:
            warnings_list.append({'source': key, 'exception': exception_data(exc)})

    path = disk.get('path') if isinstance(disk, dict) else None
    if isinstance(path, str) and path.startswith('/dev/'):
        name = Path(path).name
        try:
            raw = (Path('/sys/class/block') / name / 'stat').read_text().split()
            if len(raw) >= 11:
                fields = ('reads_completed', 'reads_merged', 'sectors_read', 'read_ms',
                          'writes_completed', 'writes_merged', 'sectors_written', 'write_ms',
                          'in_flight', 'io_ms', 'weighted_io_ms')
                result['target_block_io'] = dict(zip(fields, map(int, raw[:11])))
            else:
                result['target_block_io'] = {'available': False, 'reason': 'SHORT_STAT'}
        except FileNotFoundError:
            result['target_block_io'] = {'available': False, 'reason': 'NOT_EXPOSED'}
        except (OSError, ValueError) as exc:
            warnings_list.append({'source': 'target_block_io', 'device': name,
                                  'exception': exception_data(exc)})

    temperatures = {}
    try:
        zones = sorted(Path('/sys/class/thermal').glob('thermal_zone*'))
    except OSError as exc:
        zones = []
        warnings_list.append({'source': 'thermal.runtime_inventory', 'exception': exception_data(exc)})
    for zone in zones:
        try:
            kind = (zone / 'type').read_text().strip()
            value = (zone / 'temp').read_text().strip()
            millidegrees = int(value)
            temperatures[zone.name] = {'type': kind, 'millidegrees_celsius': millidegrees,
                                       'degrees_celsius': millidegrees / 1000.0}
        except FileNotFoundError:
            continue
        except OSError as exc:
            warnings_list.append({'source': 'thermal.runtime', 'device': zone.name,
                                  'exception': exception_data(exc)})
    result['thermal'] = temperatures
    hwmon_values = {}
    hwmon_unavailable = []
    hwmon_readable = []
    try:
        hwmons = sorted(Path('/sys/class/hwmon').glob('hwmon*'))
    except OSError as exc:
        hwmons = []
        warnings_list.append({'source': 'hwmon.runtime_inventory', 'exception': exception_data(exc)})
    for sensor in hwmons:
        values = {}
        for input_path in sorted(sensor.glob('temp*_input')):
            stem = input_path.name[:-6]
            try:
                millidegrees = int(input_path.read_text().strip())
            except FileNotFoundError:
                continue
            except OSError as exc:
                # Kernel drivers may expose optional channels that cannot be sampled.
                # Preserve the specific errno and field without inventing a value.
                if exc.errno in (errno.EINVAL, errno.ENODATA):
                    hwmon_unavailable.append({'source': 'hwmon.runtime', 'device': sensor.name,
                                              'field': input_path.name, 'reason': 'CHANNEL_UNAVAILABLE',
                                              'errno': exc.errno})
                else:
                    warnings_list.append({'source': 'hwmon.runtime', 'device': sensor.name,
                                          'field': input_path.name, 'exception': exception_data(exc)})
                continue
            except ValueError as exc:
                warnings_list.append({'source': 'hwmon.runtime', 'device': sensor.name,
                                      'field': input_path.name, 'exception': exception_data(exc)})
                continue
            label_path = sensor / (stem + '_label')
            try:
                label = label_path.read_text().strip() or stem
            except FileNotFoundError:
                label = stem
            except OSError as exc:
                label = stem
                warnings_list.append({'source': 'hwmon.runtime', 'device': sensor.name,
                                      'field': label_path.name, 'exception': exception_data(exc)})
            # Preserve a readable value even if label discovery had a problem.
            values[label] = {'millidegrees_celsius': millidegrees,
                             'degrees_celsius': millidegrees / 1000.0}
            hwmon_readable.append((sensor.name, input_path.name))
        if values:
            hwmon_values[sensor.name] = values
    result['hwmon_temperatures'] = hwmon_values
    result['hwmon_unavailable'] = hwmon_unavailable
    result['hwmon_readable'] = hwmon_readable
    result['collection_warnings'] = warnings_list
    return result


def power_snapshot():
    result = {}
    collection_warnings = []
    try:
        supplies = sorted(Path('/sys/class/power_supply').glob('*'))
    except OSError as exc:
        supplies = []
        collection_warnings.append({'source': 'power_supply.inventory', 'exception': exception_data(exc)})
    for source in supplies:
        fields = {}
        unavailable = []
        for name in ('type', 'online', 'status', 'capacity', 'capacity_level', 'health',
                     'energy_now', 'energy_full', 'energy_full_design', 'charge_now',
                     'charge_full', 'charge_full_design', 'power_now', 'current_now',
                     'voltage_now', 'voltage_min_design', 'voltage_max_design',
                     'manufacturer', 'model_name', 'serial_number', 'technology',
                     'cycle_count', 'temp', 'scope', 'present'):
            try:
                fields[name] = (source / name).read_text().strip()
            except FileNotFoundError:
                unavailable.append(name)
            except OSError as exc:
                collection_warnings.append({'source': 'power_supply', 'device': source.name,
                                            'field': name, 'exception': exception_data(exc)})
        if unavailable:
            fields['unavailable_fields'] = unavailable
        result[source.name] = fields
    result['_collection_warnings'] = collection_warnings
    return result


def open_root(output, live=False):
    output = Path(output).absolute()
    base = output.parent
    live = live or output in (Path('/run/vanwa-data/certificat'), Path('/run/thorinux-data/certificat'))
    if live:
        if output not in (Path('/run/vanwa-data/certificat'), Path('/run/thorinux-data/certificat')):
            raise OSError('Diagnostic Live: destination USB inattendue')
        if not os.path.ismount(base) or not any((base / x).is_file() for x in ('.vanwa-recette', '.thorinux-recette')):
            raise OSError('Diagnostic Live: partition USB absente')
    parent = open_directory_chain(base, create=not live)
    try:
        if live:
            verify_directory_identity(base, parent)
            above = open_directory_chain(base.parent)
            try:
                if mount_id(parent) == mount_id(above) or not os.path.ismount(base):
                    raise OSError('Diagnostic Live: montage USB perdu')
            finally:
                os.close(above)
            if not any((base / name).is_file() and not (base / name).is_symlink() for name in ('.vanwa-recette', '.thorinux-recette')):
                raise OSError('Diagnostic Live: marqueur USB absent')
        root = base / 'diagnostics'
        try:
            os.mkdir('diagnostics', mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
        fd = open_directory_chain(root)
        try:
            if mount_id(fd) != mount_id(parent):
                raise OSError('Montage diagnostic distinct de la destination')
            verify_directory_identity(base, parent)
            verify_directory_identity(root, fd)
            os.fsync(parent)
            return root, fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(parent)


class Journal:
    def __init__(self, output, intervention, disk, metadata, live=False):
        self.root, self.dirfd = open_root(output, live)
        self.mount = mount_id(self.dirfd)
        self.name = f'VANWA-DIAG-{uuid.uuid4()}.jsonl'
        self.intervention = intervention
        self.disk = clean(disk)
        self.seq = 0
        self.anomaly = False
        self.broken = False
        self.last_error = ''
        self.lock = threading.RLock()
        self.start = time.monotonic_ns()
        self.last_progress = None
        self.last_sample = 0
        self.last_sync = time.monotonic()
        self.reported_warnings = set()
        self.observed_hwmon_unavailable = set()
        self.observed_hwmon_readable = set()
        self.live_power_monitor = bool(live)
        self.last_power_risk = None
        self.fd = None
        try:
            self.fd = os.open(self.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                              0o600, dir_fd=self.dirfd)
            self.identity = os.fstat(self.fd)
            initial_power = power_snapshot()
            initial_runtime = runtime_snapshot(self.disk)
            if not self.emit('intervention.start', environment=metadata, disk=self.disk,
                             output=str(Path(output).absolute()), power=initial_power,
                             runtime=initial_runtime):
                raise OSError(self.last_error)
            os.fsync(self.dirfd)
            self.record_collection_warnings('environment', metadata.get('collection_warnings', []))
            self.record_collection_warnings('power', initial_power.get('_collection_warnings', []))
            self.record_power_risk(initial_power)
            self.record_collection_warnings('runtime', initial_runtime.get('collection_warnings', []))
            self.record_hwmon_availability(initial_runtime)
            if live:
                try:
                    validate_build_metadata(metadata, live=True)
                except OSError:
                    self.emit('build.metadata.unavailable', 'ERROR',
                              reason=metadata.get('build_info', {}).get('reason', 'MISSING'))
                    raise
            with _ACTIVE_LOCK:
                _ACTIVE.add(self)
            install_hooks()
        except BaseException:
            self.close()
            raise

    def check_identity(self):
        verify_directory_identity(self.root, self.dirfd)
        current = open_directory_chain(self.root)
        try:
            if mount_id(current) != self.mount:
                raise OSError('Montage du journal modifie')
        finally:
            os.close(current)

    def emit(self, event, severity='INFO', *, durable=True, **data):
        with self.lock:
            if severity in ('WARNING', 'ERROR', 'CRITICAL'):
                self.anomaly = True
            if self.broken or self.fd is None:
                return False
            try:
                self.check_identity()
                self.seq += 1
                row = {'schema': SCHEMA, 'intervention_id': self.intervention,
                       'journal_id': self.name, 'sequence': self.seq,
                       'utc': dt.datetime.now(dt.timezone.utc).isoformat(timespec='microseconds'),
                       'elapsed_ns': time.monotonic_ns()-self.start,
                       'event': event, 'severity': severity, 'data': clean(data)}
                buf = memoryview((json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':'))+'\n').encode())
                while buf:
                    n = os.write(self.fd, buf)
                    if n <= 0:
                        raise OSError('Ecriture diagnostic incomplete')
                    buf = buf[n:]
                now_mono = time.monotonic()
                if durable or now_mono - self.last_sync >= 1.0:
                    os.fsync(self.fd)
                    self.last_sync = now_mono
                return True
            except (OSError, ValueError, TypeError) as exc:
                self.broken = self.anomaly = True
                self.last_error = f'{type(exc).__name__}: {exc}'
                return False

    def record_collection_warnings(self, source, warnings_list):
        for item in warnings_list or ():
            key = hashlib.sha256(json.dumps(clean(item), sort_keys=True).encode()).hexdigest()
            if key in self.reported_warnings:
                continue
            self.reported_warnings.add(key)
            self.emit(source + '.collection_warning', 'WARNING', detail=item)

    def record_hwmon_availability(self, snapshot):
        # Known optional channels that cannot be sampled at boot are informational.
        # If a channel was readable in this intervention and stops responding,
        # retain the journal even if all erase phases eventually succeed.
        readable = {tuple(key) for key in snapshot.get('hwmon_readable', [])}
        self.observed_hwmon_unavailable.difference_update(readable)
        self.observed_hwmon_readable.update(readable)
        unavailable = {(item['device'], item['field']): item
                       for item in snapshot.get('hwmon_unavailable', [])}
        for key in self.observed_hwmon_readable - readable - set(unavailable):
            unavailable[key] = {'source': 'hwmon.runtime', 'device': key[0],
                                'field': key[1], 'reason': 'CHANNEL_DISAPPEARED'}
        for key, item in unavailable.items():
            if key in self.observed_hwmon_unavailable:
                continue
            self.observed_hwmon_unavailable.add(key)
            severity = 'WARNING' if key in self.observed_hwmon_readable else 'INFO'
            self.emit('runtime.hwmon.unavailable', severity, detail=item)

    def record_power_risk(self, snapshot):
        if not self.live_power_monitor:
            return
        from live_comfort import battery_display
        reading = battery_display(snapshot)
        code = reading.warning_code
        # Log each transition, not every second; the raw readings are already
        # included in engine.progress. This warning survives clean completion.
        if code != self.last_power_risk:
            previous = self.last_power_risk
            self.last_power_risk = code
            if code:
                self.emit('power.reserve.warning', 'WARNING', code=code,
                          percent=reading.percent, message=reading.text)
            elif previous:
                self.emit('power.reserve.warning_cleared', previous_code=previous,
                          percent=reading.percent, message=reading.text)

    def progress(self, percent, phase):
        now = time.monotonic()
        if phase != self.last_progress or now-self.last_sample >= 1 or percent == 100:
            self.last_progress, self.last_sample = phase, now
            power = power_snapshot()
            runtime = runtime_snapshot(self.disk)
            self.record_collection_warnings('power', power.get('_collection_warnings', []))
            self.record_power_risk(power)
            self.record_collection_warnings('runtime', runtime.get('collection_warnings', []))
            self.record_hwmon_availability(runtime)
            self.emit('engine.progress', durable=False, percent=percent, phase=phase,
                      power=power, runtime=runtime)

    def flush(self):
        with self.lock:
            if self.fd is not None and not self.broken:
                try:
                    self.check_identity()
                    os.fsync(self.fd)
                    self.last_sync = time.monotonic()
                    return True
                except OSError as exc:
                    self.broken = self.anomaly = True
                    self.last_error = f'{type(exc).__name__}: {exc}'
            return False

    def finish(self, success, **data):
        with self.lock:
            keep = not success or self.anomaly or self.broken
            self.emit('intervention.end', retained=keep, success=bool(success), **data)
            if not keep and not self.broken:
                try:
                    self.check_identity()
                    current = os.stat(self.name, dir_fd=self.dirfd, follow_symlinks=False)
                    if (current.st_dev, current.st_ino) != (self.identity.st_dev, self.identity.st_ino) or not stat.S_ISREG(current.st_mode):
                        raise OSError('Identite du journal modifiee')
                    os.unlink(self.name, dir_fd=self.dirfd)
                    os.fsync(self.dirfd)
                except OSError as exc:
                    self.broken = self.anomaly = True
                    self.last_error = str(exc)
                    self.emit('journal.cleanup.error', 'ERROR', exception=exception_data(exc))
            self.close()
            return not self.broken

    def close(self):
        with _ACTIVE_LOCK:
            _ACTIVE.discard(self)
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.dirfd is not None:
            os.close(self.dirfd)
            self.dirfd = None



def _targets():
    current = CURRENT.get()
    if current is not None:
        return (current,)
    with _ACTIVE_LOCK:
        return tuple(_ACTIVE)


def event(name, severity='INFO', *, durable=True, **data):
    sink = WIRE.get()
    if sink is not None:
        try:
            sink({'event': name, 'severity': severity, 'data': clean(data), 'durable': durable})
        except Exception:
            pass
        return
    for journal in _targets():
        journal.emit(name, severity, durable=durable, **data)


def failure(name, exc):
    event(name, 'ERROR', exception=exception_data(exc))


def progress(percent, phase):
    journal = CURRENT.get()
    if journal is not None:
        journal.progress(percent, phase)


class WarningHandler(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING and _targets():
            event('python.logging', 'ERROR' if record.levelno >= logging.ERROR else 'WARNING',
                  logger=record.name, message=record.getMessage(), file=record.pathname,
                  line=record.lineno, function=record.funcName,
                  exception=exception_data(record.exc_info[1]) if record.exc_info and record.exc_info[1] else None)


def _safe_argv(argv):
    if isinstance(argv, (str, bytes)):
        return clean(argv)
    try:
        values = [str(x) for x in argv]
    except TypeError:
        return '[UNSERIALIZABLE ARGV]'
    result = []
    redact_next = None
    secret_flags = ('--security-set-pass', '--security-erase', '--security-erase-enhanced', '--password', '--passwd', '--token',
                    '--secret', '--authorization', '--passphrase', '--api-key',
                    '--access-key', '--credential')
    for value in values:
        if redact_next is not None:
            result.append(redact_next)
            redact_next = None
            continue
        lower = value.lower()
        matched = next((flag for flag in secret_flags if lower == flag or lower.startswith(flag + '=')), None)
        if matched:
            if '=' in value:
                result.append(value.split('=', 1)[0] + '=[REDACTED]')
            else:
                result.append(value)
                redact_next = '[ATA PASSWORD REDACTED]' if lower.startswith('--security-') else '[REDACTED]'
        else:
            result.append(clean(value))
    return result


def _emit_packet(sink, name, severity, data):
    packet = {'event': name, 'severity': severity, 'data': clean(data)}
    try:
        if sink is not None:
            sink(packet)
        else:
            event(name, severity, **data)
    except Exception:
        # Diagnostics must never alter an operation already in progress.
        pass


def wire(name, severity='INFO', *, durable=True, **data):
    sink = WIRE.get()
    packet = {'event': name, 'severity': severity, 'data': clean(data), 'durable': durable}
    if sink is None:
        event(name, severity, durable=durable, **data)
        return
    try:
        sink(packet)
    except (OSError, ValueError, TypeError):
        pass


def trace_command(runner, argv, *args, **kwargs):
    """Record a fixed command boundary, its full output and exact exit status."""
    if WIRE.get() is None and not _targets():
        return runner(argv, *args, **kwargs)
    argv_log = _safe_argv(argv)
    sensitive = isinstance(argv_log, list) and any(
        item.startswith('--security-') or item in ('--password', '--passwd', '--token', '--secret')
        for item in argv_log
    )
    command_id = str(uuid.uuid4())
    start = time.monotonic_ns()
    wire('command.start', command_id=command_id, argv=argv_log, timeout=kwargs.get('timeout'))

    def output(label, value):
        if value is None:
            return
        if sensitive:
            wire('command.output.omitted', command_id=command_id, stream=label, reason='SENSITIVE_ARGUMENT')
            return
        if isinstance(value, bytes):
            value = value.decode('utf-8', errors='replace')
        if not isinstance(value, str):
            return
        value = clean(value)
        for offset in range(0, len(value), 4096):
            wire('command.output', durable=False, command_id=command_id, stream=label, offset=offset,
                 text=value[offset:offset+4096])

    depth = TRACE_DEPTH.set(TRACE_DEPTH.get() + 1)
    try:
        result = runner(argv, *args, **kwargs)
    except Exception as exc:
        output('stdout', getattr(exc, 'stdout', None))
        output('stderr', getattr(exc, 'stderr', None))
        wire('command.exception', 'ERROR', command_id=command_id, elapsed_ns=time.monotonic_ns()-start,
             returncode=getattr(exc, 'returncode', None), exception=exception_data(exc, include_message=not sensitive))
        raise
    finally:
        TRACE_DEPTH.reset(depth)
    output('stdout', result if isinstance(result, (str, bytes)) else getattr(result, 'stdout', None))
    output('stderr', getattr(result, 'stderr', None))
    code = getattr(result, 'returncode', 0)
    wire('command.end', 'WARNING' if code else 'INFO', command_id=command_id,
         elapsed_ns=time.monotonic_ns()-start, returncode=code)
    return result


def _audit_hook(name, args):
    if TRACE_DEPTH.get() or (WIRE.get() is None and not _targets()):
        return
    if name == 'subprocess.Popen':
        try:
            executable, argv, cwd, env = args
            event('process.spawn', executable=clean(executable), argv=_safe_argv(argv),
                  cwd=clean(cwd), environment_keys=sorted(env) if isinstance(env, dict) else None)
        except Exception:
            event('process.spawn.audit_error', 'WARNING')
        return
    if name == 'os.system':
        command = args[0] if args else None
        event('process.os_system', 'WARNING', command=clean(command))
        return
    if name in ('os.exec', 'os.execve', 'os.posix_spawn', 'os.posix_spawnp'):
        # posix_spawn is a normal implementation of subprocess.Popen. The
        # operation and argv are still logged, but creation alone is not an error.
        level = 'INFO' if name in ('os.posix_spawn', 'os.posix_spawnp') else 'WARNING'
        event('process.os_exec', level, operation=name,
              arguments=_safe_argv(args[1]) if len(args) > 1 else None)


def _install_warning_hook():
    global _ORIGINAL_SHOWWARNING
    if _ORIGINAL_SHOWWARNING is not None:
        return
    _ORIGINAL_SHOWWARNING = warnings.showwarning
    def showwarning(message, category, filename, lineno, file=None, line=None):
        if _targets():
            event('python.warning', 'WARNING', message=str(message), category=getattr(category, '__name__', str(category)),
                  filename=filename, lineno=lineno, source=line)
        return _ORIGINAL_SHOWWARNING(message, category, filename, lineno, file=file, line=line)
    warnings.showwarning = showwarning


def _install_exception_hooks():
    global _ORIGINAL_EXCEPTHOOK, _ORIGINAL_THREAD_EXCEPTHOOK
    if _ORIGINAL_EXCEPTHOOK is None:
        _ORIGINAL_EXCEPTHOOK = sys.excepthook
        def excepthook(exc_type, exc_value, tb):
            if _targets():
                event('python.uncaught_exception', 'CRITICAL', exception=exception_data(exc_value))
            return _ORIGINAL_EXCEPTHOOK(exc_type, exc_value, tb)
        sys.excepthook = excepthook
    if _ORIGINAL_THREAD_EXCEPTHOOK is None and hasattr(threading, 'excepthook'):
        _ORIGINAL_THREAD_EXCEPTHOOK = threading.excepthook
        def thread_excepthook(args):
            if _targets():
                event('python.thread_exception', 'CRITICAL', thread=args.thread.name if args.thread else None,
                      exception=exception_data(args.exc_value))
            return _ORIGINAL_THREAD_EXCEPTHOOK(args)
        threading.excepthook = thread_excepthook


def install_logging_handler():
    global _LOGGING_HANDLER
    root = logging.getLogger()
    if _LOGGING_HANDLER is None:
        _LOGGING_HANDLER = WarningHandler()
    if _LOGGING_HANDLER not in root.handlers:
        root.addHandler(_LOGGING_HANDLER)
    return _LOGGING_HANDLER


def install_hooks():
    """Install process-wide diagnostic hooks once; inactive outside an intervention."""
    global _HOOKS_INSTALLED, _ORIGINAL_RUN
    install_logging_handler()
    if _HOOKS_INSTALLED:
        return
    _install_warning_hook()
    _install_exception_hooks()
    if _ORIGINAL_RUN is None:
        _ORIGINAL_RUN = subprocess.run
        def audited_run(*popenargs, **kwargs):
            if TRACE_DEPTH.get() or (WIRE.get() is None and not _targets()):
                return _ORIGINAL_RUN(*popenargs, **kwargs)
            if popenargs:
                argv, rest = popenargs[0], popenargs[1:]
                return trace_command(_ORIGINAL_RUN, argv, *rest, **kwargs)
            argv = kwargs.pop('args', None)
            if argv is None:
                return _ORIGINAL_RUN(**kwargs)
            return trace_command(_ORIGINAL_RUN, argv, **kwargs)
        subprocess.run = audited_run
    sys.addaudithook(_audit_hook)
    _HOOKS_INSTALLED = True


def install_tk_hook(root):
    """Capture Tk callback exceptions while preserving Tk's normal reporting."""
    original = getattr(root, 'report_callback_exception', None)
    if original is None or getattr(root, '_vanwa_diagnostic_hook', False):
        return
    def report_callback_exception(exc_type, exc_value, tb):
        if _targets():
            try:
                exc_value.__traceback__ = tb
                event('tk.callback_exception', 'CRITICAL', exception=exception_data(exc_value))
            except Exception:
                pass
        return original(exc_type, exc_value, tb)
    root.report_callback_exception = report_callback_exception
    root._vanwa_diagnostic_hook = True


def _atexit_open_journals():
    with _ACTIVE_LOCK:
        active = tuple(_ACTIVE)
    for journal in active:
        try:
            journal.emit('process.exit.with_active_intervention', 'CRITICAL', durable=True)
            journal.close()
        except Exception:
            pass


atexit.register(_atexit_open_journals)


class KernelMonitor:
    """Read kernel ring-buffer warnings/errors without invoking shell commands."""
    def __init__(self, sink=None):
        self.sink = sink
        self.stop_event = threading.Event()
        self.thread = None
        self.fd = None

    @staticmethod
    def parse(line):
        header, separator, message = line.partition(';')
        if not separator:
            return None
        try:
            fields = header.split(',')
            priority = int(fields[0]) & 7
            sequence = int(fields[1]) if len(fields) > 1 else None
            timestamp_us = int(fields[2]) if len(fields) > 2 else None
        except (ValueError, IndexError):
            return None
        severity = ('CRITICAL' if priority <= 2 else 'ERROR' if priority == 3 else
                    'WARNING' if priority == 4 else 'INFO' if priority == 5 else 'DEBUG')
        if priority > 4:
            return None
        return {'priority': priority, 'sequence': sequence, 'kernel_timestamp_us': timestamp_us,
                'message': clean(message.rstrip())}

    def _emit(self, name, severity, **data):
        _emit_packet(self.sink, name, severity, data)

    def start(self):
        try:
            self.fd = os.open('/dev/kmsg', os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as exc:
            self._emit('kernel.monitor.unavailable', 'WARNING', exception=exception_data(exc))
            return self
        baseline = []
        total = 0
        try:
            while total < 4096:
                try:
                    raw = os.read(self.fd, 65536)
                except BlockingIOError:
                    break
                except OSError as exc:
                    if exc.errno == 32:
                        break
                    raise
                parsed = self.parse(raw.decode('utf-8', errors='replace'))
                total += 1
                if parsed is not None:
                    if len(baseline) < 128:
                        baseline.append(parsed)
                    else:
                        baseline.pop(0)
                        baseline.append(parsed)
            self._emit('kernel.baseline', 'INFO', source='/dev/kmsg',
                       captured_messages=len(baseline), total_messages=total,
                       truncated=total > len(baseline), messages=baseline)
        except OSError as exc:
            self._emit('kernel.baseline.read_error', 'WARNING', exception=exception_data(exc))
        self.thread = threading.Thread(target=self._run, name='vanwa-kernel-monitor', daemon=True)
        self.thread.start()
        self._emit('kernel.monitor.started', 'INFO', source='/dev/kmsg')
        return self

    def _run(self):
        poller = select.poll()
        poller.register(self.fd, select.POLLIN | select.POLLERR | select.POLLPRI)
        while not self.stop_event.is_set():
            try:
                ready = poller.poll(250)
                if not ready:
                    continue
                for _, flags in ready:
                    if flags & select.POLLERR:
                        self._emit('kernel.buffer.overrun', 'WARNING', source='/dev/kmsg')
                    try:
                        raw = os.read(self.fd, 65536)
                    except BlockingIOError:
                        continue
                    except OSError as exc:
                        if exc.errno == 32:  # EPIPE: ring-buffer overrun.
                            self._emit('kernel.buffer.overrun', 'WARNING', exception=exception_data(exc))
                            continue
                        self._emit('kernel.monitor.read_error', 'ERROR', exception=exception_data(exc))
                        return
                    parsed = self.parse(raw.decode('utf-8', errors='replace'))
                    if parsed is not None:
                        severity = 'CRITICAL' if parsed['priority'] <= 2 else 'ERROR' if parsed['priority'] == 3 else 'WARNING'
                        self._emit('kernel.message', severity, **parsed)
            except Exception as exc:
                self._emit('kernel.monitor.exception', 'ERROR', exception=exception_data(exc))
                return

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=2)
            if self.thread.is_alive():
                self._emit('kernel.monitor.stop_timeout', 'WARNING')
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError as exc:
                self._emit('kernel.monitor.close_error', 'WARNING', exception=exception_data(exc))
            self.fd = None
        self._emit('kernel.monitor.stopped', 'INFO')


def start_kernel_monitor():
    sink = WIRE.get()
    if sink is None:
        sink = lambda packet: event(packet['event'], packet['severity'], **packet.get('data', {}))
    return KernelMonitor(sink).start()


def smart_snapshot(disk, phase):
    """Collect read-only SMART/NVMe health evidence; never block erasure on failure."""
    binary = shutil.which('smartctl')
    if not binary:
        wire('smart.snapshot.unavailable', 'WARNING', phase=phase, reason='SMARTCTL_NOT_INSTALLED')
        return False
    wire('smart.snapshot.start', phase=phase, device=getattr(disk, 'path', None))
    try:
        from execution_guard import authorize_execution, authorize_probe
        if getattr(disk, 'kind', None) == 'HDD':
            authorize_execution(disk)
        else:
            authorize_probe(disk)
        result = subprocess.run([binary, '-x', '-j', getattr(disk, 'path')],
                                capture_output=True, text=True, timeout=90, check=False,
                                env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'})
        if getattr(disk, 'kind', None) == 'HDD':
            authorize_execution(disk)
        else:
            authorize_probe(disk)
        wire('smart.snapshot.result', 'WARNING' if result.returncode else 'INFO',
             phase=phase, device=getattr(disk, 'path', None), returncode=result.returncode,
             stdout_bytes=len((result.stdout or '').encode()), stderr_bytes=len((result.stderr or '').encode()))
        return result.returncode == 0
    except Exception as exc:
        wire('smart.snapshot.exception', 'ERROR', phase=phase, device=getattr(disk, 'path', None),
             exception=exception_data(exc))
        return False
