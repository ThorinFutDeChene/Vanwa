"""Qualification of concurrent and interrupted document writes."""

import json
import multiprocessing
import os
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import document_storage as storage

RELATIVE = Path("2026-12-22/VANWA-TEST.json")


def validate(root):
    root.mkdir(parents=True, exist_ok=True)
    return root


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(root, document, relative=RELATIVE):
    payload = json.dumps(document).encode("utf-8")

    return storage.save_document(
        root,
        relative,
        payload,
        document,
        validate_destination=validate,
        loader=load,
    )


def concurrent_writer(root, number, barrier, results):
    document = {
        "writer": number,
        "simulation": True,
    }

    try:
        barrier.wait(timeout=15)
        save(root, document)
        results.put(("success", number))
    except FileExistsError:
        results.put(("exists", number))
    except Exception as error:
        results.put(("error", repr(error)))


def interrupted_writer(root):
    def interrupted_publication(*args, **kwargs):
        os._exit(73)

    with patch.object(
        storage,
        "publish_noreplace",
        side_effect=interrupted_publication,
    ):
        save(root, {"simulation": True})


class DocumentWriteQualificationTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name) / "certificat"
        self.root.mkdir()

        self.destination = self.root / RELATIVE
        self.document = {"simulation": True}

    def stop_process(self, process):
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)

    def test_concurrent_processes_single_winner(self):
        context = multiprocessing.get_context("spawn")
        count = 8

        barrier = context.Barrier(count)
        results = context.Queue()

        self.addCleanup(results.close)

        processes = [
            context.Process(
                target=concurrent_writer,
                args=(self.root, number, barrier, results),
            )
            for number in range(count)
        ]

        for process in processes:
            process.start()
            self.addCleanup(self.stop_process, process)

        outcomes = [
            results.get(timeout=25)
            for _ in processes
        ]

        for process in processes:
            process.join(timeout=10)
            self.assertEqual(process.exitcode, 0)

        winners = [
            number for status, number in outcomes
            if status == "success"
        ]

        collisions = [
            number for status, number in outcomes
            if status == "exists"
        ]

        self.assertEqual(len(winners), 1, outcomes)
        self.assertEqual(len(collisions), count - 1, outcomes)

        self.assertEqual(
            load(self.destination)["writer"],
            winners[0],
        )

        self.assertEqual(
            storage.list_pending_documents(self.root),
            (),
        )

    def test_interruption_before_publication(self):
        context = multiprocessing.get_context("spawn")

        process = context.Process(
            target=interrupted_writer,
            args=(self.root,),
        )

        process.start()
        self.addCleanup(self.stop_process, process)
        process.join(timeout=15)

        self.assertEqual(process.exitcode, 73)
        self.assertFalse(self.destination.exists())

        pending = storage.list_pending_documents(self.root)

        self.assertEqual(len(pending), 1)
        self.assertEqual(load(pending[0]), self.document)

    def test_recovery_after_interruption(self):
        context = multiprocessing.get_context("spawn")

        process = context.Process(
            target=interrupted_writer,
            args=(self.root,),
        )

        process.start()
        self.addCleanup(self.stop_process, process)
        process.join(timeout=15)

        self.assertEqual(process.exitcode, 73)

        pending = storage.list_pending_documents(self.root)
        self.assertEqual(len(pending), 1)

        before = pending[0].read_bytes()

        save(self.root, self.document)

        self.assertEqual(load(self.destination), self.document)
        self.assertEqual(pending[0].read_bytes(), before)

    def test_existing_document_survives_interruption(self):
        previous = RELATIVE.with_name("VANWA-PREVIOUS.json")
        previous_path = save(
            self.root,
            {"previous": True},
            previous,
        )

        before = previous_path.read_bytes()

        context = multiprocessing.get_context("spawn")

        process = context.Process(
            target=interrupted_writer,
            args=(self.root,),
        )

        process.start()
        self.addCleanup(self.stop_process, process)
        process.join(timeout=15)

        self.assertEqual(process.exitcode, 73)
        self.assertEqual(previous_path.read_bytes(), before)

    def test_substitution_during_publication(self):
        original = storage.publish_noreplace

        def substitute(source, destination, **kwargs):
            directory_fd = kwargs["source_fd"]

            os.rename(
                source,
                "original-preserved.tmp",
                src_dir_fd=directory_fd,
                dst_dir_fd=directory_fd,
            )

            fd = os.open(
                source,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
                dir_fd=directory_fd,
            )

            try:
                os.write(fd, b"Replacement")
            finally:
                os.close(fd)

            return original(source, destination, **kwargs)

        with patch.object(
            storage,
            "publish_noreplace",
            side_effect=substitute,
        ):
            with self.assertRaises(OSError):
                save(self.root, self.document)

        self.assertEqual(
            self.destination.read_bytes(),
            b"Replacement",
        )

    def test_final_content_modified_after_sync(self):
        original = storage.sync_directory_fd

        def modify(fd):
            original(fd)

            if self.destination.exists():
                self.destination.write_bytes(b"Corrupted")

        with patch.object(
            storage,
            "sync_directory_fd",
            side_effect=modify,
        ):
            with self.assertRaises(OSError):
                save(self.root, self.document)

    def test_final_identity_replaced_after_sync(self):
        original = storage.sync_directory_fd
        replaced = False

        def replace(fd):
            nonlocal replaced

            original(fd)

            if self.destination.exists() and not replaced:
                replaced = True

                self.destination.rename(
                    self.destination.with_suffix(".original")
                )

                self.destination.write_bytes(b"Protected")

        with patch.object(
            storage,
            "sync_directory_fd",
            side_effect=replace,
        ):
            with self.assertRaises(OSError):
                save(self.root, self.document)

        self.assertEqual(
            self.destination.read_bytes(),
            b"Protected",
        )

    def test_previous_document_preserved_after_failure(self):
        previous = RELATIVE.with_name("VANWA-PREVIOUS.json")

        previous_path = save(
            self.root,
            {"previous": True},
            previous,
        )

        before = previous_path.read_bytes()

        with patch.object(
            storage,
            "publish_noreplace",
            side_effect=OSError("Publication failed"),
        ):
            with self.assertRaises(OSError):
                save(self.root, self.document)

        self.assertEqual(previous_path.read_bytes(), before)
        self.assertFalse(self.destination.exists())

    def test_final_content_matches_exact_payload(self):
        document = {
            "client": "Thorinux Systems",
            "simulation": True,
            "description": "Qualification documentaire",
        }

        path = save(self.root, document)

        self.assertEqual(
            path.read_bytes(),
            json.dumps(document).encode("utf-8"),
        )

    def test_success_without_pending_files(self):
        save(self.root, self.document)

        self.assertEqual(
            storage.list_pending_documents(self.root),
            (),
        )


if __name__ == "__main__":
    unittest.main()
