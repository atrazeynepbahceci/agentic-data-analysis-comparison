from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from google.api_core.exceptions import GoogleAPIError
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent_pipeline.tools.errors import ToolError

MAX_OUTPUT_CHARS = 50_000

logger = logging.getLogger(__name__)

def _dump(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


def _dump_query(result: dict) -> str:
    """Serialize a query result, halving the rows until it fits MAX_OUTPUT_CHARS."""
    out = _dump(result)
    while len(out) > MAX_OUTPUT_CHARS and result["rows"]:
        result = {
            **result,
            "rows": result["rows"][: len(result["rows"]) // 2],
            "truncated": True,
            "note": "output cut to fit the size limit; select fewer or narrower columns",
        }
        out = _dump(result)
    return out


class _NoArgs(BaseModel):
    pass


class _TableArgs(BaseModel):
    table: str = Field(description="Table name exactly as returned by list_tables, in dataset.table form")


class _SqlArgs(BaseModel):
    sql: str = Field(
        description="A single GoogleSQL SELECT; use fully qualified `project.dataset.table` names"
    )


class _ReportArgs(BaseModel):
    markdown: str = Field(description="The full report in Markdown")


def _arg(args: dict, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"missing required argument: {key}")
    return value


MAX_FORMAT_REJECTIONS = 2  # after this many bad drafts the report is written as is


def count_paragraphs(markdown: str) -> int:
    """Blocks of text separated by blank lines."""
    return len([block for block in re.split(r"\n\s*\n", markdown.strip()) if block.strip()])


def report_footer(bq, usage=None, resources=None) -> list[str]:
    """The lines (without bullets) that close every report."""
    lines = [f"BigQuery'de geçen süre: {bq.query_seconds:,.1f} sn"]
    if usage and usage.calls:
        lines.append(usage.footer())
    if resources:
        lines.append(resources.footer())
    return lines


class Toolbox:
    def __init__(self, bq, reporter, usage=None, resources=None, expect_paragraphs: int | None = None, checker=None,
                 dash_reason: str | None = None):
        self.bq = bq
        self.reporter = reporter
        self.usage = usage  # UsageMeter shared with the Agent (optional)
        self.resources = resources  # ResourceMeter (optional)
        self.report_path: Path | None = None
        self.expect_paragraphs = expect_paragraphs
        self._format_rejections = 0
        self.checker = checker  # ContentChecker (optional): problems send the paragraph back for a rewrite
        self._content_rejections = 0
        self.dash_reason = dash_reason  # set when the topic has data: a bare "-" is sent back for an analysis
        self.tools = [
            self._tool("list_tables", "List the tables in scope as dataset.table with type, row counts and sizes in bytes. "
                "Entries with queryable=false cannot be queried; do not run queries on them.", _NoArgs),
            self._tool("get_schema", "Get column names, types, modes and descriptions of one table in scope (dataset.table).", _TableArgs),
            self._tool(
                "run_query",
                "Run one read-only BigQuery SELECT. The cost is estimated first and the query is "
                "rejected when it would scan too many bytes. Results are row-limited.",
                _SqlArgs,
            ),
            self._tool("write_report", "Write the final Markdown report. Calling this ends the analysis.", _ReportArgs),
        ]

    def _tool(self, name: str, description: str, args_schema: type[BaseModel]) -> StructuredTool:
        def run(**kwargs) -> str:
            return self.call(name, kwargs)

        return StructuredTool.from_function(
            func=run, name=name, description=description, args_schema=args_schema
        )

    def call(self, name: str, args: dict) -> str:
        try:
            return self._dispatch(name, args)
        except GoogleAPIError as e:
            raise ToolError(f"BigQuery error: {e}") from e

    def _check_paragraphs(self, markdown: str) -> None:
        if not self.expect_paragraphs or self._format_rejections >= MAX_FORMAT_REJECTIONS:
            return
        found = count_paragraphs(markdown)
        if found != self.expect_paragraphs:
            self._format_rejections += 1
            logger.warning(
                "report rejected: %d paragraphs, expected %d (rejection %d of %d)",
                found, self.expect_paragraphs, self._format_rejections, MAX_FORMAT_REJECTIONS,
            )
            raise ToolError(
                f"the report has {found} paragraphs but exactly {self.expect_paragraphs} are required "
                "(paragraphs are separated by one blank line; no titles or lists). Rewrite the whole report "
                "with exactly that many paragraphs and call write_report again; use \"-\" for a paragraph "
                "whose data is missing."
            )

    def _check_content(self, markdown: str) -> None:
        problems = []
        if self.dash_reason and markdown.strip() == "-":
            problems.append(f'"-" is only for a topic without data, but {self.dash_reason}: analyse it')
        elif self.checker is not None:
            problems = self.checker.problems(markdown)
        if not problems:
            return
        if self._content_rejections >= MAX_FORMAT_REJECTIONS:
            logger.warning("report written with content problems after %d rewrites: %s",
                           self._content_rejections, "; ".join(problems))
            return
        self._content_rejections += 1
        logger.warning(
            "report rejected (rewrite %d of %d): %s", self._content_rejections, MAX_FORMAT_REJECTIONS, "; ".join(problems)
        )
        raise ToolError(
            "the paragraph cannot be saved yet: " + "; ".join(problems)
            + ". Fix these and call write_report again with the whole paragraph."
        )

    def _dispatch(self, name: str, args: dict) -> str:
        if name == "list_tables":
            return _dump(self.bq.list_tables())
        if name == "get_schema":
            return _dump(self.bq.get_schema(_arg(args, "table")))
        if name == "run_query":
            return _dump_query(self.bq.run_query(_arg(args, "sql")))
        if name == "write_report":
            markdown = _arg(args, "markdown")
            self._check_content(markdown)
            self._check_paragraphs(markdown)
            self.report_path = self.reporter.write(
                markdown, self.bq.bytes_scanned, report_footer(self.bq, self.usage, self.resources)
            )
            logger.info("report written: %s (%d chars)", self.report_path, len(markdown))
            return f"Report written to {self.report_path}"
        raise ToolError(f"unknown tool: {name}")
