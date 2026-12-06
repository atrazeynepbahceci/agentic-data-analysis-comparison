from __future__ import annotations

import logging
import re
import textwrap
import time
from collections.abc import Callable

from google.api_core.exceptions import GoogleAPICallError
from google.cloud import bigquery

from agent_pipeline.config import DEFAULT_QUERY_TIMEOUT
from agent_pipeline.scope import Scope
from agent_pipeline.tools.errors import ToolError


class QueryRejected(ToolError):
    """The query violates a safety rule (not a single SELECT, too expensive, ...)."""


class QueryTimeout(ToolError):
    """The query kept running past the time limit and was cancelled."""


# Comments, string literals and backtick identifiers are blanked out before
# looking for statement separators, so a ';' inside them is not a separator.
_IGNORABLE = re.compile(
    r"""
      --[^\n]*
    | \#[^\n]*
    | /\*.*?\*/
    | '''.*?'''
    | \"\"\".*?\"\"\"
    | '(?:\\.|[^'\\])*'
    | "(?:\\.|[^"\\])*"
    | `[^`]*`
    """,
    re.S | re.X,
)


def validate_select(sql: str) -> None:
    """Lexical guard: exactly one statement, starting with SELECT or WITH.

    The authoritative check is the dry-run statement type in
    ``BigQueryTools.run_query``; this rejects obvious misuse before any API call.
    """
    stripped = _IGNORABLE.sub(" ", sql)
    stripped = re.sub(r"[;\s]+$", "", stripped).strip()
    if not stripped:
        raise QueryRejected("empty query")
    if ";" in stripped:
        raise QueryRejected("only a single statement is allowed")
    first = stripped.split(None, 1)[0].lstrip("(").upper()
    if first not in {"SELECT", "WITH"}:
        raise QueryRejected("only SELECT / WITH ... SELECT queries are allowed")
    # Defence in depth: EXTERNAL_QUERY reaches databases outside BigQuery and its
    # referenced_tables behaviour is unverified, so the allow-list cannot vouch for it.
    if re.search(r"\bEXTERNAL_QUERY\s*\(", stripped, re.I):
        raise QueryRejected("EXTERNAL_QUERY is not allowed")


def _field(f) -> dict:
    out = {
        "name": f.name,
        "type": f.field_type,
        "mode": f.mode,
        "description": f.description or "",
    }
    if f.fields:
        out["fields"] = [_field(sub) for sub in f.fields]
    return out


def _dry_run_config() -> bigquery.QueryJobConfig:
    return bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)


_VIEW_TYPES = {"VIEW", "MATERIALIZED_VIEW"}
_UNQUERYABLE_NOTE = (
    "this view cannot be queried (the service account lacks access to its underlying "
    "tables, or it is invalid); do not query it"
)


def _qualified(ref) -> str:
    return f"{ref.project}.{ref.dataset_id}.{ref.table_id}"


logger = logging.getLogger(__name__)


