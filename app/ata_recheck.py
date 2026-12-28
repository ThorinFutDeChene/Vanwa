"""Read-only ATA recheck and scoped operator guidance. Never changes power/security."""
from dataclasses import dataclass
from pathlib import Path
import subprocess
import uuid

from core import discover, live_environment
from live_admission import admissible
from ssd_preflight_error import SSDPreflightBlocked
from storage_guard import StorageGuard
import diagnostic_journal as diag

MAX_ATTEMPTS = 2
GUIDANCE = (
    "Le gel ATA protège les commandes de sécurité du SSD. Ce n'est pas forcément une panne. "
    "Aucun effacement n'a été lancé si le précontrôle signale un gel.\n\n"
    "Branche le PC au secteur. Aucun dégel automatique n'est qualifié pour ce matériel. "
    "Si le constructeur prévoit une procédure sûre, termine d'abord l'intervention, "
    "éteins le PC normalement puis suis cette procédure hors traitement. "
    "Un redémarrage peut laisser le gel actif. Ne débranche jamais un disque interne sous tension. "
    "Ne modifie pas les protections BIOS ou antiveille et n'essaie pas de mot de passe.\n\n"
    "Vérifier de nouveau ne fait qu'interroger ce SSD. Si le précontrôle devient favorable, "
    "retourne à l'inventaire, sélectionne à nouveau le disque et confirme l'effacement. "
    "Si le gel demeure, utilise un environnement matériel compatible et autorisé ou arrête l'intervention."
)

@dataclass(frozen=True)
class Reading:
    status: str
    message: str
    journal: str = ""


def same_target(original, inventory):
    """Never rebind a selected disk implicitly; ambiguous identity is blocked."""
    if original.kind != "SSD" or not admissible(original) or not original.model.strip():
        raise PermissionError("Cible ATA non admissible")
    matches = [d for d in inventory if d.serial == original.serial]
    if len(matches) != 1:
        raise PermissionError("Identité absente ou ambiguë ; revenir à l'inventaire")
    current = matches[0]
    if not admissible(current) or any(getattr(current, key) != getattr(original, key) for key in
            ("path", "major_minor", "brand", "model", "serial", "size", "kind", "transport")):
        raise PermissionError("Cible ou topologie modifiée ; revenir à l'inventaire")
    return current


def topology(disk):
    """Capture stable kernel topology and available WWID without touching media."""
    node = Path('/sys/dev/block', disk.major_minor).resolve(strict=True)
    values = []
    for p in (node/'wwid', node/'device/wwid'):
        try:
            values.append(p.read_text(encoding='utf-8').strip())
        except FileNotFoundError:
            values.append(None)
    return str(node), tuple(values)


def recheck(original, output, cancelled, *, previous_journal="", previous_report="", inventory=discover,
            transport=topology, probe=None, guard_factory=StorageGuard.capture, journal_factory=diag.Journal,
            live=live_environment, environment=diag.environment):
    """Re-read only with a fresh identity, durable audit and no engine callable."""
    if not live():
        return Reading("REFUSED", "Vérification physique réservée à Vanwa Live.")
    if cancelled():
        return Reading("CANCELLED", "Vérification annulée ; aucun effacement lancé.")
    if probe is None:
        from live_ssd_client import probe_ata
        probe = probe_ata
    journal = None
    token = None
    outcome = Reading("REFUSED", "Vérification non confirmée ; aucun effacement lancé.")
    try:
        guard = guard_factory(output)
        metadata = environment(live=True)
        metadata['journal_kind'] = 'ata_recheck'
        journal = journal_factory(output, str(uuid.uuid4()), original, metadata, live=True)
        token = diag.CURRENT.set(journal)
        def log(name, severity='INFO', **data):
            if not journal.emit(name, severity, **data):
                raise OSError('Journal de vérification indisponible')
        log('ata.recheck.request', schema=1, consent='read_only', procedure='manual_guidance',
            previous_journal=previous_journal, previous_report=previous_report)
        guard.check()
        current = same_target(original, inventory())
        identity = transport(current)
        log('ata.recheck.identity.before', path=current.path, major_minor=current.major_minor,
            serial=current.serial, capacity=current.size, topology=identity)
        if cancelled():
            outcome = Reading('CANCELLED', 'Vérification annulée ; aucun effacement lancé.')
        else:
            log('ata.recheck.probe.start')
            try:
                plan = probe(current)
            except SSDPreflightBlocked as blocked:
                # Refusal remains a refusal even if target changes during probe.
                same_target(original, inventory())
                if transport(current) != identity:
                    raise PermissionError('Topologie du support modifiée')
                guard.check()
                if cancelled():
                    outcome = Reading('CANCELLED', 'Vérification annulée ; aucun effacement lancé.')
                else:
                    outcome = Reading('BLOCKED', blocked.reason)
                    log('ata.recheck.probe.blocked', 'WARNING', code=blocked.code)
            else:
                same_target(original, inventory())
                if transport(current) != identity:
                    raise PermissionError('Topologie du support modifiée')
                guard.check()
                log('ata.recheck.identity.after', path=current.path, major_minor=current.major_minor,
                    serial=current.serial, capacity=current.size, topology=identity)
                if cancelled():
                    outcome = Reading('CANCELLED', 'Vérification annulée ; aucun effacement lancé.')
                else:
                    log('ata.recheck.probe.checked', method=plan['method'], physical_started=False)
                    outcome = Reading('READY', 'Précontrôle favorable en lecture seule. Aucun effacement lancé. '
                        'Reviens à l’inventaire et confirme de nouveau la cible et la méthode.')
        log('ata.recheck.result', status=outcome.status, physical_started=False)
    except (OSError, PermissionError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        if journal is not None:
            journal.emit('ata.recheck.error', 'ERROR', exception=diag.exception_data(exc, include_message=False))
        outcome = Reading('REFUSED', 'Vérification refusée ou interrompue (identité, stockage, délai ou état incertain). '
                          'Aucun effacement lancé. Reviens à l’inventaire et consulte le diagnostic.')
    finally:
        if journal is not None:
            try:
                # Always preserve this separate diagnostic: a good probe never
                # represents a successful erasure or overwrites the incident.
                if not journal.finish(False, status='ATA_RECHECK_' + outcome.status, physical_started=False):
                    outcome = Reading('REFUSED', 'Journal non confirmé ; aucun effacement lancé.')
                outcome = Reading(outcome.status, outcome.message, journal.name)
            except Exception:
                journal.close()
                outcome = Reading('REFUSED', 'Journal non confirmé ; aucun effacement lancé.')
        if token is not None:
            diag.CURRENT.reset(token)
    return outcome


def frozen_targets(records):
    """Only a canonical pre-start refusal exposes the guided terminal action."""
    from report_schema import deserialize_report
    result = []
    for disk, outcome in records:
        if (disk.kind != 'SSD' or outcome.technical_result != 'BLOQUÉ'
                or outcome.technical_detail != SSDPreflightBlocked('ATA_FROZEN').reason):
            continue
        journal = ''
        try:
            data = deserialize_report(outcome.payload.decode('utf-8'))
            attempt = data.get('physical_attempt', {})
            if attempt.get('code') != 'ATA_FROZEN' or attempt.get('status') != 'not_started':
                continue
            journal = attempt.get('journal_id', '')
        except (ValueError, KeyError, AttributeError, TypeError, UnicodeError):
            # Existing outcome text is canonical but absent payload is not
            # evidence of a verifiable prior report; inventory remains usable.
            continue
        result.append((disk, journal, Path(outcome.path).name if outcome.path else ''))
    return tuple(result)
