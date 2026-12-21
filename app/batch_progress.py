"""Capacity-weighted simulation progress."""

from dataclasses import dataclass
from math import isfinite


@dataclass
class SupportProgress:
    size: int
    percent: float | None = 0
    state: str = "EN ATTENTE"


class BatchProgress:

    TERMINAL = {
        "TERMINE",
        "ECHEC",
        "ANNULE",
    }

    def __init__(self, disks):
        disks = list(disks)

        if not disks:
            raise ValueError("Aucun support")

        self.supports = {}

        for disk in disks:
            if disk.size <= 0:
                raise ValueError("Capacite invalide")

            if disk.path in self.supports:
                raise ValueError("Support duplique")

            self.supports[disk.path] = SupportProgress(
                disk.size
            )

    def update(self, path, percent):
        support = self.supports[path]

        if support.state in self.TERMINAL:
            raise RuntimeError("Support deja termine")

        if percent is not None:
            if (
                type(percent) not in (int, float)
                or not isfinite(percent)
                or not 0 <= percent <= 100
            ):
                raise ValueError("Progression invalide")

            percent = min(percent, 99)

            if (
                support.percent is not None
                and percent < support.percent
            ):
                raise ValueError("Progression retrograde")

        support.percent = percent
        support.state = "EN COURS"

    def finish(self, path, state):
        if state not in self.TERMINAL:
            raise ValueError("Etat terminal invalide")

        support = self.supports[path]

        if support.state in self.TERMINAL:
            raise RuntimeError("Support deja termine")

        support.state = state
        support.percent = (
            100 if state == "TERMINE" else 0
        )

    @property
    def global_percent(self):
        if any(
            s.percent is None
            for s in self.supports.values()
        ):
            return None

        total = sum(
            s.size for s in self.supports.values()
        )

        return sum(
            s.size * s.percent
            for s in self.supports.values()
        ) / total

    @property
    def successful(self):
        return all(
            s.state == "TERMINE"
            for s in self.supports.values()
        )

    @property
    def finished(self):
        return all(
            s.state in self.TERMINAL
            for s in self.supports.values()
        )

    def snapshot(self):
        return tuple(
            (path, s.percent, s.state)
            for path, s in self.supports.items()
        )
