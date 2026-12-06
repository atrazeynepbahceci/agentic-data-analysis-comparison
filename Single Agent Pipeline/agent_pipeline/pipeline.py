"""Jobs mode: one agent run per goal file (one paragraph each), then a Turkish -> English translation step."""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from langchain_core.messages import HumanMessage, SystemMessage

from agent_pipeline.agent import Agent, AgentError, DeadlineExceeded, build_system_prompt
from agent_pipeline.config import DEFAULT_ANALYSIS_DAYS
from agent_pipeline.llm import note_model_version
from agent_pipeline.errors import ConfigError
from agent_pipeline.tools.registry import Toolbox, report_footer

COMMON_FILE = "common.md"
TRANSLATE_FILE = "translate.md"
MISSING = "-"

logger = logging.getLogger(__name__)


def fill_today(goal: str, today: date | None = None) -> str:
    """Replace every {today} placeholder with the date as YYYY-MM-DD (other braces are left alone)."""
    return goal.replace("{today}", (today or date.today()).isoformat())


def fill_placeholders(text: str, today: date | None, period_days: int) -> str:
    """{today} and {period} (the number of days analysed)."""
    return fill_today(text, today).replace("{period}", str(period_days))


@dataclass(frozen=True)
class Job:
    name: str
    goal: str


@dataclass(frozen=True)
class JobSet:
    jobs: list[Job]
    translate_prompt: str


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e.strerror}") from None


def load_jobs(directory: str | Path, today: date | None = None, period_days: int = DEFAULT_ANALYSIS_DAYS) -> JobSet:
    """goal dir layout: common.md (optional, prepended to every job), translate.md (required), and
    one *.md file per job, run in file-name order."""
    root = Path(directory)
    if not root.is_dir():
        raise ConfigError(f"goal directory {root} does not exist")
    common = _read(root / COMMON_FILE) if (root / COMMON_FILE).is_file() else ""
    if not (root / TRANSLATE_FILE).is_file():
        raise ConfigError(f"missing {root / TRANSLATE_FILE} (the instructions for the Turkish -> English step)")
    translate = _read(root / TRANSLATE_FILE)
    jobs = []
    for path in sorted(root.glob("*.md")):
        if path.name in (COMMON_FILE, TRANSLATE_FILE):
            continue
        text = _read(path)
        if text:
            jobs.append(Job(path.stem, fill_placeholders("\n\n".join(p for p in (common, text) if p), today, period_days)))
    if not jobs:
        raise ConfigError(f"no job files (*.md besides {COMMON_FILE} and {TRANSLATE_FILE}) in {root}")
    return JobSet(jobs, fill_placeholders(translate, today, period_days))


class CaptureReporter:
    """Keeps a job's report in memory so the pipeline can assemble the final one."""

    def __init__(self):
        self.markdown: str | None = None

    def write(self, markdown: str, bytes_scanned: int = 0, extra_lines=()) -> Path:
        self.markdown = markdown.strip()
        return Path("<memory>")


def one_paragraph(text: str) -> str:
    return re.sub(r"\s*\n\s*", " ", text.strip()) or MISSING


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(part if isinstance(part, str) else part.get("text", "") for part in content)


def translate(llm, system: str, paragraph: str, usage=None) -> str:
    if paragraph == MISSING:
        return MISSING
    ai = llm.invoke([SystemMessage(system), HumanMessage(paragraph)])
    note_model_version(ai)
    if usage is not None:
        usage.add(ai.usage_metadata)
    return one_paragraph(_text(ai.content))


@dataclass
class PipelineResult:
    markdown: str
    failed: list[str]
    timed_out: bool = False  # the deadline stopped one or more jobs
    jobs: dict[str, tuple[str, str]] = field(default_factory=dict)  # job name -> (turkish, english)


def run_jobs(
    llm,
    bq,
    jobset: JobSet,
    *,
    scope,
    max_bytes: int,
    query_timeout: float,
    max_iterations: int,
    usage,
    resources=None,
    log: Callable[[str], None] = lambda m: None,
    verbose: bool = False,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    checker=None,
    dash_reasons: dict[str, str] | None = None,
    checkers: dict | None = None,
    skip: dict[str, str] | None = None,
) -> PipelineResult:
    """Run the jobs one after another. A failed job (or translation) becomes "-" and is reported in `failed`.
    Once *deadline* (a clock() reading) has passed, no LLM call is made: the remaining jobs become "-"."""
    system = build_system_prompt(scope, max_bytes, query_timeout)
    paragraphs: list[str] = []
    by_job: dict[str, tuple[str, str]] = {}
    failed: list[str] = []
    timed_out = False

    def expired() -> bool:
        return deadline is not None and clock() >= deadline

    for job in jobset.jobs:
        if skip and job.name in skip:  # no data for this topic: "-" without asking the model
            log(f"== job: {job.name} skipped ({skip[job.name]})")
            paragraphs += [MISSING, MISSING]
            by_job[job.name] = (MISSING, MISSING)
            continue
        if expired():
            log(f"  ! job {job.name} skipped: time limit reached")
            timed_out = True
            failed.append(job.name)
            paragraphs += [MISSING, MISSING]
            by_job[job.name] = (MISSING, MISSING)
            continue
        log(f"== job: {job.name}")
        started = time.monotonic()
        logger.info("job %s started (%d chars of goal)", job.name, len(job.goal))
        capture = CaptureReporter()
        toolbox = Toolbox(bq, capture, usage, resources, expect_paragraphs=1, checker=(checkers or {}).get(job.name, checker),
                          dash_reason=(dash_reasons or {}).get(job.name))
        agent = Agent(
            llm, toolbox, system=system, max_iterations=max_iterations, log=log, usage=usage, verbose=verbose,
            deadline=deadline, clock=clock,
        )
        turkish = MISSING
        english = MISSING
        try:
            agent.run(job.goal)
            turkish = one_paragraph(capture.markdown or MISSING)
            if expired():
                raise DeadlineExceeded("time limit reached before the translation")
            log(f"== translating: {job.name}")
            english = translate(llm, jobset.translate_prompt, turkish, usage)
        except DeadlineExceeded as e:
            log(f"  ! job {job.name} stopped: {e}")
            timed_out = True
            failed.append(job.name)
        except (AgentError, GoogleAPIError, GoogleAuthError) as e:
            log(f"  ! job {job.name} failed: {e}")
            logger.exception("job %s failed", job.name)
            failed.append(job.name)
        except Exception as e:  # translation call failures
            log(f"  ! translation of {job.name} failed: {type(e).__name__}: {e}")
            logger.exception("translation of %s failed", job.name)
            failed.append(job.name)
        else:
            logger.info("job %s done in %.1fs (turkish %d chars, english %d chars)", job.name, time.monotonic() - started, len(turkish), len(english))
        paragraphs += [turkish, english]
        by_job[job.name] = (turkish, english)
    return PipelineResult("\n\n".join(paragraphs), failed, timed_out, by_job)
