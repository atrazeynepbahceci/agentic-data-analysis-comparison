from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from dotenv import find_dotenv, load_dotenv
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError

from agent_pipeline.agent import Agent, AgentError, build_system_prompt
from agent_pipeline.config import (
    parse_bool,
    DEFAULT_ANALYSIS_DAYS,
    DEFAULT_LINE_TIMEOUT,
    DEFAULT_QUERY_TIMEOUT,
    DEFAULT_REPORT_FONT_PX,
    DEFAULT_RESULTS_TABLE,
    Config,
    parse_count,
    parse_line_workers,
    parse_seconds,
)
from agent_pipeline.pipeline import JobSet, fill_today, load_jobs  # noqa: F401  (fill_today re-exported)
from agent_pipeline import logs
from agent_pipeline.lines import describe_failures, fetch_lines, line_summary, run_lines, summary_lines
from agent_pipeline.checks import load_checker
from agent_pipeline.credentials import load_credentials
from agent_pipeline.facts import load_line_facts
from agent_pipeline.rankings import load_product_names
from agent_pipeline.results import ResultRows, ResultsWriter
from agent_pipeline.llm import ConfigError, build_chat_model, load_llm_settings, reset_model_versions
from agent_pipeline.scope import parse_scope
from agent_pipeline.tools.bq import BigQueryTools
from agent_pipeline.tools.registry import Toolbox, report_footer
from agent_pipeline.tools.report import ReportWriter
from agent_pipeline.resources import ResourceMeter
from agent_pipeline.usage import UsageMeter


# The jobs (one *.md per analysis, plus common.md and translate.md) are part of the project.
GOALS_DIR = Path(__file__).resolve().parent.parent / "goals"

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent_pipeline", description="BigQuery analysis agent")
    p.add_argument("--project", help="GCP project id (default: $BQ_PROJECT)")
    p.add_argument("--dataset", action="append",
                   help="dataset whose tables the agent may read; repeatable (default: $BQ_DATASETS)")
    p.add_argument("--table", action="append",
                   help="single table as dataset.table; repeatable (default: $BQ_TABLES)")
    p.add_argument("--goal", help="one-off analysis goal, e.g. 'find why sales dropped' "
                                  "(default: run the jobs in the project's goals/ folder)")
    p.add_argument("--max-gb", type=float, default=1.0, help="max GB scanned per query")
    p.add_argument("--max-rows", type=int, default=200, help="max rows returned per query")
    p.add_argument("--max-iterations", type=int, default=20)
    p.add_argument("--query-timeout", type=float, default=None,
                   help="seconds one BigQuery query may run before it is cancelled (default: $BQ_QUERY_TIMEOUT or 60)")
    p.add_argument("--expect-paragraphs", type=int, default=None,
                   help="the report must have exactly this many paragraphs; otherwise the model is asked to rewrite it "
                        "(default: $EXPECT_PARAGRAPHS, unset = no check)")
    p.add_argument("--log-dir", default=None,
                   help="folder for the daily log file agent_pipeline.log (default: $LOG_DIR or logs; 'off' = no log file; level: $LOG_LEVEL, default DEBUG)")
    p.add_argument("--reports-dir", default="reports")
    p.add_argument("--verbose", action="store_true", help="also show every query, its result summary and the per-call token usage on the terminal")
    return p


def _error(message: str, exc: BaseException | None = None) -> None:
    """Show the error on the terminal; the log file also gets the traceback of *exc*."""
    logger.error("%s", message, exc_info=exc)


def load_env() -> None:
    """Load a .env from the working directory (or a parent); real env vars win."""
    load_dotenv(find_dotenv(usecwd=True), override=False)


