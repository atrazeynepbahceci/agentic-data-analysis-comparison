"""Jobs mode per production line: the line list, the line constraint on every job, and the parallel runner."""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from google.api_core.exceptions import GoogleAPICallError

from agent_pipeline import logs, pipeline
from agent_pipeline.checks import JobChecker
from agent_pipeline.shifts import topic_for
from agent_pipeline.errors import ConfigError
from agent_pipeline.pipeline import Job, JobSet
from agent_pipeline.usage import UsageMeter

logger = logging.getLogger(__name__)

LINES_TABLE = "ai.production_summary_shift_ai"

LINE_PARAGRAPH = (
    "This analysis is ONLY for production line {line}. Every query on a table that has a production_line_id "
    "column must filter on production_line_id = '{line}' (a STRING, keep the leading zeros). "
    "Do not report data of other lines."
)


def fetch_lines(client, project: str, timeout: float | None = None) -> list[str]:
    """Every production_line_id of LINES_TABLE, in order. Google API errors are raised as they are; a query
    still running after *timeout* seconds is cancelled and raises TimeoutError."""
    table = f"{project}.{LINES_TABLE}"
    sql = f"SELECT DISTINCT production_line_id FROM `{table}` WHERE production_line_id IS NOT NULL ORDER BY 1"
    job = client.query(sql)
    try:
        rows = job.result(timeout=timeout)
    except TimeoutError:
        try:
            job.cancel()
        except GoogleAPICallError as e:
            logger.warning("could not cancel the production line query: %s", e)
        raise TimeoutError(
            f"the production line query was still running after {timeout:.0f}s and was cancelled"
        ) from None
    lines = [str(row["production_line_id"]) for row in rows]
    if not lines:
        raise ConfigError(f"no production lines found in {table}")
    return lines


def line_goal(goal: str, line: str) -> str:
    return f"{goal}\n\n{LINE_PARAGRAPH.format(line=line)}"


NO_DUOS = "Duos could not be computed for this line; leave the duo analysis out."


def for_line(jobset: JobSet, line: str, facts=None, with_duos: bool = False) -> JobSet:
    """Each job's goal plus the line paragraph and, *with_duos*, the line's precomputed duos (*facts*: LineFacts)."""
    jobs = []
    for job in jobset.jobs:
        goal = line_goal(job.goal, line)
        topic = topic_for(job.name)
        if with_duos and topic:
            goal += "\n\n" + (facts.goal_text(topic) if facts is not None else NO_DUOS)
        jobs.append(Job(job.name, goal))
    return JobSet(jobs, jobset.translate_prompt)


def no_data(jobset: JobSet, facts) -> dict[str, str]:
    """Jobs whose topic has no data on the line: they are written as "-" without calling the model."""
    if facts is None:
        return {}
    return {
        job.name: "no cutoffs in the period" if topic == "ink" else "no shifts with production in the period"
        for job in jobset.jobs
        if (topic := topic_for(job.name)) is not None and not facts.has_data(topic)
    }


def job_checkers(jobset: JobSet, checker, facts) -> dict[str, JobChecker]:
    """Per job: the run-wide checks, the topic's own proposals and the precomputed duos it must report."""
    checkers = {}
    for job in jobset.jobs:
        topic = topic_for(job.name)
        duos = facts.duos(topic) if facts is not None and topic else {}
        checkers[job.name] = JobChecker(checker, topic, duos)
    return checkers


def dash_reasons(jobset: JobSet, facts) -> dict[str, str]:
    """Jobs whose topic has data on the line, with the reason a bare "-" is sent back."""
    reasons = {}
    for job in jobset.jobs:
        topic = topic_for(job.name)
        if facts is None or topic is None or not facts.has_data(topic):
            continue
        reasons[job.name] = (
            f"this line has {facts.cutoffs} cutoffs in the period" if topic == "ink"
            else f"this line has {len(facts.shifts)} shifts with production in the period"
        )
    return reasons


@dataclass
class LineOutcome:
    line: str
    rows_saved: int  # rows appended to the results table (0 when the write failed or the line crashed)
    failed_jobs: list[str]
    error: str | None
    usage: UsageMeter
    bytes_scanned: int
    query_seconds: float
    seconds: float = 0.0  # the line's duration, as written in its report

    @property
    def failed(self) -> bool:
        return self.error is not None or bool(self.failed_jobs)


