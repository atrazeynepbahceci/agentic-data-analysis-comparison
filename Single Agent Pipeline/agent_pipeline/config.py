from dataclasses import dataclass
from pathlib import Path

from agent_pipeline.errors import ConfigError
from agent_pipeline.scope import Scope

DEFAULT_QUERY_TIMEOUT = 60.0  # seconds a single BigQuery query may run
DEFAULT_LINE_WORKERS = 6  # production lines analysed at the same time
DEFAULT_LINE_TIMEOUT = 1500.0  # seconds one production line may run (25 minutes)
DEFAULT_ANALYSIS_DAYS = 90  # the jobs analyse this many days back from today
DEFAULT_REPORT_FONT_PX = 24  # font size of the HTML paragraphs in the results table
DEFAULT_RESULTS_TABLE = "ai.production_lines_ai_results"


def parse_seconds(name: str, raw: str, default: float) -> float:
    """Parse a positive number of seconds; blank means *default*. Errors name *name*."""
    raw = raw.strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number of seconds, got {raw!r}") from None
    if not 0 < value < float("inf"):
        raise ConfigError(f"{name} must be greater than 0 seconds, got {raw!r}")
    return value


def parse_bool(name: str, raw: str, default: bool) -> bool:
    """true/false, yes/no, 1/0, on/off (any case); blank means *default*. Errors name *name*."""
    value = raw.strip().lower()
    if not value:
        return default
    if value in ("true", "yes", "1", "on"):
        return True
    if value in ("false", "no", "0", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {raw.strip()!r}")


def parse_count(name: str, raw: str, default: int) -> int:
    """Parse a whole number of at least 1; blank means *default*. Errors name *name*."""
    raw = raw.strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number (1 or more), got {raw!r}") from None
    if value < 1:
        raise ConfigError(f"{name} must be at least 1, got {raw!r}")
    return value


def parse_line_workers(raw: str) -> int:
    """How many production lines run at once; blank means DEFAULT_LINE_WORKERS."""
    raw = raw.strip()
    if not raw:
        return DEFAULT_LINE_WORKERS
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"LINE_WORKERS must be a whole number (1 or more), got {raw!r}") from None
    if value < 1:
        raise ConfigError(f"LINE_WORKERS must be at least 1, got {raw!r}")
    return value


@dataclass(frozen=True)
class Config:
    scope: Scope
    goal: str
    max_bytes: int = 1_000_000_000
    max_rows: int = 200
    max_iterations: int = 20
    query_timeout: float = DEFAULT_QUERY_TIMEOUT
    reports_dir: Path = Path("reports")
