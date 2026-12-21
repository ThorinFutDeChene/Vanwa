"""Cooperative cancellation for simulation batches."""

from threading import Event


class BatchControl:

    def __init__(self):
        self._cancel = Event()

    def request_cancel(self):
        self._cancel.set()

    def cancelled(self):
        return self._cancel.is_set()

    def reset(self):
        self._cancel.clear()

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
