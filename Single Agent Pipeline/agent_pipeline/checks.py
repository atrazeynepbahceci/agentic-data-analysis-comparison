"""Content checks on a job's paragraph before it is saved: placeholders, unknown employees and products, full
personnel ids and English proposal sentences. Problems are sent back to the model so it rewrites the paragraph."""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta

logger = logging.getLogger(__name__)

EMPLOYEE_TABLE = "ai.vw_production_summary_shift_ai"
PRODUCT_TABLE = "ai.product"

# 'x', 'x1', "x'in" as a word of their own (not the x of "40Gx36"), and '<ürün adı>'-style format markers.
_PLACEHOLDER = re.compile(r"(?<![\w<])x\d*(?!\w)|<[^<>\n]{1,40}>")
_OPERATOR = re.compile(r"OPERATOR(\d{3})(?!\d)")
_EIGHT_DIGITS = re.compile(r"(?<![\d(])(\d{8})(?!\d)")
_PRODUCT_ID = re.compile(r"\((\d{7,8})\)")
# English words that leak into the Turkish paragraph (from the instructions or the precomputed blocks).
_ENGLISH_WORDS = re.compile(
    r"\b(together|apart|without the other|Precomputed|shifts?|cutoffs?|People|Material|Method|Machine|actual|"
    r"target|unplanned|planned|rework|weight deviation|breakdowns?|minutes?|and|for|with)\b"
)
_ID_EXPLANATION = re.compile(r"sicil\s*no\w*\s+(son|sonu)", re.I)
_ENGLISH = (
    "Check whether or not", "Training suggested", "Traning suggested", "should be reconsidered",
    "shuold be reconsidered", "Stop the production line", "Inform the relevant process", "Confirm product weights",
)


def _unique(items):
    return list(dict.fromkeys(items))


class ContentChecker:
    """*personnel_ids* / *product_ids*: the known ids, or None to skip that check (e.g. the lookup failed)."""

    def __init__(self, personnel_ids: set[str] | None, product_ids: set[str] | None):
        self.personnel_ids = personnel_ids
        self.product_ids = product_ids
        self._suffixes = {pid[-3:] for pid in personnel_ids} if personnel_ids is not None else None

    def problems(self, text: str) -> list[str]:
        found = []
        placeholders = _unique(m.group(0) for m in _PLACEHOLDER.finditer(text))
        if placeholders:
            shown = ", ".join("'x'" if p == "x" else p for p in placeholders)
            found.append(
                f"placeholder(s) {shown} left in the text; replace them with product names and ids, OPERATOR codes "
                "or machine names from your query results, or leave the sentence out"
            )
        if self._suffixes is not None:
            unknown = _unique(f"OPERATOR{d}" for d in _OPERATOR.findall(text) if d not in self._suffixes)
            if unknown:
                found.append(f"{', '.join(unknown)}: no employee in the period has a personnel id ending in these digits")
        if self.personnel_ids is not None:
            full = sorted({n for n in _EIGHT_DIGITS.findall(text) if n in self.personnel_ids})
            if full:
                found.append(f"full personnel id(s) {', '.join(full)}: write OPERATOR + the last 3 digits instead")
        if self.product_ids is not None:
            missing = _unique(pid for pid in _PRODUCT_ID.findall(text) if pid not in self.product_ids)
            if missing:
                found.append(f"product id(s) {', '.join(missing)} are not in {PRODUCT_TABLE}")
        words = _unique(_ENGLISH_WORDS.findall(text))
        if words:
            found.append(f"English words in the Turkish paragraph ({', '.join(words)}); write everything in Turkish")
        if _ID_EXPLANATION.search(text):
            found.append("an explanation of a personnel id ('sicil no ... son ...'); write only the OPERATOR code")
        english = [phrase for phrase in _ENGLISH if phrase in text]
        if english:
            found.append(
                f"English proposal sentence(s) in the Turkish paragraph ({', '.join(english)}); "
                "write the Turkish proposal sentences given in the topic"
            )
        return found


