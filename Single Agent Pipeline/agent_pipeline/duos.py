"""Employee duos per production line, computed in code (not by the model): for every pair of employees, the
topic's ratio in the shifts they worked together vs the shifts where only one of them worked. Only shifts with
production count; a duo needs MIN_SHIFTS shifts together and MIN_SHIFTS apart for each employee."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

from agent_pipeline.shifts import Shift, topic_for, tr_number, tr_percent  # noqa: F401  (topic_for re-exported)

logger = logging.getLogger(__name__)

MIN_SHIFTS = 5
TOP = 2

TOPIC_NAMES = {"ink": "Vardiya başına inkita süresi", "isk": "Iskarta oranı", "ag": "Ağır gitme oranı"}


@dataclass(frozen=True)
class Duo:
    a: str  # personnel ids
    b: str
    together_shifts: int
    apart_a: int  # shifts a worked without b
    apart_b: int
    together: float  # the topic's ratio (inkita: minutes per shift)
    apart: float


def find_duos(shifts: list[Shift], topic: str, mode: str = "improve", top: int = TOP) -> list[Duo]:
    """The *top* duos whose ratio improves ("improve": lower; weight deviation: closer to 0) or gets worse
    ("increase") the most when they work together, compared with the shifts where only one of them worked."""
    ids = sorted({e for s in shifts for e in s.employees})
    if len(ids) < 2:
        return []
    index = {e: i for i, e in enumerate(ids)}
    member = np.zeros((len(shifts), len(ids)))
    for row, s in enumerate(shifts):
        member[row, [index[e] for e in s.employees]] = 1.0
    num = np.array([s.measure(topic)[0] for s in shifts])
    den = np.array([s.measure(topic)[1] for s in shifts])

    together_n = member.T @ member  # shifts worked together
    together_num = member.T @ (member * num[:, None])
    together_den = member.T @ (member * den[:, None])
    n, own_num, own_den = np.diag(together_n), member.T @ num, member.T @ den

    i, j = np.triu_indices(len(ids), 1)
    t = together_n[i, j]
    apart_i, apart_j = n[i] - t, n[j] - t
    t_den = together_den[i, j]
    a_num = own_num[i] + own_num[j] - 2 * together_num[i, j]
    a_den = own_den[i] + own_den[j] - 2 * t_den
    ok = (t >= MIN_SHIFTS) & (apart_i >= MIN_SHIFTS) & (apart_j >= MIN_SHIFTS) & (t_den > 0) & (a_den > 0)
    if not ok.any():
        return []
    i, j, t, apart_i, apart_j = i[ok], j[ok], t[ok], apart_i[ok], apart_j[ok]
    together = together_num[i, j] / t_den[ok]
    apart = a_num[ok] / a_den[ok]
    if mode == "increase":
        score = together - apart
    elif topic == "ag":
        score = np.abs(apart) - np.abs(together)
    else:
        score = apart - together
    order = [k for k in np.lexsort((-t, -score)) if score[k] > 0][:top]
    return [
        Duo(ids[i[k]], ids[j[k]], int(t[k]), int(apart_i[k]), int(apart_j[k]), float(together[k]), float(apart[k]))
        for k in order
    ]


def _operator(personnel_id: str) -> str:
    return f"OPERATOR{personnel_id[-3:]}"


def _value(topic: str, value: float) -> str:
    if topic == "ink":
        return f"vardiya başına {tr_number(value, 1)} dk"
    return tr_percent(value, 2 if topic == "isk" else 3)


def describe(duos: list[Duo], topic: str) -> str:
    """The duos in Turkish, as the paragraph should give them."""
    if not duos:
        return (f"Kurala uyan ikili yok (en az {MIN_SHIFTS} vardiya birlikte ve her biri en az {MIN_SHIFTS} vardiya "
                "ayrı); bu durumda böyle bir ikili bulunmadığını yaz.")
    return " ".join(
        f"{n}) {_operator(d.a)} ve {_operator(d.b)}: birlikte {_value(topic, d.together)} ({d.together_shifts} vardiya), "
        f"ayrıyken {_value(topic, d.apart)} ({_operator(d.a)} tek başına {d.apart_a} vardiya, "
        f"{_operator(d.b)} tek başına {d.apart_b} vardiya)."
        for n, d in enumerate(duos, 1)
    )


def duo_text(duos: dict[str, list[Duo]], topic: str) -> str:
    """The paragraph added to a job's goal: the precomputed duos the model must report."""
    lines = [
        "Precomputed duos for this line (computed by the system over the shifts with production in the period; "
        "use exactly these employees and values, do not compute duos yourself; report EVERY duo listed below with "
        "both ratios; the 'ayrıyken' ratio belongs to the pair, not to each employee; the data lines are already in "
        "Turkish: write them in Turkish):",
        f"- {TOPIC_NAMES[topic]} birlikte çalışınca en çok iyileşen ikililer: " + describe(duos["improve"], topic),
    ]
    if "increase" in duos:
        lines.append(f"- {TOPIC_NAMES[topic]} birlikte çalışınca en çok artan ikililer: " + describe(duos["increase"], topic))
    return "\n".join(lines)
