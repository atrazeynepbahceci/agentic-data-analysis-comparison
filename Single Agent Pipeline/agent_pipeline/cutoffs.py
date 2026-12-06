"""Cutoff statistics per production line, computed in code: unplanned cutoffs (inkita) by category with their main
reasons and machines, time since the last planned maintenance, and planned cutoffs (planlı duruş) per type against
their planned time. Given to the inkita job so its numbers are exact. The data lines are in Turkish."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from agent_pipeline.shifts import tr_number

# The category mapping of goals/1-inkita.md. Only unplanned cutoffs (is_inkita = 1) are counted in a category:
# in the data the types PB, TK, CD, TE, AÜ, TD, ÜD and ÜH only occur as planned cutoffs, so Method stays 0.
CATEGORIES = {
    "Machine": ("AB", "EB", "EK", "ET", "MB", "PB", "TK"),
    "People": ("CD", "TE", "İ"),
    "Material": ("SK",),
    "Method": ("AÜ", "TD", "ÜD", "ÜH"),
}
CATEGORY_TR = {"Machine": "Makine", "People": "İnsan", "Material": "Malzeme", "Method": "Metot"}
_CATEGORY_OF = {code: name for name, codes in CATEGORIES.items() for code in codes}
TOP_REASONS = 3
NO_MACHINE = "makine kaydı yok"


def category_for(type_id: str) -> str | None:
    return _CATEGORY_OF.get(type_id)


@dataclass(frozen=True)
class TypeStat:
    type_id: str
    description: str
    unplanned: bool  # is_inkita = 1
    count: int
    minutes: float
    avg_target: float | None  # average planned time where one is recorded (> 0)
    over_target: int  # cutoffs that took longer than their planned time
    min_target: float | None = None
    max_target: float | None = None
    zero_target: int = 0  # cutoffs whose planned time is recorded as 0


@dataclass(frozen=True)
class ReasonStat:
    type_id: str
    unplanned: bool
    reason: str
    machine: str  # "" when no machine is recorded
    count: int
    minutes: float
    over_target: int
    with_pm: int  # unplanned cutoffs with a planned maintenance recorded before them (later dates are ignored)
    days_since_pm: float | None  # their average days since that maintenance


def _types(stats) -> str:
    return ", ".join(f"{s.type_id} {s.description} {s.count} inkita / {s.minutes:.0f} dk" for s in stats)


def _top(groups: dict[str, list[ReasonStat]]) -> str:
    totals = sorted(
        ((key, sum(r.count for r in rows), sum(r.minutes for r in rows)) for key, rows in groups.items()),
        key=lambda t: (-t[2], -t[1]),
    )
    return "; ".join(f"{key} {n} inkita / {m:.0f} dk" for key, n, m in totals[:TOP_REASONS])


def _planned_time(s: TypeStat) -> str:
    if s.avg_target:
        if s.min_target and s.max_target and s.min_target != s.max_target:
            planned = f"planlanan {tr_number(s.min_target, 0)}–{tr_number(s.max_target, 0)} dk (ortalama {tr_number(s.avg_target, 1)})"
        else:
            planned = f"planlanan {tr_number(s.avg_target, 1)} dk"
        return f"{planned}, {s.over_target} duruş planlanan süreyi aştı"
    if s.zero_target == s.count:
        return "planlanan süre 0 dk"
    return "planlanan süre kayıtlı değil"


def cutoff_text(stats: list[TypeStat], reasons: list[ReasonStat] = ()) -> str:
    unplanned = [s for s in stats if s.unplanned]
    parts = []
    for name in CATEGORIES:
        members = sorted((s for s in unplanned if category_for(s.type_id) == name), key=lambda s: -s.minutes)
        count, minutes = sum(s.count for s in members), sum(s.minutes for s in members)
        detail = f": {_types(members)}" if members else ""
        parts.append(f"{CATEGORY_TR[name]} {minutes:.0f} dk ({count} inkita{detail})")
    other = [s for s in unplanned if category_for(s.type_id) is None]
    lines = [
        "Precomputed cutoff statistics for this line (computed by the system from ai.vw_fact_cutoff for the period; "
        "use exactly these numbers for the category totals, reasons, machines, maintenance and the planned-cutoff "
        "comparison; give every category, also those with 0; the data lines are already in Turkish: write them in "
        "Turkish, never translate them back to English):",
        "- Plansız duruşlar (inkita, is_inkita = 1) kategorilere göre: " + "; ".join(parts) + ".",
        f"- Toplam inkita: {sum(s.count for s in unplanned)} inkita, {sum(s.minutes for s in unplanned):.0f} dk.",
    ]
    if other:
        lines.append(f"- Dört kategori dışındaki inkita: {_types(other)}.")

    unplanned_reasons = [r for r in reasons if r.unplanned]
    for name in CATEGORIES:
        rows = [r for r in unplanned_reasons if category_for(r.type_id) == name]
        if not rows:
            continue
        by_reason, by_machine = defaultdict(list), defaultdict(list)
        for r in rows:
            by_reason[r.reason or "neden kaydı yok"].append(r)
            by_machine[r.machine or NO_MACHINE].append(r)
        lines.append(
            f"- {CATEGORY_TR[name]} kategorisinin ana nedenleri: {_top(by_reason)}; makineleri: {_top(by_machine)}."
        )
    with_pm = [r for r in unplanned_reasons if r.with_pm and r.days_since_pm is not None]
    if with_pm:
        n = sum(r.with_pm for r in with_pm)
        avg = sum(r.days_since_pm * r.with_pm for r in with_pm) / n
        per_machine = defaultdict(lambda: [0, 0.0])
        for r in with_pm:
            per_machine[r.machine or NO_MACHINE][0] += r.with_pm
            per_machine[r.machine or NO_MACHINE][1] += r.days_since_pm * r.with_pm
        machines = sorted(per_machine.items(), key=lambda kv: -kv[1][0])[:TOP_REASONS]
        lines.append(
            f"- Son planlı bakımdan bu yana geçen süre: son planlı bakım kaydı olan {n} inkitada ortalama "
            f"{tr_number(avg, 1)} gün (makineye göre: "
            + "; ".join(f"{m} {c} inkita, ortalama {tr_number(total / c, 1)} gün" for m, (c, total) in machines) + ")."
        )
    elif unplanned:
        lines.append("- Son planlı bakımdan bu yana geçen süre: hiçbir inkitada son planlı bakım kaydı yok.")

    planned = sorted((s for s in stats if not s.unplanned), key=lambda s: -s.count)
    overrun = defaultdict(list)
    for r in reasons:
        if not r.unplanned and r.over_target:
            overrun[r.type_id].append(r)
    planned_parts = []
    for s in planned:
        text = (f"{s.type_id} {s.description}: {s.count} duruş, {s.minutes:.0f} dk, ortalama "
                f"{tr_number(s.minutes / s.count, 1)} dk, {_planned_time(s)}")
        if overrun.get(s.type_id):
            top = sorted(overrun[s.type_id], key=lambda r: -r.over_target)[:TOP_REASONS]
            text += " (aşma nedenleri: " + "; ".join(f"{r.reason or 'neden kaydı yok'} {r.over_target} kez" for r in top) + ")"
        planned_parts.append(text)
    lines.append("- Planlı duruşlar tiplere göre: " + ("; ".join(planned_parts) or "yok") + ".")
    return "\n".join(lines)


def cutoff_types_sql(project: str, table: str, line: str, start: str, end: str) -> str:
    return f"""
