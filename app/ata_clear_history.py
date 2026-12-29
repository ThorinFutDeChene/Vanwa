"""Conservative, read-only gate for unresolved native operations on VANWA_DATA."""
import json
import os
import re
import stat
from pathlib import Path

from diagnostic_journal import wire
from document_storage import open_directory_chain, verify_directory_identity
from native_methods import ATA_PRIORITY, NVME_PRIORITY, ATA_CLEAR_METHOD
from storage_guard import mount_id

JOURNAL_NAME = re.compile(r"VANWA-DIAG-[0-9a-fA-F-]{36}\.jsonl")
MAX_FILES = 1024
MAX_LINE = 128 * 1024
MAX_BYTES = 64 * 1024 * 1024
MAX_EVENTS = 300000
METHOD_FLAGS = {
    "ATA Secure Erase": "--security-erase",
    "ATA Enhanced Secure Erase": "--security-erase-enhanced",
    "ATA Sanitize Block Erase": "--sanitize-block-erase",
    "ATA Sanitize Crypto Scramble": "--sanitize-crypto-scramble",
    "ATA Sanitize Overwrite": "--sanitize-overwrite",
}
NATIVE_FLAGS = frozenset(METHOD_FLAGS.values()) | {"--security-set-pass"}
NVME_ACTIONS = {
    "NVMe Sanitize Block Erase": ("sanitize","--sanact=2"),
    "NVMe Sanitize Crypto Erase": ("sanitize","--sanact=4"),
    "NVMe Sanitize Overwrite": ("sanitize","--sanact=3"),
    "NVMe Format User Data Erase": ("format","--ses=1"),
    "NVMe Format Crypto Erase": ("format","--ses=2"),
}



def read_row(stream):
    line = stream.readline(MAX_LINE + 1)
    if not line:
        return None
    if len(line) > MAX_LINE or not line.endswith(b"\n"):
        raise PermissionError("Native journal record incomplete")
    def pairs(items):
        data={}
        for key,value in items:
            if key in data: raise ValueError("duplicate journal field")
            data[key]=value
        return data
    try:
        row = json.loads(line,object_pairs_hook=pairs,
                         parse_constant=lambda value: (_ for _ in ()).throw(ValueError("nonfinite journal field")))
    except (ValueError, UnicodeError):
        raise PermissionError("Native journal record invalid") from None
    if not isinstance(row,dict) or not isinstance(row.get("data"),dict):
        raise PermissionError("Native journal record invalid")
    return row


def native_uncertain(stream, disk, name):
    """Only matching physical ATA or NVMe histories, no file contents exported.

    Preflight-only/blocked checks do not start native work. A confirmed
    native operation start without a matching trusted terminal completion
    remains unresolved; a terminal-looking row cannot clear another attempt.
    """
    first = read_row(stream)
    if not first or first.get("event") != "intervention.start":
        raise PermissionError("Native journal identity unknown")
    journal = first.get("journal_id")
    intervention = first.get("intervention_id")
    metadata = first["data"].get("disk")
    if (journal != name or not isinstance(intervention,str) or first.get("schema") != 1
            or first.get("sequence") != 1 or not isinstance(metadata,dict)):
        raise PermissionError("Native journal identity unknown")
    serial = metadata.get("serial")
    kind = metadata.get("kind")
    environment = first["data"].get("environment", {})
    # DEV6/DEV10 manual power audit contains no disk identity by design.
    if (isinstance(environment,dict) and environment.get("journal_kind") == "manual_shutdown"
            and serial == "Sans objet" and metadata.get("model") in ("Arrêt manuel","Redémarrage manuel")):
        return False
    if (not isinstance(serial,str) or not serial.strip()
            or serial in ("Non disponible","Sans objet") or "[REDACTED]" in serial
            or "[HEX-REDACTED]" in serial):
        raise PermissionError("Native journal target unknown")
    if serial != disk.serial:
        return False
    if not isinstance(kind,str):
        raise PermissionError("Native journal target unknown")
    if kind != disk.kind or kind not in ("SSD","NVMe") or type(metadata.get("size")) is not int or metadata["size"] != disk.size:
        raise PermissionError("Historical ATA target identity ambiguous")
    if metadata.get("model") != disk.model or metadata.get("brand") != disk.brand:
        raise PermissionError("Historical ATA target identity ambiguous")
    # Path/major:minor may legitimately change between boots. Serial, model,
    # brand and capacity are required; the *current* topology is revalidated
    # independently by the CLEAR preflight.
    methods=ATA_PRIORITY if kind=="SSD" else NVME_PRIORITY
    seq = 1
    pending = None
    attempted = False
    command_attempted = False
    completed_method = None
    report_confirmed = False
    saw_end = False
    end_seen = False
    while True:
        row = read_row(stream)
        if row is None:
            break
        seq += 1
        if seq > MAX_EVENTS or stream.tell() > MAX_BYTES:
            raise PermissionError("Native journal too large to qualify")
        if (row.get("schema") != 1 or row.get("sequence") != seq or row.get("journal_id") != journal
                or row.get("intervention_id") != intervention):
            raise PermissionError("Native journal sequence inconsistent")
        event,data = row.get("event"),row["data"]
        if event == "ssd.worker.engine.start" and data.get("method") in methods:
            if pending is not None or completed_method is not None or end_seen:
                # A subsequent attempt in the same journal is not assumed to
                # resolve an earlier uncertain native operation.
                return True
            pending = data["method"]
            attempted = True
        elif event == "command.start":
            argv = data.get("argv")
            if (kind=="NVMe" and isinstance(argv,list) and len(argv)>=2 and
                    argv[0] in ("nvme","/usr/sbin/nvme","/usr/bin/nvme") and argv[1] in ("sanitize","format")):
                attempted=True
                if completed_method is not None or end_seen or pending not in NVME_ACTIONS:
                    return True
                command,option=NVME_ACTIONS[pending]
                if command!=argv[1] or argv.count(option)!=1 or any(
                        isinstance(v,str) and v.startswith(("--sanact=","--ses=")) and v!=option for v in argv):
                    return True
                command_attempted=True
            elif kind=="SSD" and isinstance(argv,list) and any(isinstance(v,str) and v in NATIVE_FLAGS for v in argv):
                # If an earlier journal version omitted engine.start, a
                # native command is still positive evidence of an attempt.
                if completed_method is not None or end_seen:
                    return True
                attempted = True
                flags = {v for v in argv if isinstance(v,str) and v in NATIVE_FLAGS}
                allowed = {METHOD_FLAGS.get(pending)}
                if pending in ("ATA Secure Erase","ATA Enhanced Secure Erase"):
                    allowed.add("--security-set-pass")
                if pending is None or flags - allowed:
                    return True
                if METHOD_FLAGS[pending] in flags:
                    command_attempted = True
        elif event == "ssd.worker.engine.result" and data.get("method") in methods:
            if pending != data.get("method"):
                # No corresponding trusted start: do not infer resolution.
                if attempted:
                    return True
                continue
            if data.get("state") == "completed" and data.get("confirmed") is True and command_attempted:
                completed_method = pending
                pending = None
            else:
                return True
        elif event == "ata.clear.execution.confirmed":
            # A confirmed logical-only worker has no native command entry
            # point after this barrier. Skip its potentially huge I/O journal
            # only if there was no native attempt before the logical barrier.
            digest = data.get("plan_evidence_sha256")
            if (not attempted and data.get("method") == ATA_CLEAR_METHOD
                    and data.get("capacity") == disk.size
                    and isinstance(digest,str) and re.fullmatch(r"[a-f0-9]{64}",digest)):
                return False
            if attempted:
                return True
        elif event == "engine.result" and completed_method is not None:
            metrics = data.get("native_metrics")
            report_confirmed = (data.get("result") == "SUCCÈS" and data.get("physical_attempt") is None
                and isinstance(metrics,dict) and metrics.get("method") == completed_method
                and metrics.get("technology") == kind and metrics.get("capacity") == disk.size
                and metrics.get("state") == "completed" and metrics.get("completion_confirmed") is True
                and type(metrics.get("native_return_code")) is int and metrics["native_return_code"] == 0
                and isinstance(metrics.get("verification_method"),str) and bool(metrics["verification_method"].strip()))
        elif event == "intervention.end":
            if end_seen:
                return True
            end_seen = True
            saw_end = data.get("success") is True
    return attempted and not (pending is None and completed_method and report_confirmed and saw_end)


