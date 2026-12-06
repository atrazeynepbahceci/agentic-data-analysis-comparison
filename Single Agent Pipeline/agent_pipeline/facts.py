"""Everything precomputed for one production line, loaded once when the line starts: its shifts with production,
cutoff statistics and reasons, inkita per product, and the line's targets. Each job gets the parts of its topic."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from agent_pipeline.cutoffs import ReasonStat, TypeStat, cutoff_reasons_sql, cutoff_text, cutoff_types_sql, reason_stat, type_stat
from agent_pipeline.duos import Duo, duo_text, find_duos
from agent_pipeline.rankings import ProductCutoffs, product_cutoffs_sql, rankings_text
from agent_pipeline.shifts import Shift

logger = logging.getLogger(__name__)

SHIFT_TABLE = "ai.vw_production_summary_shift_ai"
CUTOFF_TABLE = "ai.vw_fact_cutoff"


@dataclass
class LineFacts:
    shifts: list[Shift]
    cutoff_types: list[TypeStat]
    iskarta_target: float | None = None
    weight_target: float | None = None
    reasons: list[ReasonStat] = field(default_factory=list)
    product_cutoffs: list[ProductCutoffs] = field(default_factory=list)
    product_names: dict[str, str] = field(default_factory=dict)
    _duos: dict = field(default_factory=dict, repr=False, compare=False)  # topic -> duos, computed once

    @property
    def cutoffs(self) -> int:
        return sum(t.count for t in self.cutoff_types)

    def has_data(self, topic: str) -> bool:
        return self.cutoffs > 0 if topic == "ink" else bool(self.shifts)

    def duos(self, topic: str) -> dict[str, list[Duo]]:
        """The duos given to the model: "improve" for every topic, also "increase" for ıskarta."""
        if topic not in self._duos:
            modes = ("improve", "increase") if topic == "isk" else ("improve",)
            self._duos[topic] = {mode: find_duos(self.shifts, topic, mode) for mode in modes}
        return self._duos[topic]

    def duo_text(self, topic: str) -> str:
        return duo_text(self.duos(topic), topic)

    def goal_text(self, topic: str) -> str:
        """Everything precomputed for a job of *topic*."""
        target = {"isk": self.iskarta_target, "ag": self.weight_target}.get(topic)
        parts = [rankings_text(topic, self.shifts, self.product_cutoffs, self.product_names, target), self.duo_text(topic)]
        if topic == "ink":
            parts.insert(0, cutoff_text(self.cutoff_types, self.reasons))
        return "\n\n".join(parts)


def _mean(values) -> float | None:
    values = [float(v) for v in values if v is not None]
    return sum(values) / len(values) if values else None


def load_line_facts(client, project: str, line: str, *, start: str, end: str, timeout: float,
                    product_names: dict[str, str] | None = None) -> LineFacts | None:
    """One line's precomputed inputs (4 queries); None when a query fails (the line then runs without them)."""
    shifts_sql = f"""
WITH cut AS (
  SELECT shift_id, SUM(cutoff_minutes) AS inkita_minutes
  FROM `{project}.{CUTOFF_TABLE}`
  WHERE production_line_id = '{line}' AND is_inkita = 1 AND cutoff_date BETWEEN '{start}' AND '{end}'
  GROUP BY shift_id
)
SELECT ARRAY(SELECT DISTINCT e FROM UNNEST(s.list_of_employee) AS e) AS employees,
  ARRAY(SELECT DISTINCT p FROM UNNEST(s.list_of_product) AS p) AS products,
  IFNULL(s.iskarta_kg, 0) AS iskarta_kg, s.total_production_kg,
  IFNULL(s.weight_deviation_kg, 0) AS weight_deviation_kg, IFNULL(s.validated_production_kg, 0) AS validated_production_kg,
  IFNULL(c.inkita_minutes, 0) AS inkita_minutes,
  s.iskarta_production_line_target AS iskarta_target, s.weight_deviation_production_line_target AS weight_target
FROM `{project}.{SHIFT_TABLE}` AS s LEFT JOIN cut AS c USING (shift_id)
WHERE s.production_line_id = '{line}' AND s.shift_date BETWEEN '{start}' AND '{end}' AND s.total_production_kg > 0"""
    try:
        rows = list(client.query(shifts_sql).result(timeout=timeout))
        shifts = [
            Shift(
                tuple(r["employees"] or ()), float(r["iskarta_kg"]), float(r["total_production_kg"]),
                float(r["weight_deviation_kg"]), float(r["validated_production_kg"]), float(r["inkita_minutes"]),
                tuple(r.get("products") or ()),
            )
            for r in rows
        ]
        types = [type_stat(r) for r in client.query(
            cutoff_types_sql(project, CUTOFF_TABLE, line, start, end)).result(timeout=timeout)]
        reasons = [reason_stat(r) for r in client.query(
            cutoff_reasons_sql(project, CUTOFF_TABLE, line, start, end)).result(timeout=timeout)]
        products = [ProductCutoffs(str(r["product_id"]), int(r["n"]), float(r["minutes"] or 0)) for r in client.query(
            product_cutoffs_sql(project, CUTOFF_TABLE, line, start, end)).result(timeout=timeout)]
    except Exception as e:  # these are extras; the line still runs without them
        logger.warning("line %s: cannot load the shifts and cutoffs (%s); precomputed figures are left out", line, e)
        return None
    facts = LineFacts(
        shifts, types, _mean(r.get("iskarta_target") for r in rows), _mean(r.get("weight_target") for r in rows),
        reasons, products, product_names or {},
    )
    logger.info("line %s: %d production shifts, %d cutoffs loaded", line, len(shifts), facts.cutoffs)
    return facts
