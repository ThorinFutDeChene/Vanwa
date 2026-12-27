"""Read-only battery presentation and Live-only X11 screen configuration."""
from dataclasses import dataclass
import re
import subprocess
import shutil
from pathlib import Path


@dataclass(frozen=True)
class BatteryDisplay:
    text: str
    percent: int | None
    low: bool = False
    warning_code: str | None = None


def battery_display(snapshot):
    """Use the lowest battery level for multi-battery systems, never invent a value."""
    batteries = []
    external = []
    for key, fields in sorted(snapshot.items()):
        if not isinstance(fields, dict):
            continue
        kind = str(fields.get('type', '')).casefold()
        if str(fields.get('scope', '')).casefold() == 'device':
            continue
        if kind == 'battery' and str(fields.get('present', '1')) != '0':
            try:
                value = int(fields.get('capacity', ''))
                if not 0 <= value <= 100:
                    value = None
            except (TypeError, ValueError):
                value = None
            batteries.append((key, value, str(fields.get('status', '')).casefold()))
        elif kind in ('mains', 'usb', 'usb_c', 'usb_pd', 'usb_pd_drp', 'wireless'):
            if str(fields.get('online', '')) in ('0', '1'):
                external.append(str(fields['online']) == '1')
    if not batteries:
        return BatteryDisplay('Secteur - sans batterie' if any(external) else 'Batterie non detectee', None)
    statuses = {x[2] for x in batteries}
    if 'charging' in statuses:
        power = 'en charge'
    elif 'discharging' in statuses:
        power = 'sur batterie'
    elif any(external):
        power = 'secteur'
    elif statuses == {'full'}:
        power = 'charge complete'
    elif external:
        power = 'sans secteur'
    else:
        power = 'alimentation inconnue'
    values = [x[1] for x in batteries]
    if any(v is None for v in values):
        return BatteryDisplay(f'Batterie : niveau indisponible | {power}', None)
    level = min(values)
    prefix = 'Batterie' if len(values) == 1 else f'Batteries ({len(values)}, min.)'
    # A battery with no reserve is a risk even when AC is reported online:
    # a brief AC interruption may end an irreversible intervention. Charging
    # status is not proof of available reserve. No automatic power action.
    if level <= 15:
        warning = 'LOW_RESERVE_ON_MAINS' if any(external) else 'LOW_RESERVE'
        reserve = 'réserve critique' if level <= 5 else 'réserve faible'
        context = 'secteur, ' if any(external) else ''
        return BatteryDisplay(f'{prefix} : {level} % | {context}{reserve}', level, True, warning)
    return BatteryDisplay(f'{prefix} : {level} % | {power}', level)


def disable_screen_sleep(live, *, runner=None, locate=None):
    """Configure only the current X11 Live session; return diagnostic warnings.

    No sudo, no host-wide configuration, no suspend/hibernate policy changes.
    X11 servers without the DPMS extension cannot have DPMS enabled.
    """
    if not live:
        return []
    runner = runner or subprocess.run
    locate = locate or shutil.which
    executable = locate('xset')
    if not executable:
        return [{'operation': 'xset', 'error': 'xset unavailable'}]
    issues = []

    def run(args):
        try:
            result = runner([executable, *args], capture_output=True, text=True, timeout=3, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            issues.append({'operation': args, 'error': type(exc).__name__, 'detail': str(exc)})
            return None
        if result.returncode:
            issues.append({'operation': args, 'returncode': result.returncode,
                           'stderr': result.stderr, 'stdout': result.stdout})
            return None
        return result.stdout or ''

    run(['s', 'off'])
    run(['s', 'noblank'])
    initial = run(['q'])
    if initial is not None and not re.search(r'does not have (?:the )?DPMS extension', initial, re.I):
        run(['-dpms'])
    final = run(['q'])
    if final is not None:
        if not re.search(r'\btimeout:\s*0\b', final, re.I):
            issues.append({'operation': 'screensaver verification', 'error': 'zero timeout not confirmed', 'stdout': final})
        if not (re.search(r'DPMS is Disabled', final, re.I) or
                re.search(r'does not have (?:the )?DPMS extension', final, re.I)):
            issues.append({'operation': 'DPMS verification', 'error': 'DPMS disabled not confirmed', 'stdout': final})
    return issues


SLEEP_TARGETS = ('sleep.target', 'suspend.target', 'hibernate.target',
                 'hybrid-sleep.target', 'suspend-then-hibernate.target')


def check_sleep_policy(live, *, root=Path('/')):
    """Read-only runtime verification of the Live OS sleep masks and USB default.

    This is not a claim about a firmware-level shutdown or all USB drivers.
    Never read or modify the host policy when launched as a simulation.
    """
    if not live:
        return []
    root = Path(root)
    issues = []
    for unit in SLEEP_TARGETS:
        path = root / 'etc/systemd/system' / unit
        try:
            if str(path.readlink()) != '/dev/null':
                issues.append({'operation': unit, 'error': 'sleep target not masked'})
        except OSError:
            issues.append({'operation': unit, 'error': 'sleep target mask not confirmed'})
    try:
        setting = (root / 'sys/module/usbcore/parameters/autosuspend').read_text().strip()
        if setting != '-1':
            issues.append({'operation': 'usbcore.autosuspend', 'error': 'disabled default not confirmed', 'value': setting})
    except OSError:
        issues.append({'operation': 'usbcore.autosuspend', 'error': 'setting unavailable'})
    try:
        marker = (root / 'run/vanwa-usb-awake').read_text().strip()
        relative = Path(marker)
        if not relative.is_absolute() or not relative.is_relative_to(Path('/sys/devices')) or '..' in relative.parts:
            raise ValueError('USB identity invalid')
        device = root / relative.relative_to('/')
        if 'DEVTYPE=usb_device' not in (device / 'uevent').read_text().splitlines():
            raise ValueError('USB device type not confirmed')
        if (device / 'power/control').read_text().strip() != 'on':
            raise ValueError('USB power/control not on')
    except (OSError, ValueError) as exc:
        issues.append({'operation': 'Vanwa USB', 'error': str(exc)})
    return issues
