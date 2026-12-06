"""The per-line results table: each job's Turkish and English paragraph as an HTML paragraph, one row per language."""
from __future__ import annotations

import html
import logging
from datetime import datetime

from google.cloud import bigquery

logger = logging.getLogger(__name__)

# Job file name (without the number prefix) -> results table column.
_COLUMNS = {"inkita": "ink_output", "iskarta": "isk_output", "agir-gitme": "ag_output"}
LANGUAGES = ("TR", "EN")
# The existing table's schema; given explicitly so a load never autodetects types (e.g. period "90" as INTEGER).
SCHEMA = [
    bigquery.SchemaField("production_line_id", "STRING"),
    bigquery.SchemaField("report_date", "DATETIME"),
    bigquery.SchemaField("language", "STRING"),
    bigquery.SchemaField("period", "STRING"),
    bigquery.SchemaField("isk_output", "STRING"),
    bigquery.SchemaField("ink_output", "STRING"),
    bigquery.SchemaField("ag_output", "STRING"),
]


def column_for(job_name: str) -> str | None:
    """"2-iskarta" -> "isk_output"; None for a job without a column."""
    return _COLUMNS.get(job_name.split("-", 1)[-1])


def html_paragraph(text: str, font_px: int) -> str:
    return f'<p style="font-size: {font_px}px;">{html.escape(text, quote=False)}</p>'


def result_rows(
    line: str, jobs: dict[str, tuple[str, str]], *, stamp: datetime, period_days: int, font_px: int
) -> list[dict]:
    """A TR and an EN row for *line*; jobs maps the job name to its (turkish, english) paragraphs."""
    rows = []
    for index, language in enumerate(LANGUAGES):
        row = {
            "production_line_id": line,
            "report_date": stamp.isoformat(timespec="seconds"),
            "language": language,
            "period": str(period_days),
        }
        for name, paragraphs in jobs.items():
            column = column_for(name)
            if column is None:
                logger.warning("job %s has no column in the results table; not written", name)
                continue
            row[column] = html_paragraph(paragraphs[index], font_px)
        rows.append(row)
    return rows


class ResultRows:
    """Builds a line's rows with the run's settings (report date, period, font size)."""

    def __init__(self, *, stamp: datetime, period_days: int, font_px: int):
        self.stamp = stamp
        self.period_days = period_days
        self.font_px = font_px

    def for_line(self, line: str, jobs: dict[str, tuple[str, str]]) -> list[dict]:
        return result_rows(line, jobs, stamp=self.stamp, period_days=self.period_days, font_px=self.font_px)


class ResultsWriter:
    """Appends rows to the results table with a load job (no streaming buffer)."""

    def __init__(self, client, table: str, *, timeout: float):
        self.client = client
        self.table = table  # project.dataset.table
        self.timeout = timeout

    def write(self, rows: list[dict]) -> None:
        config = bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
            # Append to the existing table only: CREATE_IF_NEEDED would also need tables.create on the dataset.
            create_disposition=bigquery.CreateDisposition.CREATE_NEVER,
            schema=SCHEMA,
            autodetect=False,
        )
        self.client.load_table_from_json(rows, self.table, job_config=config).result(timeout=self.timeout)
        logger.info("results: %d rows appended to %s", len(rows), self.table)
