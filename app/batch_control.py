"""Cooperative cancellation for simulation batches."""

from threading import Event, Lock


class BatchControl:

    def __init__(self):
        self._cancel = Event()
        self._lock = Lock()
        self._finalizing = False

    def request_cancel(self):
        with self._lock:
            if self._finalizing:
                return False
            self._cancel.set()
            return True

    def begin_finalization(self):
        with self._lock:
            self._finalizing = True

    def finalizing(self):
        with self._lock:
            return self._finalizing

    def cancelled(self):
        return self._cancel.is_set()

    def reset(self):
        with self._lock:
            self._cancel.clear()
            self._finalizing = False

    def checkpoint(self):
        if self.cancelled():
            raise InterruptedError(
                "Simulation interrompue par l'utilisateur"
            )

    @property
    def status(self):
        return (
            "ANNULATION DEMANDEE"
            if self.cancelled()
            else "ACTIF"
        )
