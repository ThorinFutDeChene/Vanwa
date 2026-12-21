"""ATA/NVMe simulation engine. No physical device access."""

from dataclasses import dataclass
from enum import Enum
from typing import Optional
from policy import select_method


class State(str, Enum):
    PREPARING = "PREPARING"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class Event:
    state: State
    percent: Optional[float]
    message: str


@dataclass(frozen=True)
class Result:
    state: State
    method: str
    detail: str
    simulation: bool = True
    physical_verified: bool = False

    @property
    def successful(self):
        return self.state == State.COMPLETED


def simulate_native(
    disk,
    capabilities,
    progress=lambda event: None,
    cancelled=lambda: False,
    fail_at=None,
    indeterminate=False,
):
    """Run a deterministic synthetic scenario."""

    if disk.kind not in ("SSD", "NVMe"):
        raise ValueError("Technologie native non admissible")

    decision = select_method(disk, capabilities)

    if not decision.allowed:
        detail = "; ".join(decision.blockers)
        progress(Event(State.FAILED, None, detail))
        return Result(State.FAILED, "", detail)

    method = decision.method

    def emit(state, percent, message):
        progress(Event(state, percent, message))

    def stop():
        if cancelled():
            emit(
                State.CANCELLED,
                None,
                "Simulation interrompue",
            )
            return Result(
                State.CANCELLED,
                method,
                "Aucun effacement physique",
            )

        return None

    def failure(state):
        if fail_at == state:
            emit(
                State.FAILED,
                None,
                "Anomalie simulee : " + state.value,
            )
            return Result(
                State.FAILED,
                method,
                "Echec simule : " + state.value,
            )

        return None

    emit(State.PREPARING, 0, "Preparation simulee")

    result = stop() or failure(State.PREPARING)
    if result:
        return result

    for percent in range(5, 95, 5):
        result = stop() or failure(State.RUNNING)

        if result:
            return result

        emit(
            State.RUNNING,
            None if indeterminate else percent,
            method + " - simulation",
        )

    result = stop() or failure(State.VERIFYING)

    if result:
        return result

    emit(
        State.VERIFYING,
        None if indeterminate else 95,
        "Verification du resultat simule",
    )

    result = stop()

    if result:
        return result

    emit(
        State.COMPLETED,
        100,
        "Simulation terminee",
    )

    return Result(
        State.COMPLETED,
        method,
        "Scenario valide ; aucun disque physique efface",
    )