class BigQueryTools:
    def __init__(
        self,
        client,
        scope: Scope,
        *,
        max_bytes: int,
        max_rows: int,
        query_timeout: float = DEFAULT_QUERY_TIMEOUT,
        log: Callable[[str], None] = lambda m: None,
    ):
        self.client = client
        self.scope = scope
        self.max_bytes = max_bytes
        self.max_rows = max_rows
        self.query_timeout = query_timeout
        self.bytes_scanned = 0
        self.query_seconds = 0.0  # wall time spent inside run_query (dry run, job, waiting for rows)
        self._log = log
        self.warnings: list[str] = []
        self._tables: dict[str, object] | None = None  # "dataset.table" -> bigquery table
        self._allowed: set[str] = set()  # fully qualified project.dataset.table
        self._unqueryable: set[str] = set()  # views whose expansion failed

    def _ref(self, key: str) -> str:
        return f"{self.scope.project}.{key}"

    def prepare(self) -> None:
        """Resolve the tables in scope and the allow-list once. Raises on API errors; retryable."""
        if self._tables is not None:
            return
        tables: dict[str, object] = {}
        for dataset in self.scope.datasets:
            for item in self.client.list_tables(f"{self.scope.project}.{dataset}"):
                key = f"{dataset}.{item.table_id}"
                tables[key] = self.client.get_table(self._ref(key))
        for dataset, table in self.scope.tables:
            key = f"{dataset}.{table}"
            if key not in tables:
                tables[key] = self.client.get_table(self._ref(key))

        allowed = {self._ref(key) for key in tables}
        warnings: list[str] = []
        unqueryable: set[str] = set()
        for key, table in tables.items():
            if table.table_type not in _VIEW_TYPES:
                continue
            # A query on a view reports its underlying tables, not the view: allow those too.
            try:
                job = self.client.query(f"SELECT * FROM `{self._ref(key)}`", job_config=_dry_run_config())
            except GoogleAPICallError as e:
                warnings.append(f"cannot expand view {key}: {e}")
                unqueryable.add(key)
                continue
            allowed |= {_qualified(ref) for ref in (job.referenced_tables or [])}
        self._tables = tables
        self._allowed = allowed
        self._unqueryable = unqueryable
        self.warnings = warnings
        logger.info(
            "scope resolved: %d tables (%d views expanded, %d not queryable), %d allowed table refs",
            len(tables), sum(1 for t in tables.values() if t.table_type in _VIEW_TYPES), len(unqueryable), len(allowed),
        )
        for warning in warnings:
            logger.warning("%s", warning)

    def fork(self, log: Callable[[str], None] | None = None) -> BigQueryTools:
        """A copy for one production line: same client and resolved scope (shared, read-only), own counters."""
        self.prepare()
        child = BigQueryTools(
            self.client,
            self.scope,
            max_bytes=self.max_bytes,
            max_rows=self.max_rows,
            query_timeout=self.query_timeout,
            log=log or self._log,
        )
        child._tables = self._tables
        child._allowed = self._allowed
        child._unqueryable = self._unqueryable
        child.warnings = self.warnings
        return child

    def list_tables(self) -> list[dict]:
        self.prepare()
        out = []
        for key, t in self._tables.items():
            row = {"name": key, "type": t.table_type, "rows": t.num_rows, "bytes": t.num_bytes}
            if key in self._unqueryable:
                row.update(queryable=False, note=_UNQUERYABLE_NOTE)
            out.append(row)
        return out

    def _table_key(self, name: str) -> str:
        """"ds.t", "`ds.t`" or "<this project>.ds.t" -> "ds.t"; anything else is returned unchanged."""
        name = name.strip().strip("`").strip()
        prefix = f"{self.scope.project}."
        return name[len(prefix):] if name.startswith(prefix) else name

    def get_schema(self, table: str) -> dict:
        self.prepare()
        table = self._table_key(table)
        if table not in self._tables:
            raise ToolError(
                f"table {table!r} is not in scope; use a name returned by list_tables (dataset.table)"
            )
        t = self._tables[table]
        out = {
            "table": table,
            "type": t.table_type,
            "rows": t.num_rows,
            "columns": [_field(f) for f in t.schema],
        }
        if table in self._unqueryable:
            out.update(queryable=False, note=_UNQUERYABLE_NOTE)
        return out

    def _cancel(self, job) -> None:
        """Best effort: a cancel that fails must not hide the timeout."""
        try:
            job.cancel()
        except GoogleAPICallError as e:
            self._log(f"  ! could not cancel the job: {e}")
            logger.warning("could not cancel the BigQuery job %s: %s", getattr(job, "job_id", "?"), e)

    def run_query(self, sql: str) -> dict:
        start = time.monotonic()
        failure = None
        try:
            result = self._run_query(sql)
        except Exception as e:
            failure = e
            raise
        finally:
            elapsed = time.monotonic() - start
            self.query_seconds += elapsed
            if failure is None:
                logger.info(
                    "query ok in %.1fs: %d of %d rows, ~%s bytes",
                    elapsed, len(result["rows"]), result["total_rows"], f"{result['estimated_bytes']:,}",
                )
            elif isinstance(failure, QueryRejected):
                logger.warning("query rejected: %s", failure)
            elif isinstance(failure, QueryTimeout):
                logger.warning("query timed out after %.1fs", elapsed)
            else:
                logger.warning("query failed after %.1fs: %s: %s", elapsed, type(failure).__name__, failure)
        return result

    def _run_query(self, sql: str) -> dict:
        self._log("  sql:\n" + textwrap.indent(sql.strip(), "    "))
        validate_select(sql)
        self.prepare()
        dry = self.client.query(sql, job_config=_dry_run_config())
        if dry.statement_type != "SELECT":
            raise QueryRejected(f"statement type {dry.statement_type} is not allowed")
        outside = sorted({_qualified(ref) for ref in (dry.referenced_tables or [])} - self._allowed)
        if outside:
            shown = ", ".join(outside[:5]) + (" ..." if len(outside) > 5 else "")
            raise QueryRejected(
                f"query touches tables outside the allowed scope: {shown}; "
                "use only the tables returned by list_tables"
            )
        estimate = dry.total_bytes_processed or 0
        if estimate > self.max_bytes:
            raise QueryRejected(
                f"estimated {estimate:,} bytes exceeds the {self.max_bytes:,} byte limit; "
                "narrow it with filters, a partition column, fewer columns or LIMIT"
            )
        job = self.client.query(
            sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=self.max_bytes)
        )
        try:
            result = job.result(max_results=self.max_rows, timeout=self.query_timeout)
        except TimeoutError:
            self._cancel(job)
            self.bytes_scanned += estimate  # the job may have scanned it before it was cancelled
            raise QueryTimeout(
                f"query was still running after about {self.query_timeout:.0f}s and was cancelled; "
                "it is too slow: aggregate or filter first, avoid self-joins, cross joins and "
                "UNNEST explosions, narrow the date range, then retry with a lighter query"
            ) from None
        rows = [dict(r) for r in result]
        total = result.total_rows if result.total_rows is not None else len(rows)
        self.bytes_scanned += estimate
        self._log(f"  ok: {len(rows)} of {total} rows, ~{estimate:,} bytes")
        return {
            "columns": [f.name for f in result.schema],
            "rows": rows,
            "total_rows": total,
            "truncated": total > len(rows),
            "estimated_bytes": estimate,
        }
