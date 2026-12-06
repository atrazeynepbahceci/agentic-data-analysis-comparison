from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


class ReportWriter:
    def __init__(
        self,
        reports_dir: Path,
        label: str,
        now: Callable[[], datetime] = datetime.now,
    ):
        self.reports_dir = Path(reports_dir)
        self.label = label
        self.now = now

    def write(self, markdown: str, bytes_scanned: int, extra_lines: Sequence[str] = ()) -> Path:
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        path = self.reports_dir / f"{self.label}-{self.now():%Y%m%d-%H%M%S}.md"
        footer = f"\n\n---\n- Toplam taranan (tahmini) byte: {bytes_scanned:,}\n"
        for line in extra_lines:
            footer += f"- {line}\n"
        path.write_text(markdown.rstrip() + footer, encoding="utf-8")
        logger.info("report file written: %s (%d chars, ~%s bytes scanned)", path, len(markdown), f"{bytes_scanned:,}")
        return path