SELECT is_inkita, cutoff_type_id, ANY_VALUE(cutoff_type_desc) AS descr, COUNT(*) AS n,
  SUM(cutoff_minutes) AS minutes, AVG(NULLIF(cutoff_target_minutes, 0)) AS avg_target,
  MIN(NULLIF(cutoff_target_minutes, 0)) AS min_target, MAX(NULLIF(cutoff_target_minutes, 0)) AS max_target,
  COUNTIF(cutoff_target_minutes = 0) AS zero_target,
  COUNTIF(cutoff_target_minutes > 0 AND cutoff_minutes > cutoff_target_minutes) AS over_target
FROM `{project}.{table}`
WHERE production_line_id = '{line}' AND cutoff_date BETWEEN '{start}' AND '{end}'
GROUP BY is_inkita, cutoff_type_id
"""


def cutoff_reasons_sql(project: str, table: str, line: str, start: str, end: str) -> str:
    return f"""
SELECT is_inkita, cutoff_type_id, IFNULL(cutoff_reason, '') AS reason, IFNULL(cutoff_reason_machine, '') AS machine,
  COUNT(*) AS n, SUM(cutoff_minutes) AS minutes,
  COUNTIF(cutoff_target_minutes > 0 AND cutoff_minutes > cutoff_target_minutes) AS over_target,
  COUNTIF(is_inkita = 1 AND last_planned_maintenance <= cutoff_start_date) AS with_pm,
  AVG(IF(is_inkita = 1 AND last_planned_maintenance <= cutoff_start_date,
         DATETIME_DIFF(cutoff_start_date, last_planned_maintenance, HOUR) / 24, NULL)) AS days_since_pm
FROM `{project}.{table}`
WHERE production_line_id = '{line}' AND cutoff_date BETWEEN '{start}' AND '{end}'
GROUP BY is_inkita, cutoff_type_id, reason, machine"""


def _f(value) -> float | None:
    return float(value) if value is not None else None


def type_stat(row) -> TypeStat:
    return TypeStat(
        str(row["cutoff_type_id"]), str(row["descr"] or ""), int(row["is_inkita"] or 0) == 1, int(row["n"]),
        float(row["minutes"] or 0), float(row["avg_target"]) if row["avg_target"] else None, int(row["over_target"] or 0),
        _f(row.get("min_target")), _f(row.get("max_target")), int(row.get("zero_target") or 0),
    )


def reason_stat(row) -> ReasonStat:
    return ReasonStat(
        str(row["cutoff_type_id"]), int(row["is_inkita"] or 0) == 1, str(row["reason"] or ""), str(row["machine"] or ""),
        int(row["n"]), float(row["minutes"] or 0), int(row["over_target"] or 0), int(row["with_pm"] or 0),
        _f(row["days_since_pm"]),
    )
