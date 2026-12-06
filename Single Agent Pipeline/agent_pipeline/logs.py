"""Logging for Agent pipeline. Library modules only call logging.getLogger(__name__); the CLI calls setup() once, which
sends every record to the terminal (stderr) and to a daily log file."""
from __future__ import annotations

import contextlib
import contextvars
import copy
import logging
import logging.handlers
import sys
from pathlib import Path

LOGGER_NAME = "agent_pipeline"
LOG_FILE = "agent_pipeline.log"
DEFAULT_DIR = "logs"
DEFAULT_KEEP_DAYS = 30
OFF = {"off", "none", "false", "0"}
FILE_FORMAT = "%(asctime)s %(levelname)-7s %(filename)s:%(lineno)d %(name)s: %(line_prefix)s%(message)s"
CONSOLE_FORMAT = "%(asctime)s %(levelname)-7s %(filename)s:%(lineno)d %(line_prefix)s%(message)s"

_handlers: list[logging.Handler] = []
_line: contextvars.ContextVar[str | None] = contextvars.ContextVar("agent_pipeline_line", default=None)


@contextlib.contextmanager
def in_line(line: str):
    """Every record logged inside this block (in this thread) is prefixed with "[<line>] "."""
    token = _line.set(line)
    try:
        yield
    finally:
        _line.reset(token)


class _LineFilter(logging.Filter):
    """Sets record.line_prefix; on the handlers, so records of every agent_pipeline.* logger get it."""

    def filter(self, record: logging.LogRecord) -> bool:
        line = _line.get()
        record.line_prefix = f"[{line}] " if line else ""
        return True


class _ConsoleFormatter(logging.Formatter):
    """Same records as the file, short time stamps and no tracebacks (those stay in the file)."""

    def __init__(self):
        super().__init__(CONSOLE_FORMAT, datefmt="%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        record = copy.copy(record)
        record.exc_info = record.exc_text = None
        return super().format(record)


def _daily_name(default_name: str) -> str:
    """logs/agent_pipeline.log.2026-10-13 -> logs/agent_pipeline-2026-10-13.log"""
    path = Path(default_name)
    stem, _, day = path.name.partition(".log.")
    return str(path.with_name(f"{stem}-{day}.log")) if day else default_name


def reset() -> None:
    """Remove the handlers setup() installed (tests, repeated runs)."""
    root = logging.getLogger(LOGGER_NAME)
    while _handlers:
        handler = _handlers.pop()
        root.removeHandler(handler)
        handler.close()


def setup(
    log_dir: str | Path | None = DEFAULT_DIR,
    level: str = "DEBUG",
    *,
    verbose: bool = False,
    keep_days: int = DEFAULT_KEEP_DAYS,
) -> Path | None:
    """Terminal: INFO and up (DEBUG with *verbose*). File: <log_dir>/agent_pipeline.log, rotated at midnight into
    agent_pipeline-YYYY-MM-DD.log and kept for *keep_days* days, at *level* (default DEBUG = everything).
    log_dir "off"/"none" or empty disables the file. Returns the log file, or None when there is none or the
    folder is not writable (logging must never stop an analysis). Safe to call repeatedly."""
    reset()
    root = logging.getLogger(LOGGER_NAME)
    root.setLevel(logging.DEBUG)
    root.propagate = False

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(_ConsoleFormatter())
    console.addFilter(_LineFilter())
    root.addHandler(console)
    _handlers.append(console)

    if not log_dir or str(log_dir).strip().lower() in OFF:
        return None
    try:
        directory = Path(log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / LOG_FILE
        handler = logging.handlers.TimedRotatingFileHandler(
            path, when="midnight", backupCount=keep_days, encoding="utf-8"
        )
    except OSError as e:
        logging.getLogger(__name__).warning("log file disabled: cannot write to %s (%s)", log_dir, e.strerror)
        return None
    handler.namer = _daily_name
    resolved = logging.getLevelName(level.strip().upper())
    handler.setLevel(resolved if isinstance(resolved, int) else logging.DEBUG)
    handler.setFormatter(logging.Formatter(FILE_FORMAT))
    handler.addFilter(_LineFilter())
    root.addHandler(handler)
    _handlers.append(handler)
    return path
