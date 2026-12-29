"""Shared non-destructive JSON document storage for Vanwa."""

import os
import stat
import ctypes
import errno
import tempfile
import uuid

from pathlib import Path



def open_directory_chain(path, *, create=False):
    """Open every directory component without following symlinks."""
    path = Path(path)

    if ".." in path.parts:
        raise ValueError("Traversée de répertoire interdite")

    flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | os.O_CLOEXEC
    )

    fd = os.open("/" if path.is_absolute() else ".", flags)

    try:
        parts = path.parts[1:] if path.is_absolute() else path.parts

        for component in parts:
            try:
                child = os.open(component, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise

                try:
                    os.mkdir(component, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass

                child = os.open(component, flags, dir_fd=fd)

            os.close(fd)
            fd = child

        return fd

    except BaseException:
        os.close(fd)
        raise


def read_regular_at(directory_fd, name):
    """Read a regular file through an anchored directory descriptor."""
    if Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("Nom de fichier interdit")

    fd = os.open(
        name,
        os.O_RDONLY
        | os.O_NOFOLLOW
        | os.O_NONBLOCK
        | os.O_CLOEXEC,
        dir_fd=directory_fd,
    )

    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Fichier non régulier interdit")

        with os.fdopen(fd, "rb", closefd=False) as stream:
            return stream.read()

    finally:
        os.close(fd)


def require_directory(path):
    if not stat.S_ISDIR(Path(path).lstat().st_mode):
        raise OSError(f"Repertoire non autorise : {path}")


def require_regular_file(path):
    if not stat.S_ISREG(Path(path).lstat().st_mode):
        raise OSError(f"Fichier non autorise : {path}")


def sync_directory(path):
    fd = os.open(
        path,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish_noreplace(
    source,
    destination,
    *,
    source_fd=-100,
    destination_fd=-100,
):
    """Atomically publish without replacing an existing file."""

    libc = ctypes.CDLL(None, use_errno=True)

    try:
        rename = libc.renameat2
    except AttributeError as exc:
        raise OSError(
            errno.ENOSYS,
            "Publication atomique indisponible",
        ) from exc

    rename.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    rename.restype = ctypes.c_int

    rename_noreplace = 1

    result = rename(
        source_fd,
        os.fsencode(source),
        destination_fd,
        os.fsencode(destination),
        rename_noreplace,
    )

    if result != 0:
        code = ctypes.get_errno()
        raise OSError(
            code,
            os.strerror(code),
            str(destination),
        )


def descriptor_identity(fd):
    metadata = os.fstat(fd)
    return metadata.st_dev, metadata.st_ino


def verify_directory_identity(path, fd):
    current = open_directory_chain(path)

    try:
        if descriptor_identity(current) != descriptor_identity(fd):
            raise OSError("Substitution de repertoire detectee")
    finally:
        os.close(current)


def sync_directory_fd(fd):
    os.fsync(fd)


def unlink_owned_at(directory_fd, name, identity):
    """Remove an identified regular file, never a known replacement."""

    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("Nom de nettoyage invalide")

    try:
        metadata = os.stat(
            name,
            dir_fd=directory_fd,
            follow_symlinks=False,
        )
    except FileNotFoundError:
        return False

    if not stat.S_ISREG(metadata.st_mode):
        return False

    if (metadata.st_dev, metadata.st_ino) != identity:
        return False

    os.unlink(name, dir_fd=directory_fd)
    return True


def cleanup_failed_document(
    directory_fd,
    name,
    identity,
    original_error,
):
    """Preserve the initial failure and report cleanup anomalies."""

    try:
        removed = unlink_owned_at(
            directory_fd,
            name,
            identity,
        )

        if removed:
            sync_directory_fd(directory_fd)
        else:
            original_error.add_note(
                "Nettoyage non effectue : fichier absent "
                "ou identite non confirmee"
            )

        return removed

    except Exception as cleanup_error:
        original_error.add_note(
            "Erreur secondaire de nettoyage : "
            f"{type(cleanup_error).__name__}: {cleanup_error}"
        )
        return False


def list_pending_documents(root):
    """Detect residual staging files without modifying storage."""

    import re

    pattern = re.compile(
        r"[.]vanwa-pending-[0-9a-f]{32}[.]tmp"
    )

    root = Path(root)
    results = []

    try:
        root_fd = open_directory_chain(root)
    except FileNotFoundError:
        return ()

    try:
        for directory in sorted(os.listdir(root_fd)):
            try:
                date_fd = os.open(
                    directory,
                    os.O_RDONLY
                    | os.O_DIRECTORY
                    | os.O_NOFOLLOW
                    | os.O_CLOEXEC,
                    dir_fd=root_fd,
                )
            except (FileNotFoundError, NotADirectoryError):
                continue

            try:
                for name in sorted(os.listdir(date_fd)):
                    if not pattern.fullmatch(name):
                        continue

                    try:
                        metadata = os.stat(
                            name,
                            dir_fd=date_fd,
                            follow_symlinks=False,
                        )
                    except FileNotFoundError:
                        continue

                    if stat.S_ISREG(metadata.st_mode):
                        results.append(root / directory / name)
            finally:
                os.close(date_fd)
    finally:
        os.close(root_fd)

    return tuple(results)


def save_document(
    root,
    relative,
    payload,
    document,
    *,
    validate_destination,
    loader,
):
    """Write and publish through anchored directory descriptors."""

    root = Path(root)
    relative = Path(relative)

    if (
        relative.is_absolute()
        or len(relative.parts) != 2
        or ".." in relative.parts
        or relative.suffix != ".json"
    ):
        raise ValueError("Chemin documentaire invalide")

    probe = root

    while True:
        try:
            probe_fd = open_directory_chain(probe)
        except FileNotFoundError:
            parent = probe.parent
            if parent == probe:
                raise
            probe = parent
        else:
            os.close(probe_fd)
            break

    root = Path(validate_destination(root))
    root_fd = open_directory_chain(root)

    date_fd = None
    file_fd = None
    identity = None
    published = False

    directory = root / relative.parent
    destination = directory / relative.name

    temporary = ".vanwa-pending-" + uuid.uuid4().hex + ".tmp"

    try:
        try:
            os.mkdir(
                relative.parent.name,
                mode=0o700,
                dir_fd=root_fd,
            )
        except FileExistsError:
            pass

        date_fd = os.open(
            relative.parent.name,
            os.O_RDONLY
            | os.O_DIRECTORY
            | os.O_NOFOLLOW
            | os.O_CLOEXEC,
            dir_fd=root_fd,
        )

        verify_directory_identity(root, root_fd)
        verify_directory_identity(directory, date_fd)

        file_fd = os.open(
            temporary,
            os.O_RDWR
            | os.O_CREAT
            | os.O_EXCL
            | os.O_NOFOLLOW
            | os.O_CLOEXEC,
            0o600,
            dir_fd=date_fd,
        )

        identity = descriptor_identity(file_fd)

        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise OSError("Fichier temporaire non regulier")

        with os.fdopen(file_fd, "r+b", closefd=False) as stream:
            if stream.write(payload) != len(payload):
                raise OSError("Ecriture incomplete")

            stream.flush()
            os.fsync(file_fd)

            stream.seek(0)

            if stream.read() != payload:
                raise OSError("Contenu temporaire incoherent")

        verify_directory_identity(root, root_fd)
        verify_directory_identity(directory, date_fd)

        metadata = os.stat(
            temporary,
            dir_fd=date_fd,
            follow_symlinks=False,
        )

        if (metadata.st_dev, metadata.st_ino) != identity:
            raise OSError("Substitution du fichier temporaire")

        publish_noreplace(
            temporary,
            relative.name,
            source_fd=date_fd,
            destination_fd=date_fd,
        )

        published = True

        metadata = os.stat(
            relative.name,
            dir_fd=date_fd,
            follow_symlinks=False,
        )

        if (metadata.st_dev, metadata.st_ino) != identity:
            raise OSError("Identite du document publie incoherente")

        if read_regular_at(date_fd, relative.name) != payload:
            raise OSError("Contenu publie incoherent")

        verify_directory_identity(root, root_fd)
        verify_directory_identity(directory, date_fd)

        if loader(destination) != document:
            raise OSError("Controle de relecture invalide")

        sync_directory_fd(date_fd)
        sync_directory_fd(root_fd)

        verify_directory_identity(root, root_fd)
        verify_directory_identity(directory, date_fd)

        metadata = os.stat(
            relative.name,
            dir_fd=date_fd,
            follow_symlinks=False,
        )

        if (
            not stat.S_ISREG(metadata.st_mode)
            or (metadata.st_dev, metadata.st_ino) != identity
        ):
            raise OSError("Identite finale du document incoherente")

        if read_regular_at(date_fd, relative.name) != payload:
            raise OSError("Contenu final du document incoherent")

        return destination

    except Exception as original_error:
        if date_fd is not None and identity is not None:
            cleanup_failed_document(
                date_fd,
                relative.name if published else temporary,
                identity,
                original_error,
            )
        raise

    finally:
        if file_fd is not None:
            os.close(file_fd)

        if date_fd is not None:
            os.close(date_fd)

        os.close(root_fd)


def portable_regular(path):
    """Reject Windows junctions, symlinks and non-regular documents."""
    path = Path(path).absolute()
    for component in (path, *path.parents):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Lien ou point de reanalyse interdit")
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Document non regulier")
    return path


def load_document(
    path,
    *,
    deserialize,
    relative_path,
    strict_date=False,
    with_payload=False,
):
    """Read and validate a regular JSON document, optionally with its exact bytes."""

    path = Path(path)

    if path.suffix != ".json":
        raise ValueError("Extension JSON obligatoire")

    if os.name == "nt":
        payload = portable_regular(path).read_bytes()
    else:
        directory_fd = open_directory_chain(path.parent)
        try:
            payload = read_regular_at(directory_fd, path.name)
        finally:
            os.close(directory_fd)

    document = deserialize(payload.decode("utf-8"))

    expected = relative_path(document)

    if path.name != expected.name:
        raise ValueError("Nom de fichier incoherent")

    if strict_date and path.parent.name != expected.parent.name:
        raise ValueError("Date du dossier incoherente")

    return (document,payload) if with_payload else document


def list_documents(root, accepts):
    """List regular JSON files through directory descriptors."""

    root = Path(root)
    paths = []
    if os.name == "nt":
        for path in root.glob("*/*.json"):
            try:
                if accepts(path.name):
                    paths.append(portable_regular(path))
            except (OSError, ValueError):
                continue
        return sorted(paths, reverse=True)

    try:
        root_fd = open_directory_chain(root)
    except (OSError, ValueError):
        return []

    flags = (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | os.O_CLOEXEC
    )

    try:
        for directory in os.listdir(root_fd):
            try:
                directory_fd = os.open(
                    directory,
                    flags,
                    dir_fd=root_fd,
                )
            except OSError:
                continue

            try:
                for name in os.listdir(directory_fd):
                    if not name.endswith(".json"):
                        continue

                    try:
                        metadata = os.stat(
                            name,
                            dir_fd=directory_fd,
                            follow_symlinks=False,
                        )
                    except OSError:
                        continue

                    if (
                        stat.S_ISREG(metadata.st_mode)
                        and accepts(name)
                    ):
                        paths.append(root / directory / name)

            finally:
                os.close(directory_fd)

    finally:
        os.close(root_fd)

    return sorted(paths, reverse=True)
