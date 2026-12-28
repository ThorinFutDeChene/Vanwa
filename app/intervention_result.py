"""Independent, non-destructive intervention finalization."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class InterventionResult:

    records: tuple
    recap_path: Path | None = None
    recap_error: str = ""
    internal_error: str = ""
    unresolved: tuple = ()

    def __post_init__(self):
        object.__setattr__(
            self, "records", tuple(self.records)
        )

        object.__setattr__(
            self, "unresolved", tuple(self.unresolved)
        )

        if not isinstance(self.internal_error, str):
            raise ValueError("Erreur interne invalide")

        if self.unresolved and not self.internal_error:
            raise ValueError("Supports sans résultat non justifiés")

        if not self.records and not self.internal_error:
            raise ValueError("Aucun support traité")

        paths = set()

        for disk, outcome in self.records:
            if disk.path in paths:
                raise ValueError("Support dupliqué")

            paths.add(disk.path)

            if outcome.technical_result not in (
                "SIMULATION", "SUCCÈS", "ÉCHEC", "ANNULATION", "BLOQUÉ", "INDÉTERMINÉ"
            ):
                raise ValueError("Résultat technique invalide")

        for disk in self.unresolved:
            if disk.path in paths:
                raise ValueError("Support dupliqué")
            paths.add(disk.path)

        if not isinstance(self.recap_error, str):
            raise ValueError("Erreur récapitulative invalide")

        if self.recap_path is not None:
            object.__setattr__(
                self, "recap_path", Path(self.recap_path)
            )

        if self.recap_path is not None and self.recap_error:
            raise ValueError("Résultat récapitulatif contradictoire")

        if not self.recap_required and (
            self.recap_path is not None or self.recap_error
        ):
            raise ValueError("Récapitulatif non requis")

        if self.recap_required and (
            self.recap_path is None and not self.recap_error
        ):
            object.__setattr__(
                self,
                "recap_error",
                "Récapitulatif obligatoire non enregistré",
            )

    @property
    def total(self):
        return len(self.records) + len(self.unresolved)

    @property
    def unresolved_count(self):
        return len(self.unresolved)

    @property
    def processed(self):
        return len(self.records)

    @property
    def technical_success(self):
        return sum(
            outcome.technical_result in ("SIMULATION", "SUCCÈS")
            for _, outcome in self.records
        )

    @property
    def technical_failure(self):
        return sum(
            outcome.technical_result in ("ÉCHEC", "BLOQUÉ", "INDÉTERMINÉ")
            for _, outcome in self.records
        )

    @property
    def cancelled(self):
        return sum(
            outcome.technical_result == "ANNULATION"
            for _, outcome in self.records
        )

    @property
    def exported(self):
        return sum(
            outcome.exported
            for _, outcome in self.records
        )

    @property
    def export_failed(self):
        return self.processed - self.exported

    @property
    def successful_supports(self):
        return sum(
            outcome.successful
            for _, outcome in self.records
        )

    @property
    def recap_required(self):
        return self.total > 1

    @property
    def recap_exported(self):
        return (
            self.recap_required
            and self.recap_path is not None
            and not self.recap_error
        )

    @property
    def recap_failed(self):
        return self.recap_required and not self.recap_exported

    @property
    def successful(self):
        return (
            self.total > 0
            and not self.internal_error
            and self.successful_supports == self.total
            and not self.recap_failed
        )

    @property
    def status(self):
        if self.internal_error:
            return "INTERNAL_ERROR"

        if self.technical_failure:
            return "FAILED"

        if self.export_failed or self.recap_failed:
            return "EXPORT_FAILED"

        if self.cancelled:
            return "CANCELLED"

        if self.successful:
            return "SUCCESS"

        return "FAILED"

    @property
    def final_percent(self):
        if self.successful:
            return 100

        total_capacity = (
            sum(disk.size for disk, _ in self.records)
            + sum(disk.size for disk in self.unresolved)
        )

        if total_capacity <= 0:
            return 0

        completed_capacity = sum(
            disk.size
            for disk, outcome in self.records
            if outcome.successful
        )

        return min(
            99,
            100 * completed_capacity / total_capacity,
        )


def pending_percent(percent):
    """Reserve 100 percent for validated finalization."""

    from math import isfinite

    if percent is None:
        return None

    if (
        type(percent) not in (int, float)
        or not isfinite(percent)
        or not 0 <= percent <= 100
    ):
        raise ValueError("Progression invalide")

    return min(percent, 99)