def assert_no_native_history(guard, disk):
    guard.check()
    base = Path(guard.root).parent
    parent = open_directory_chain(base)
    try:
        parent_info = os.fstat(parent)
        if parent_info.st_dev != guard.identity.device:
            raise PermissionError("Native history volume changed")
        root = base / "diagnostics"
        try:
            directory = os.open("diagnostics",os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                                | os.O_CLOEXEC,dir_fd=parent)
        except FileNotFoundError:
            # On real worker use a journal must exist before preparation. Not
            # inventing a missing history as an empty one.
            raise PermissionError("Native diagnostic history unavailable") from None
        try:
            if mount_id(directory) != mount_id(parent) or os.fstat(directory).st_dev != guard.identity.device:
                raise PermissionError("Native diagnostic volume changed")
            verify_directory_identity(root,directory)
            names = []
            with os.scandir(directory) as entries:
                for entry in entries:
                    names.append(entry.name)
                    if len(names) > MAX_FILES:
                        raise PermissionError("Native diagnostic history too large")
            for name in sorted(names):
                # Non-journal exports and reports elsewhere are not consulted.
                # Suspicious look-alike journal names fail closed.
                if not JOURNAL_NAME.fullmatch(name):
                    if name.startswith("VANWA-DIAG-"):
                        raise PermissionError("Invalid native diagnostic filename")
                    continue
                fd = os.open(name,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                             | os.O_CLOEXEC,dir_fd=directory)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size <= 0:
                        raise PermissionError("Native diagnostic file unsafe")
                    # Read first identity even if a different support had a
                    # very large history. Matching files are bounded.
                    with os.fdopen(fd,"rb",closefd=False) as stream:
                        if native_uncertain(stream,disk,name):
                            raise PermissionError("Unresolved native storage operation")
                    current = os.stat(name,dir_fd=directory,follow_symlinks=False)
                    if ((current.st_dev,current.st_ino) != (info.st_dev,info.st_ino)
                            or current.st_size < info.st_size or current.st_nlink != 1
                            or not stat.S_ISREG(current.st_mode)
                            or (current.st_size == info.st_size and current.st_mtime_ns != info.st_mtime_ns)):
                        raise PermissionError("Native diagnostic file replaced or modified")
                finally:
                    os.close(fd)
            verify_directory_identity(root,directory)
            verify_directory_identity(base,parent)
            guard.check()
        finally:
            os.close(directory)
    finally:
        os.close(parent)
    wire("ata.clear.preflight.native_history", state="no_unresolved_native_attempt_observed")
