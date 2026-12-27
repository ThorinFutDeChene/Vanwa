"""Storage identity and availability checks."""

import errno
import os
import json
import stat
import uuid

from dataclasses import dataclass
from pathlib import Path

from certificates import validate_destination
from document_storage import (open_directory_chain, save_document,
    read_regular_at, verify_directory_identity,
    unlink_owned_at, sync_directory_fd)


def mount_id(fd):
    with open(
        f"/proc/self/fdinfo/{fd}",
        encoding="utf-8",
    ) as stream:
        for line in stream:
            if line.startswith("mnt_id:"):
                return int(line.split(":", 1)[1])

    raise OSError(
        errno.ENODEV,
        "Identifiant de montage indisponible",
    )


@dataclass(frozen=True)
class StorageIdentity:
    device: int
    inode: int
    mount: int


def inspect_storage(root):
    fd = open_directory_chain(Path(root))

    try:
        metadata = os.fstat(fd)
        filesystem = os.fstatvfs(fd)

        if filesystem.f_flag & os.ST_RDONLY:
            raise OSError(
                errno.EROFS,
                "Stockage en lecture seule",
            )

        available = (
            filesystem.f_bavail
            * filesystem.f_frsize
        )

        if available < 20 * 1024 * 1024:
            raise OSError(
                errno.ENOSPC,
                "Espace documentaire insuffisant",
            )

        return StorageIdentity(
            metadata.st_dev,
            metadata.st_ino,
            mount_id(fd),
        )

    finally:
        os.close(fd)


@dataclass(frozen=True)
class StorageGuard:
    root: Path
    identity: StorageIdentity

    @classmethod
    def capture(cls, root):
        root = Path(root).absolute()

        if root.exists():
            before = inspect_storage(root)
        else:
            before = None

        validate_destination(root)

        after = inspect_storage(root)

        if before is not None and before != after:
            raise OSError(
                errno.ESTALE,
                "Stockage remplace pendant la preparation",
            )

        return cls(root, after)

    def check(self, probe=True):
        current = inspect_storage(self.root)

        if current != self.identity:
            raise OSError(
                errno.ESTALE,
                "Stockage documentaire deplace ou remplace",
            )

        if probe:
            validate_destination(self.root)

            if inspect_storage(self.root) != self.identity:
                raise OSError(
                    errno.ESTALE,
                    "Stockage modifie pendant le controle",
                )

        return self.root


    def qualify_publication(self, date):
        """Exercise the exact atomic JSON publication path before physical work.

        Only a unique hidden inert probe is created; it is never a certificate.
        No fallback is permitted if the real filesystem cannot publish safely.
        """
        from datetime import date as date_type
        if type(date) is not date_type:
            raise ValueError("Date de qualification invalide")
        nonce = uuid.uuid4().hex
        name = f".vanwa-qualification-{nonce}.json"
        document = {"type": "vanwa.storage_probe", "id": nonce}
        payload = (json.dumps(document, sort_keys=True) + "\n").encode("utf-8")
        relative = Path(date.isoformat()) / name
        self.check()

        def load_probe(path):
            directory_fd = open_directory_chain(path.parent)
            try:
                return json.loads(read_regular_at(directory_fd, path.name))
            finally:
                os.close(directory_fd)

        path = save_document(
            self.root, relative, payload, document,
            validate_destination=lambda root: self.check(),
            loader=load_probe,
        )
        fd = open_directory_chain(path.parent)
        try:
            verify_directory_identity(path.parent, fd)
            metadata = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(metadata.st_mode) or read_regular_at(fd, name) != payload:
                raise OSError("Sonde de qualification substituée")
            self.check(probe=False)
            if not unlink_owned_at(fd, name, (metadata.st_dev, metadata.st_ino)):
                raise OSError("Nettoyage de la sonde de qualification non confirmé")
            sync_directory_fd(fd)
            verify_directory_identity(path.parent, fd)
        finally:
            os.close(fd)
        self.check(probe=False)
        return True
