"""A production line's shift as used by the precomputed figures (duos, rankings), and the job → topic mapping."""
from __future__ import annotations

from dataclasses import dataclass

_TOPICS = {"inkita": "ink", "iskarta": "isk", "agir-gitme": "ag"}


def topic_for(job_name: str) -> str | None:
    """"2-iskarta" -> "isk"; None for a job without a topic."""
    return _TOPICS.get(job_name.split("-", 1)[-1])


@dataclass(frozen=True)
class Shift:
    employees: tuple[str, ...]  # personnel ids, distinct
    iskarta_kg: float
    production_kg: float
    weight_deviation_kg: float
    validated_kg: float
    inkita_minutes: float
    products: tuple[str, ...] = ()  # product ids, distinct

    def measure(self, topic: str) -> tuple[float, float]:
        """(numerator, denominator) of the topic's ratio for this shift; inkita is minutes per shift."""
        if topic == "ink":
            return self.inkita_minutes, 1.0
        if topic == "isk":
            return self.iskarta_kg, self.production_kg
        return self.weight_deviation_kg, self.validated_kg + self.weight_deviation_kg


def tr_number(value: float, decimals: int) -> str:
    """Turkish decimal comma: 4.34 -> '4,34'."""
    return f"{value:.{decimals}f}".replace(".", ",")


def tr_percent(fraction: float, decimals: int) -> str:
    """0.0434 -> '%4,34'."""
    return "%" + tr_number(fraction * 100, decimals)