def summary_lines(bytes_scanned: int, query_seconds: float, usage: UsageMeter, duration: str) -> list[str]:
    """The report footer values: scanned bytes, BigQuery time, token usage and *duration* (the last line)."""
    lines = [f"Toplam taranan (tahmini) byte: {bytes_scanned:,}", f"BigQuery'de geçen süre: {query_seconds:,.1f} sn"]
    if usage.calls:
        lines.append(usage.footer())
    return lines + [duration]


def line_summary(outcome: LineOutcome) -> list[str]:
    return summary_lines(
        outcome.bytes_scanned, outcome.query_seconds, outcome.usage, f"Hattın süresi: {outcome.seconds:,.1f} sn"
    )


def describe_failures(outcomes: list[LineOutcome]) -> str:
    """e.g. "000001: 2-iskarta; 000002: rapor yazılamadı: ..." (successful lines left out)."""
    return "; ".join(
        f"{o.line}: " + ", ".join(o.failed_jobs + ([o.error] if o.error else [])) for o in outcomes if o.failed
    )


def run_lines(
    llm,
    bq,
    jobset: JobSet,
    lines: list[str],
    *,
    workers: int,
    scope,
    max_bytes: int,
    query_timeout: float,
    max_iterations: int,
    rows,
    results,
    log: Callable[[str], None] = lambda m: None,
    verbose: bool = False,
    line_timeout: float | None = None,
    checker=None,
    facts_loader: Callable[[str], object] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[LineOutcome]:
    """Run the jobs for every line, at most *workers* lines at once; each line's rows are saved to the results
    table as soon as the line is done (the table is the only output; no files). A failing line never stops the
    others. Outcomes come back in the order of *lines*. A line still running after *line_timeout* seconds makes no
    further LLM call: its unfinished jobs become "-", its rows are still saved and it counts as failed. *rows* (a
    ResultRows) turns a line's paragraphs into the table rows, handed to results.write(rows) (a ResultsWriter); a
    failing write fails that line only and logs the rows so they are not lost. Nothing is kept in memory.
    *checker* (a ContentChecker) sends a paragraph with placeholders, unknown ids or English back for a rewrite.
    *facts_loader* (line -> LineFacts or None) gives each job its precomputed duos and turns on the "-" check."""
    bq.prepare()  # once, before the workers share it

    def one(line: str) -> LineOutcome:
        with logs.in_line(line):
            started = clock()
            deadline = started + line_timeout if line_timeout is not None else None
            child = bq.fork()
            usage = UsageMeter()
            outcome = LineOutcome(line, 0, [], None, usage, 0, 0.0)
            log(f"== line: {line}")
            try:
                facts = facts_loader(line) if facts_loader is not None else None
                line_jobs = for_line(jobset, line, facts, with_duos=facts_loader is not None)
                result = pipeline.run_jobs(
                    llm, child, line_jobs,
                    scope=scope, max_bytes=max_bytes, query_timeout=query_timeout, max_iterations=max_iterations,
                    usage=usage, resources=None, log=log, verbose=verbose, deadline=deadline, clock=clock,
                    checker=checker, dash_reasons=dash_reasons(jobset, facts),
                    checkers=job_checkers(jobset, checker, facts), skip=no_data(jobset, facts),
                )
                outcome.failed_jobs = list(result.failed)
                if result.timed_out:
                    outcome.error = f"zaman aşımı: hat {line_timeout:g} sn içinde bitmedi"
                    logger.warning("line %s stopped: time limit of %gs reached", line, line_timeout)
                outcome.seconds = clock() - started
                line_rows = rows.for_line(line, result.jobs)
                try:
                    results.write(line_rows)
                    outcome.rows_saved = len(line_rows)
                except Exception as e:
                    outcome.error = f"BigQuery'ye yazılamadı: {e}"
                    # The results table is the only output: log the rows so a failed write never loses them.
                    logger.error(
                        "line %s: cannot write the results (%s); the rows that were not saved: %s",
                        line, e, json.dumps(line_rows, ensure_ascii=False),
                    )
            except Exception as e:
                outcome.error = f"{type(e).__name__}: {e}"
                logger.exception("line %s failed", line)
            outcome.bytes_scanned = child.bytes_scanned
            outcome.query_seconds = child.query_seconds
            logger.info("line %s done in %.1fs%s", line, clock() - started, " (failed)" if outcome.failed else "")
            return outcome

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="line") as pool:
        return list(pool.map(one, lines))
