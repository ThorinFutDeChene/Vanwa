"""Storage identity and availability checks."""

import errno
import os

from dataclasses import dataclass
from pathlib import Path

from certificates import validate_destination
from document_storage import open_directory_chain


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
