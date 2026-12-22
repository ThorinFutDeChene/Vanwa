"""Non-destructive bridge between GUI and simulation engines."""

from time import sleep
from ata import ATACapabilities
from nvme_caps import parse_controller
from core import fixtures, hdd_recipe
from policy import select_method
from native_sim import State
from supervisor import run_supervised


def fixture_capabilities(disk):
    """Synthetic capabilities restricted to exact demo fixtures."""

    if disk not in fixtures():
        return None

    if disk.kind == "SSD":
        return ATACapabilities(
            security_supported=True,
            security_known=True,
            enhanced_erase=True,
            sanitize_supported=True,
            block_erase=True,
            crypto_scramble=True,
            overwrite=True,
        )

    if disk.kind == "NVMe":
        return parse_controller({
            "sanicap": 7,
            "oacs": 2,
            "fna": 4,
            "nn": 1,
        })

    return None


def recipe_decision(disk):
    return select_method(
        disk, fixture_capabilities(disk)
    )


def method_label(disk):
    decision = recipe_decision(disk)

    if decision.allowed:
        return decision.method

    return "Non admissible : " + "; ".join(
        decision.blockers
    )


def execute_recipe(
    disk,
    progress,
    cancelled=lambda: False,
    delay=0.15,
    indeterminate=False,
):
    decision = recipe_decision(disk)

    if not decision.allowed:
        raise RuntimeError(
            "; ".join(decision.blockers)
        )

    from execution_guard import authorize_execution
    authorize_execution(disk)

    if disk.kind == "HDD":
        return hdd_recipe(
            disk, progress, cancelled
        )

    labels = {
        State.PREPARING: "Preparation",
        State.RUNNING: "Effacement simule",
        State.VERIFYING: "Verification simulee",
        State.COMPLETED: "Simulation terminee",
        State.FAILED: "Echec",
        State.CANCELLED: "Annulation",
    }

    def observer(event):
        if event.state not in (
            State.FAILED, State.CANCELLED, State.COMPLETED
        ):
            progress(
                event.percent,
                labels[event.state],
            )

        if event.state not in (
            State.COMPLETED,
            State.FAILED,
            State.CANCELLED,
        ):
            sleep(delay)

    report = run_supervised(
        disk,
        fixture_capabilities(disk),
        observer=observer,
        cancelled=cancelled,
        indeterminate=indeterminate,
    )

    if report.result.state == State.CANCELLED:
        raise InterruptedError(
            report.result.detail
        )

    if not report.successful:
        raise RuntimeError(
            report.error_code
            + " : "
            + report.result.detail
        )

    progress(100, "Simulation terminee")

    return (
        report.result.method
        + " ; "
        + report.result.detail
        + " ; supervision validee"
    )
