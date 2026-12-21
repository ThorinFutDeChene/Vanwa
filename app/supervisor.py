"""Simulation supervision and result validation."""

from dataclasses import dataclass
from math import isfinite
from time import monotonic

from native_sim import State, Event, Result, simulate_native


TERMINAL = {
    State.COMPLETED,
    State.FAILED,
    State.CANCELLED,
}

TRANSITIONS = {
    None: {
        State.PREPARING,
        State.FAILED,
    },
    State.PREPARING: {
        State.RUNNING,
        State.FAILED,
        State.CANCELLED,
    },
    State.RUNNING: {
        State.RUNNING,
        State.VERIFYING,
        State.FAILED,
        State.CANCELLED,
    },
    State.VERIFYING: {
        State.COMPLETED,
        State.FAILED,
        State.CANCELLED,
    },
}


class SupervisionError(RuntimeError):
    pass


@dataclass(frozen=True)
class JournalEntry:
    elapsed: float
    event: Event


@dataclass(frozen=True)
class Report:
    result: Result
    journal: tuple
    duration: float
    error_code: str = ""

    @property
    def successful(self):
        return (
            self.result.successful
            and self.result.simulation
            and not self.result.physical_verified
            and not self.error_code
        )


class Supervisor:

    def __init__(
        self,
        timeout=120,
        clock=monotonic,
        observer=lambda event: None,
    ):
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("Delai invalide")

        self.timeout = timeout
        self.clock = clock
        self.observer = observer
        self.started = clock()
        self.state = None
        self.last_percent = None
        self.journal = []

    @property
    def elapsed(self):
        return max(0.0, self.clock() - self.started)

    def check_timeout(self):
        if self.elapsed >= self.timeout:
            raise TimeoutError("Delai de supervision depasse")

    def accept(self, event):
        self.check_timeout()

        if not isinstance(event, Event):
            raise SupervisionError("Evenement invalide")

        if event.state not in TRANSITIONS.get(
            self.state, set()
        ):
            raise SupervisionError(
                "Transition interdite : "
                + str(self.state)
                + " -> "
                + str(event.state)
            )

        percent = event.percent

        if percent is not None:
            if (
                type(percent) not in (int, float)
                or not isfinite(percent)
                or not 0 <= percent <= 100
            ):
                raise SupervisionError(
                    "Pourcentage invalide"
                )

            if (
                self.last_percent is not None
                and percent < self.last_percent
            ):
                raise SupervisionError(
                    "Regression de progression"
                )

        if event.state == State.COMPLETED:
            if percent != 100:
                raise SupervisionError(
                    "Fin sans progression complete"
                )
        elif percent == 100:
            raise SupervisionError(
                "Progression complete prematuree"
            )

        if percent is not None:
            self.last_percent = percent

        self.state = event.state

        self.journal.append(
            JournalEntry(self.elapsed, event)
        )

        self.observer(event)

    def validate_result(self, result):
        self.check_timeout()

        if not isinstance(result, Result):
            raise SupervisionError("Resultat invalide")

        if result.state not in TERMINAL:
            raise SupervisionError("Resultat non terminal")

        if result.state != self.state:
            raise SupervisionError(
                "Resultat incompatible avec le journal"
            )

        if not result.simulation:
            raise SupervisionError(
                "Operation physique interdite"
            )

        if result.physical_verified:
            raise SupervisionError(
                "Verification physique non autorisee"
            )

        if result.successful and not result.method:
            raise SupervisionError(
                "Methode absente du resultat"
            )

        return result

    def failure(self, method, code, detail):
        event = Event(State.FAILED, None, detail)

        self.state = State.FAILED
        self.journal.append(
            JournalEntry(self.elapsed, event)
        )

        try:
            self.observer(event)
        except Exception:
            pass

        return Report(
            Result(State.FAILED, method, detail),
            tuple(self.journal),
            self.elapsed,
            code,
        )


def run_supervised(
    disk,
    capabilities,
    observer=lambda event: None,
    cancelled=lambda: False,
    timeout=120,
    clock=monotonic,
    engine=simulate_native,
    **options,
):
    supervisor = Supervisor(
        timeout=timeout,
        clock=clock,
        observer=observer,
    )

    method = ""

    def check_cancelled():
        supervisor.check_timeout()
        return cancelled()

    try:
        result = engine(
            disk,
            capabilities,
            progress=supervisor.accept,
            cancelled=check_cancelled,
            **options,
        )

        if isinstance(result, Result):
            method = result.method

        supervisor.validate_result(result)

        code = {
            State.COMPLETED: "",
            State.FAILED: "ENGINE_FAILED",
            State.CANCELLED: "CANCELLED",
        }[result.state]

        return Report(
            result,
            tuple(supervisor.journal),
            supervisor.elapsed,
            code,
        )

    except TimeoutError as exc:
        return supervisor.failure(
            method, "TIMEOUT", str(exc)
        )

    except SupervisionError as exc:
        return supervisor.failure(
            method, "INVALID_STATE", str(exc)
        )

    except Exception as exc:
        return supervisor.failure(
            method,
            "ENGINE_EXCEPTION",
            type(exc).__name__ + ": " + str(exc),
        )
