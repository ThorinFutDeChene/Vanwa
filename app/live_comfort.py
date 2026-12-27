"""Read-only battery presentation and Live-only X11 screen configuration."""
from dataclasses import dataclass
import re
import subprocess
import shutil


@dataclass(frozen=True)
class BatteryDisplay:
    text: str
    percent: int | None
    low: bool = False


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
    return BatteryDisplay(f'{prefix} : {level} % | {power}', level, level <= 15 and not any(external) and 'charging' not in statuses)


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