def main(argv=None, *, bq_client=None, llm=None) -> int:
    resources = ResourceMeter()
    args = build_parser().parse_args(argv)
    load_env()
    log_problem = None
    try:
        log_to_file = parse_bool("LOG_TO_FILE", os.environ.get("LOG_TO_FILE", ""), True)
    except ConfigError as e:
        log_to_file, log_problem = False, str(e)
    log_dir = args.log_dir if args.log_dir is not None else os.environ.get("LOG_DIR", "").strip() or logs.DEFAULT_DIR
    log_file = logs.setup(
        log_dir if log_to_file else "off",
        os.environ.get("LOG_LEVEL", "").strip() or "DEBUG",
        verbose=args.verbose,
    )
    logger.info("agent_pipeline started (log file: %s)", log_file or "none")
    reset_model_versions()  # each run logs the model version it actually gets

    problems = [log_problem] if log_problem else []
    project = args.project or os.environ.get("BQ_PROJECT", "").strip()
    if not project:
        problems.append("missing BQ_PROJECT (or --project)")
    scope = None
    try:
        scope = parse_scope(project, os.environ, args.dataset, args.table)
    except ConfigError as e:
        problems.append(str(e))
    goal = (args.goal or "").strip()
    jobset = None
    analysis_days = DEFAULT_ANALYSIS_DAYS
    font_px = DEFAULT_REPORT_FONT_PX
    results_table = DEFAULT_RESULTS_TABLE
    if not goal:  # jobs mode only: the analysis period, the results table and its HTML font size
        try:
            analysis_days = parse_count("ANALYSIS_DAYS", os.environ.get("ANALYSIS_DAYS", ""), DEFAULT_ANALYSIS_DAYS)
        except ConfigError as e:
            problems.append(str(e))
        try:
            font_px = parse_count("REPORT_FONT_PX", os.environ.get("REPORT_FONT_PX", ""), DEFAULT_REPORT_FONT_PX)
        except ConfigError as e:
            problems.append(str(e))
        results_table = os.environ.get("RESULTS_TABLE", "").strip() or DEFAULT_RESULTS_TABLE
        if len(results_table.split(".")) != 2 or not all(results_table.split(".")):
            problems.append(f"RESULTS_TABLE must be dataset.table (the project is BQ_PROJECT), got {results_table!r}")
        try:
            jobset = load_jobs(GOALS_DIR, period_days=analysis_days)
        except ConfigError as e:
            problems.append(str(e))
    query_timeout = DEFAULT_QUERY_TIMEOUT
    try:
        if args.query_timeout is not None:
            query_timeout = parse_seconds("--query-timeout", str(args.query_timeout), DEFAULT_QUERY_TIMEOUT)
        else:
            query_timeout = parse_seconds("BQ_QUERY_TIMEOUT", os.environ.get("BQ_QUERY_TIMEOUT", ""), DEFAULT_QUERY_TIMEOUT)
    except ConfigError as e:
        problems.append(str(e))
    expect_paragraphs = args.expect_paragraphs
    raw = os.environ.get("EXPECT_PARAGRAPHS", "").strip()
    if expect_paragraphs is None and raw:
        try:
            expect_paragraphs = int(raw)
        except ValueError:
            problems.append(f"EXPECT_PARAGRAPHS must be a whole number, got {raw!r}")
    if expect_paragraphs is not None and expect_paragraphs < 1:
        problems.append("--expect-paragraphs / EXPECT_PARAGRAPHS must be at least 1")
    line_workers = line_timeout = None
    if not goal:  # only jobs mode runs lines; a --goal run ignores LINE_WORKERS and LINE_TIMEOUT
        try:
            line_workers = parse_line_workers(os.environ.get("LINE_WORKERS", ""))
        except ConfigError as e:
            problems.append(str(e))
        try:
            line_timeout = parse_seconds("LINE_TIMEOUT", os.environ.get("LINE_TIMEOUT", ""), DEFAULT_LINE_TIMEOUT)
        except ConfigError as e:
            problems.append(str(e))
    credentials = None
    if bq_client is None:
        try:
            credentials = load_credentials(os.environ)  # the key JSON itself, e.g. from .env
        except ConfigError as e:
            problems.append(str(e))
        else:
            key = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
            if credentials is None and (not key or not os.path.isfile(key)):
                problems.append("missing the service account key: GOOGLE_SA_* fields, GOOGLE_CREDENTIALS_JSON or "
                                "GOOGLE_APPLICATION_CREDENTIALS (path to the key file)")
    settings = None
    if llm is None:
        try:
            settings = load_llm_settings()
        except ConfigError as e:
            problems.append(str(e))
    if not problems and llm is None:
        try:
            llm = build_chat_model(settings)
        except ConfigError as e:
            problems.append(str(e))
    if problems:
        _error("; ".join(problems))
        return 2

    cfg = Config(
        scope=scope,
        goal=goal,
        max_bytes=int(args.max_gb * 1_000_000_000),
        max_rows=args.max_rows,
        max_iterations=args.max_iterations,
        query_timeout=query_timeout,
        reports_dir=Path(args.reports_dir),
    )
    logger.info(
        "config: project=%s scope=%s mode=%s max_gb=%.2f max_rows=%d max_iterations=%d query_timeout=%.0fs "
        "line_workers=%s line_timeout=%s reports_dir=%s",
        scope.project, scope.label, f"jobs({len(jobset.jobs)}) per line" if jobset else "single goal",
        args.max_gb, cfg.max_rows, cfg.max_iterations, cfg.query_timeout, line_workers or "-",
        f"{line_timeout:.0f}s" if line_timeout else "-", cfg.reports_dir,
    )
    if bq_client is None:
        from google.cloud import bigquery

        logger.info("BigQuery credentials: %s", "from the environment" if credentials else "key file")
        bq_client = bigquery.Client(project=scope.project, credentials=credentials)

    def log(message: str) -> None:
        """Progress lines from the agent and the BigQuery tools, routed to the right log level; the log line
        names the file and line that called log(), not this function."""
        text = message.strip()
        if text.startswith("!"):
            logger.warning("%s", text.lstrip("! "), stacklevel=2)
        elif text.startswith(("tokens: +", "sql:", "ok:")):
            logger.debug("%s", text, stacklevel=2)  # per-call detail: always in the file, on the terminal with --verbose
        else:
            logger.info("%s", text, stacklevel=2)

    bq = BigQueryTools(
        bq_client,
        scope,
        max_bytes=cfg.max_bytes,
        max_rows=cfg.max_rows,
        query_timeout=cfg.query_timeout,
        log=log,
    )
    if jobset is not None:
        return run_jobs_mode(
            cfg, jobset, bq, scope, llm, resources, log, workers=line_workers, line_timeout=line_timeout,
            results_table=f"{scope.project}.{results_table}", analysis_days=analysis_days, font_px=font_px,
        )
    usage = UsageMeter()
    toolbox = Toolbox(bq, ReportWriter(cfg.reports_dir, scope.label), usage, resources, expect_paragraphs)
    agent = Agent(
        llm,
        toolbox,
        system=build_system_prompt(scope, cfg.max_bytes, cfg.query_timeout),
        max_iterations=cfg.max_iterations,
        log=log,
        usage=usage,
        verbose=True,
    )
    try:
        bq.prepare()
        result = agent.run(cfg.goal)
    except AgentError as e:
        _error(str(e), e)
        return 1
    except GoogleAuthError as e:
        _error(f"Google authentication failed: {e}", e)
        return 1
    except GoogleAPIError as e:
        _error(f"BigQuery: {e}", e)
        return 1
    except OSError as e:
        _error(str(e), e)
        return 1
    finally:
        if usage.calls:
            log(usage.summary())
        _log_summary(bq, usage, resources)
    print(result.report_path)
    return 0


