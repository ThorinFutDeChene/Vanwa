"""Persistent ATA recovery records, isolated from certificates."""

import hashlib
import json
import os
import re
import stat

from dataclasses import asdict
from pathlib import Path
from contextlib import contextmanager

from ata_physical import ATAPlan
from document_storage import open_directory_chain


class ATARecoveryStore:

    def __init__(self, guard):
        self.guard = guard

    @staticmethod
    def filename(plan):
        if not isinstance(plan, ATAPlan):
            raise ValueError("Invalid ATA recovery identity")

        if (
            not plan.serial.strip()
            or plan.serial == "Non disponible"
            or plan.capacity <= 0
        ):
            raise ValueError("Incomplete ATA recovery identity")

        identity = json.dumps(
            [plan.serial, plan.capacity],
            separators=(",", ":"),
        ).encode("utf-8")

        digest = hashlib.sha256(identity).hexdigest()

        return digest + ".json"

    @contextmanager
    def directory(self):
        self.guard.check()

        parent = open_directory_chain(
            Path(self.guard.root).parent
        )

        try:
            try:
                os.mkdir(
                    ".vanwa-ata-recovery",
                    mode=0o700,
                    dir_fd=parent,
                )
                os.fsync(parent)

            except FileExistsError:
                pass

            directory = os.open(
                ".vanwa-ata-recovery",
                os.O_RDONLY
                | os.O_DIRECTORY
                | os.O_NOFOLLOW
                | os.O_CLOEXEC,
                dir_fd=parent,
            )

            try:
                info = os.fstat(directory)

                if info.st_dev != self.guard.identity.device:
                    raise PermissionError(
                        "Recovery storage device mismatch"
                    )

                if info.st_uid != os.geteuid():
                    raise PermissionError(
                        "Recovery storage ownership mismatch"
                    )

                if stat.S_IMODE(info.st_mode) & 0o077:
                    raise PermissionError(
                        "Recovery storage permissions too broad"
                    )

                self.guard.check()

                yield directory

            finally:
                os.close(directory)

        finally:
            os.close(parent)

    def has_pending(self):
        """Check storage for unresolved records without reading any secrets.

        Filename includes capacity: a changed HPA could otherwise hide an
        earlier native attempt. Conservatively hold CLEAR on any pending
        recovery record until recovery is deliberately reconciled.
        """
        self.guard.check()
        parent = open_directory_chain(Path(self.guard.root).parent)
        try:
            if os.fstat(parent).st_dev != self.guard.identity.device:
                raise PermissionError("Recovery volume changed")
            try:
                directory = os.open(".vanwa-ata-recovery", os.O_RDONLY | os.O_DIRECTORY
                                    | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
            except FileNotFoundError:
                self.guard.check()
                return False
            try:
                info = os.fstat(directory)
                from storage_guard import mount_id
                from document_storage import verify_directory_identity
                base = Path(self.guard.root).parent
                if info.st_dev != self.guard.identity.device or mount_id(directory) != mount_id(parent):
                    raise PermissionError("Recovery volume changed")
                verify_directory_identity(base / ".vanwa-ata-recovery", directory)
                verify_directory_identity(base, parent)
                # No attempt to load or display a record/password. Even an
                # unexpected entry is a possible incomplete native recovery.
                with os.scandir(directory) as entries:
                    pending = next(entries, None) is not None
                self.guard.check()
                return pending
            finally:
                os.close(directory)
        finally:
            os.close(parent)

    def assert_clear_safe(self, disk):
        """No unresolved native erase may be superseded by logical CLEAR."""
        if self.has_pending():
            raise PermissionError("ATA recovery record unresolved")
        from native_pending import NativePendingStore
        NativePendingStore(self.guard).assert_safe(disk)
        from ata_clear_history import assert_no_native_history
        assert_no_native_history(self.guard, disk)

    def save(self, plan, password):
        if not isinstance(password, str) or not re.fullmatch(
            r"[a-f0-9]{32}", password
        ):
            raise ValueError("Invalid ATA recovery password")

        name = self.filename(plan)

        record = {
            "schema": 1,
            "plan": asdict(plan),
            "password": password,
        }

        data = (
            json.dumps(record, sort_keys=True) + "\n"
        ).encode("utf-8")

        with self.directory() as directory:
            fd = os.open(
                name,
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | os.O_NOFOLLOW
                | os.O_CLOEXEC,
                0o600,
                dir_fd=directory,
            )

            try:
                info = os.fstat(fd)

                if (
                    not stat.S_ISREG(info.st_mode)
                    or stat.S_IMODE(info.st_mode) & 0o077
                ):
                    raise PermissionError(
                        "Recovery file permissions unsafe"
                    )

                with os.fdopen(fd, "wb", closefd=False) as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(fd)

            finally:
                os.close(fd)

            os.fsync(directory)

        self.guard.check()

        if self.load(plan) != password:
            raise OSError("Recovery persistence not confirmed")

    def load(self, plan):
        name = self.filename(plan)

        with self.directory() as directory:
            fd = os.open(
                name,
                os.O_RDONLY
                | os.O_NOFOLLOW
                | os.O_CLOEXEC,
                dir_fd=directory,
            )

            try:
                info = os.fstat(fd)

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) & 0o077
                    or info.st_size > 8192
                    or info.st_nlink != 1
                ):
                    raise PermissionError(
                        "Unsafe recovery file"
                    )

                with os.fdopen(
                    fd, "r", encoding="utf-8", closefd=False
                ) as stream:
                    record = json.load(stream)

            finally:
                os.close(fd)

        if (
            not isinstance(record, dict)
            or record.get("schema") != 1
            or record.get("plan") != asdict(plan)
        ):
            raise PermissionError(
                "Recovery record identity mismatch"
            )

        password = record.get("password")

        if not isinstance(password, str) or not re.fullmatch(
            r"[a-f0-9]{32}", password
        ):
            raise ValueError("Invalid recovery record")

        self.guard.check()

        return password

    def clear(self, plan):
        self.load(plan)

        with self.directory() as directory:
            os.unlink(
                self.filename(plan),
                dir_fd=directory,
            )

            os.fsync(directory)

        self.guard.check()
