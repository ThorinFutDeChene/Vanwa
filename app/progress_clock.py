"""Monotonic intervention clock and conservative ETA."""

from time import monotonic
from math import isfinite


def format_duration(seconds):
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)

    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class ProgressClock:

    def __init__(self, clock=monotonic):
        self.clock = clock
        self.started = None
        self.ended = None
        self.percent = None
        self.anchor = None
        self.anchor_percent = None
        self.last_change = None
        self.rate = None

    def start(self):
        self.started = self.clock()
        self.ended = None
        self.percent = None
        self.anchor = None
        self.anchor_percent = None
        self.last_change = None
        self.rate = None

    @property
    def elapsed(self):
        if self.started is None:
            return 0

        end = (
            self.ended
            if self.ended is not None
            else self.clock()
        )

        return max(0, end - self.started)

    def update(self, percent):
        if self.started is None or self.ended is not None:
            return

        if percent is not None and (
            type(percent) not in (int, float)
            or not isfinite(percent)
            or not 0 <= percent <= 100
        ):
            raise ValueError("Progression invalide")

        now = self.clock()
        previous = self.percent
        self.percent = percent

        if (
            percent is None
            or previous is None
            or percent < previous
        ):
            self.anchor = (
                now if percent is not None else None
            )
            self.anchor_percent = percent
            self.last_change = None
            self.rate = None
            return

        if percent > previous:
            self.last_change = now

            if self.anchor is None:
                self.anchor = now
                self.anchor_percent = percent
                return

            duration = now - self.anchor
            delta = percent - self.anchor_percent

            if duration >= 5 and delta >= 5:
                self.rate = delta / duration

    @property
    def remaining(self):
        if (
            self.started is None
            or self.ended is not None
            or self.percent is None
            or not 5 <= self.percent < 100
            or self.rate is None
            or self.rate <= 0
            or self.last_change is None
        ):
            return None

        if self.clock() - self.last_change > 15:
            return None

        estimate = (100 - self.percent) / self.rate

        if not isfinite(estimate):
            return None

        return max(1, round(estimate))

    def stop(self):
        if self.started is not None and self.ended is None:
            self.ended = self.clock()

    def display(self, estimate_allowed=False):
        elapsed = format_duration(self.elapsed)

        if self.ended is not None:
            return f"Durée totale : {elapsed}"

        remaining = (
            self.remaining if estimate_allowed else None
        )

        eta = (
            format_duration(remaining)
            if remaining is not None
            else "Non disponible"
        )

        return (
            f"Temps écoulé : {elapsed}\n"
            f"Temps restant estimé : {eta}"
        )