def _ids(client, sql: str, column: str, timeout: float, what: str) -> set[str] | None:
    try:
        return {str(row[column]).strip() for row in client.query(sql).result(timeout=timeout) if row[column]}
    except Exception as e:  # a check must never stop the run
        logger.warning("content checks: cannot load the %s (%s); that check is skipped", what, e)
        return None


def load_checker(client, project: str, *, today: date, period_days: int, timeout: float) -> ContentChecker:
    """The personnel ids of the analysis period and all product ids, read once per run."""
    start = today - timedelta(days=period_days)
    personnel = _ids(
        client,
        f"SELECT DISTINCT TRIM(e) AS e FROM `{project}.{EMPLOYEE_TABLE}`, UNNEST(list_of_employee) AS e "
        f"WHERE shift_date BETWEEN '{start.isoformat()}' AND '{today.isoformat()}'",
        "e", timeout, "personnel ids",
    )
    products = _ids(
        client,
        f"SELECT DISTINCT product_id FROM `{project}.{PRODUCT_TABLE}` UNION DISTINCT "
        f"SELECT DISTINCT p FROM `{project}.{EMPLOYEE_TABLE}`, UNNEST(list_of_product) AS p "
        f"WHERE shift_date BETWEEN '{start.isoformat()}' AND '{today.isoformat()}'",
        "product_id", timeout, "product ids",
    )
    logger.info(
        "content checks: %s personnel ids, %s product ids",
        len(personnel) if personnel is not None else "no", len(products) if products is not None else "no",
    )
    return ContentChecker(personnel, products)


# Proposal sentences that belong to another topic (goals/1-inkita.md, 2-iskarta.md, 3-agir-gitme.md).
_WEIGHT_PROPOSALS = ("checkweigher ile doğrulanmalıdır", "Üretim hattı durdurulmalıdır")
_FOREIGN_PROPOSALS = {
    "ag": ("spekt kullanımının", "eğitim önerilir", "bakım takvimi", "bakım sıklıkları"),
    "isk": _WEIGHT_PROPOSALS,
    "ink": _WEIGHT_PROPOSALS,
}


def _shown(topic: str, value: float) -> tuple[int, float]:
    """(decimals, value as written in the paragraph): inkita in minutes, the others in percent."""
    return (1, value) if topic == "ink" else (2 if topic == "isk" else 3, value * 100)


def _written(topic: str, value: float) -> set[str]:
    """Ways the paragraph may write *value* (either decimal separator, rounding either way, sign left out)."""
    decimals, shown = _shown(topic, value)
    half = 0.5 * 10 ** -decimals
    texts = {f"{abs(v):.{decimals}f}" for v in (shown, shown + half, shown - half)}
    return texts | {t.replace(".", ",") for t in texts}


class JobChecker:
    """The checks for one job: the run-wide ContentChecker (*base*, may be None), the topic's own proposals only,
    and every precomputed duo (*duos*: mode -> list of Duo) reported with both ratios."""

    def __init__(self, base, topic: str | None, duos: dict | None = None):
        self.base = base
        self.topic = topic
        self.duos = duos or {}

    def problems(self, text: str) -> list[str]:
        found = list(self.base.problems(text)) if self.base is not None else []
        foreign = [p for p in _FOREIGN_PROPOSALS.get(self.topic, ()) if p in text]
        if foreign:
            found.append(f"proposal(s) of another topic ({', '.join(foreign)}); use only this topic's proposals")
        for mode, duos in self.duos.items():
            for duo in duos:
                a, b = f"OPERATOR{duo.a[-3:]}", f"OPERATOR{duo.b[-3:]}"
                present = a in text and b in text
                if present and any(w in text for w in _written(self.topic, duo.together)) and any(
                    w in text for w in _written(self.topic, duo.apart)
                ):
                    continue
                unit = " min" if self.topic == "ink" else "%"
                decimals, together = _shown(self.topic, duo.together)
                apart = _shown(self.topic, duo.apart)[1]
                found.append(
                    f"the given duo {a} and {b} ({'improves' if mode == 'improve' else 'increases'} together: "
                    f"together {together:.{decimals}f}{unit}, apart {apart:.{decimals}f}{unit}) is missing or "
                    "incomplete; report every given duo with both employees and both ratios"
                )
        return found