def _log_summary(totals, usage, resources) -> None:
    """*totals*: anything with query_seconds and bytes_scanned (the BigQuery tools, or the sum over the lines)."""
    logger.info(
        "run summary: %s",
        "; ".join(report_footer(totals, usage, resources) + [f"taranan byte: {totals.bytes_scanned:,}"]),
    )


def run_jobs_mode(
    cfg, jobset, bq, scope, llm, resources, log, *,
    workers: int, line_timeout: float, results_table: str, analysis_days: int, font_px: int,
) -> int:
    """The goals/ jobs for every production line: one report per line, *workers* lines at a time, each line
    stopped after *line_timeout* seconds; each line's paragraphs are also appended to *results_table* as HTML."""
    stamp = datetime.now()
    try:
        bq.prepare()
    except (GoogleAuthError, GoogleAPIError, OSError) as e:
        _error(str(e), e)
        return 1
    try:
        lines = fetch_lines(bq.client, scope.project, timeout=cfg.query_timeout)
    except ConfigError as e:
        _error(str(e))
        return 1
    except (GoogleAuthError, GoogleAPIError, OSError) as e:
        _error(f"cannot get the production lines: {e}", e)
        return 1
    logger.info("%d production lines: %s", len(lines), ", ".join(lines))
    try:
        product_names = load_product_names(bq.client, scope.project, cfg.query_timeout)
    except Exception as e:  # rankings then show ids only
        logger.warning("cannot load the product names (%s); rankings show product ids only", e)
        product_names = {}
    logger.info("results go to %s (period %d days, font %dpx)", results_table, analysis_days, font_px)
    outcomes = run_lines(
        llm, bq, jobset, lines,
        workers=workers, scope=scope, max_bytes=cfg.max_bytes, query_timeout=cfg.query_timeout,
        max_iterations=cfg.max_iterations, log=log, verbose=True, line_timeout=line_timeout,
        rows=ResultRows(stamp=stamp, period_days=analysis_days, font_px=font_px),
        checker=load_checker(
            bq.client, scope.project, today=stamp.date(), period_days=analysis_days, timeout=cfg.query_timeout
        ),
        facts_loader=lambda line: load_line_facts(
            bq.client, scope.project, line, start=(stamp.date() - timedelta(days=analysis_days)).isoformat(),
            end=stamp.date().isoformat(), timeout=cfg.query_timeout, product_names=product_names,
        ),
        results=ResultsWriter(bq.client, results_table, timeout=cfg.query_timeout),
    )
    usage = UsageMeter()
    for outcome in outcomes:
        usage.absorb(outcome.usage)
    totals = SimpleNamespace(
        query_seconds=sum(o.query_seconds for o in outcomes),
        bytes_scanned=sum(o.bytes_scanned for o in outcomes),
    )
    if usage.calls:
        log(usage.summary())
    for outcome in outcomes:  # the log ends with every line's footer values, then the total
        with logs.in_line(outcome.line):
            logger.info("line summary: %s", "; ".join(line_summary(outcome)))
    logger.info(
        "run summary: %s",
        "; ".join(summary_lines(totals.bytes_scanned, totals.query_seconds, usage, resources.footer())),
    )
    failures = describe_failures(outcomes)
    if failures:
        _error("failed lines: " + failures)
        return 1
    return 0
