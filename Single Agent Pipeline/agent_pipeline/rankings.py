"""Product and employee rankings per production line, computed in code: who and what is highest (and lowest for
weight deviation), per full personnel id (two people sharing the last 3 digits are never added up), with ties and
products without a name kept, and which items are above the line's target and so get a proposal."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from agent_pipeline.shifts import Shift, tr_number, tr_percent

MIN_RANK_SHIFTS = 5
TOP_N = 5
MAX_LISTED = 15  # longer proposal lists end with "ve N ... daha"
_DECIMALS = {"isk": 2, "ag": 4}


@dataclass(frozen=True)
class Ranked:
    key: str  # personnel id or product id
    shifts: int
    num: float
    den: float

    @property
    def value(self) -> float:
        return self.num / self.den


@dataclass(frozen=True)
class ProductCutoffs:
    """Unplanned cutoffs whose previous product (the one running when the line stopped) is *product_id*."""

    product_id: str
    count: int
    minutes: float


def rank(shifts: list[Shift], topic: str, kind: str) -> list[Ranked]:
    """Employees or products, highest ratio first (inkita: minutes per shift), over the shifts they appear in."""
    totals = defaultdict(lambda: [0, 0.0, 0.0])
    for s in shifts:
        num, den = s.measure(topic)
        for key in (s.employees if kind == "employees" else s.products):
            t = totals[key]
            t[0] += 1
            t[1] += num
            t[2] += den
    ranked = [Ranked(k, n, num, den) for k, (n, num, den) in totals.items() if n >= MIN_RANK_SHIFTS and den > 0]
    return sorted(ranked, key=lambda r: (-r.value, -r.shifts, r.key))


def top_with_ties(items: list, n: int, shown: Callable[[object], str]) -> list:
    """The first *n* items plus every following item that shows the same value as the n-th."""
    if len(items) <= n:
        return list(items)
    last = shown(items[n - 1])
    return list(items[:n]) + [i for i in items[n:] if shown(i) == last]


def _operator(personnel_id: str) -> str:
    return f"OPERATOR{personnel_id[-3:]}"


class _Labels:
    def __init__(self, names: dict[str, str]):
        self.names = names

    def product(self, product_id: str) -> str:
        name = self.names.get(product_id)
        return f"{name} ({product_id})" if name else f"adı kayıtlı olmayan ürün ({product_id})"


def _ratio_list(items: list[Ranked], label: Callable[[str], str], decimals: int, limit: int | None = None) -> str:
    shown = items if limit is None else items[:limit]
    text = "; ".join(f"{label(r.key)} {tr_percent(r.value, decimals)} ({r.shifts} vardiya)" for r in shown)
    if limit is not None and len(items) > limit:
        text += f"; ve {len(items) - limit} tane daha"
    return text or "yok"


def _line_ratio(shifts: list[Shift], topic: str) -> float | None:
    num = sum(s.measure(topic)[0] for s in shifts)
    den = sum(s.measure(topic)[1] for s in shifts)
    return num / den if den else None


def rankings_text(topic: str, shifts: list[Shift], product_cutoffs: list[ProductCutoffs], names: dict[str, str],
                  target: float | None) -> str:
    labels = _Labels(names or {})
    lines = [
        "Precomputed rankings for this line (computed by the system; only shifts with production; an item needs at "
        f"least {MIN_RANK_SHIFTS} shifts; employees are ranked per full personnel id, so two entries with the same "
        "OPERATOR code are different people: never add them up; tied items are all listed). Use these lists for "
        "every 'highest/lowest/most' claim about products and employees and for which items get a proposal; the "
        "data lines are already in Turkish: write them in Turkish:",
    ]
    if topic == "ink":
        products = sorted(product_cutoffs, key=lambda p: (-p.minutes, -p.count, p.product_id))
        products = top_with_ties(products, TOP_N, lambda p: f"{p.minutes:.0f}")
        lines.append(
            "- En çok inkita süresi olan ürünler (duruş anında üretilen ürün): "
            + ("; ".join(f"{labels.product(p.product_id)} {p.minutes:.0f} dk ({p.count} inkita)" for p in products) or "yok")
            + "."
        )
        employees = top_with_ties(rank(shifts, "ink", "employees"), TOP_N, lambda r: tr_number(r.value, 1))
        lines.append(
            "- Vardiya başına en çok inkita süresi olan çalışanlar: "
            + ("; ".join(f"{_operator(r.key)} vardiya başına {tr_number(r.value, 1)} dk ({r.shifts} vardiya)"
                         for r in employees) or "yok")
            + "."
        )
        return "\n".join(lines)

    decimals = _DECIMALS[topic]
    pct = lambda r: tr_percent(r.value, decimals)  # noqa: E731
    name = "ıskarta" if topic == "isk" else "ağır gitme"
    overall = _line_ratio(shifts, topic)
    if overall is not None:
        if target:
            side = "üzerinde" if abs(overall) > target else "altında"
            subject = "mutlak değeri hedefin" if topic == "ag" else "hedefin"
            lines.append(f"- Hattın genel {name} oranı: {tr_percent(overall, decimals)} (hedef {tr_percent(target, decimals)}; "
                         f"{subject} {side}).")
        else:
            lines.append(f"- Hattın genel {name} oranı: {tr_percent(overall, decimals)} (hedef kayıtlı değil).")
    products, employees = rank(shifts, topic, "products"), rank(shifts, topic, "employees")
    for kind, items, label in (("ürünler", products, labels.product), ("çalışanlar", employees, _operator)):
        top = top_with_ties([r for r in items if topic == "isk" or r.value > 0], TOP_N, pct)
        lines.append(f"- En yüksek {name} oranlı {kind}: {_ratio_list(top, label, decimals)}.")
        if topic == "ag":
            lowest = top_with_ties(sorted((r for r in items if r.value < 0), key=lambda r: (r.value, -r.shifts)), TOP_N, pct)
            lines.append(f"- En düşük (negatif) {name} oranlı {kind}: {_ratio_list(lowest, label, decimals)}.")
    if not target:
        lines.append("- Hedef kayıtlı olmadığı için hedefe dayalı öneri verilmez.")
        return "\n".join(lines)
    if topic == "isk":
        for kind, items, label, proposal in (("ürünler", products, labels.product, "spekt"),
                                             ("çalışanlar", employees, _operator, "eğitim")):
            above = [r for r in items if r.value > target]
            lines.append(f"- Hedefin üzerindeki {kind} ({proposal} önerisi yalnızca bunlar için): "
                         f"{_ratio_list(above, label, decimals, MAX_LISTED)}.")
    else:
        for kind, items, label in (("ürünler", products, labels.product), ("çalışanlar", employees, _operator)):
            positive = [r for r in items if r.value > 0 and r.value > target]
            negative = sorted((r for r in items if r.value < 0 and -r.value > target), key=lambda r: r.value)
            lines.append(f"- Proses önerisi (oran pozitif ve hedefin üzerinde; 'İlgili proses çalışanları "
                         f"bilgilendirilmelidir. Ürün ağırlıkları checkweigher ile doğrulanmalıdır') için {kind}: "
                         f"{_ratio_list(positive, label, decimals, MAX_LISTED)}.")
            lines.append(f"- Üretim hattını durdurma önerisi (oran negatif ve mutlak değeri hedefin üzerinde; 'Üretim "
                         f"hattı durdurulmalıdır. ...') için {kind}: {_ratio_list(negative, label, decimals, MAX_LISTED)}.")
    return "\n".join(lines)


def product_cutoffs_sql(project: str, table: str, line: str, start: str, end: str) -> str:
    return f"""
SELECT previous_product_id AS product_id, COUNT(*) AS n, SUM(cutoff_minutes) AS minutes
FROM `{project}.{table}`
WHERE production_line_id = '{line}' AND is_inkita = 1 AND cutoff_date BETWEEN '{start}' AND '{end}'
  AND previous_product_id IS NOT NULL
GROUP BY previous_product_id"""


def load_product_names(client, project: str, timeout: float) -> dict[str, str]:
    """product_id -> name from ai.product (one name per id; the table has duplicate rows)."""
    sql = f"SELECT product_id, ANY_VALUE(product_name) AS product_name FROM `{project}.ai.product` GROUP BY product_id"
    return {str(r["product_id"]): str(r["product_name"]) for r in client.query(sql).result(timeout=timeout)
            if r["product_name"]}
