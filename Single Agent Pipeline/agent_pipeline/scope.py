from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agent_pipeline.errors import ConfigError

_DATASET = re.compile(r"\w+")
_TABLE = re.compile(r"[\w\-$ ]+")


@dataclass(frozen=True)
class Scope:
    """What the agent may read: whole datasets and/or individual tables of one project."""

    project: str
    datasets: tuple[str, ...] = ()
    tables: tuple[tuple[str, str], ...] = ()  # (dataset, table)

    @property
    def label(self) -> str:
        if len(self.datasets) == 1 and not self.tables:
            return self.datasets[0]
        if not self.datasets and len(self.tables) == 1:
            return re.sub(r"[^\w\-]+", "_", "_".join(self.tables[0]))
        return "multi"

    def describe(self) -> str:
        lines = []
        if self.datasets:
            lines.append("Dataset'ler (tüm tabloları): " + ", ".join(f"`{self.project}.{d}`" for d in self.datasets))
        if self.tables:
            lines.append("Tablolar: " + ", ".join(f"`{self.project}.{d}.{t}`" for d, t in self.tables))
        return "\n".join(lines)


def _split(values: Sequence[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def parse_scope(
    project: str,
    env: Mapping[str, str],
    datasets: Sequence[str] | None = None,
    tables: Sequence[str] | None = None,
) -> Scope:
    if datasets or tables:  # flags replace the environment scope entirely
        raw_datasets = _split(datasets or [])
        raw_tables = _split(tables or [])
    else:
        raw_datasets = _split([env.get("BQ_DATASETS", "")])
        raw_tables = _split([env.get("BQ_TABLES", "")])
        if not raw_datasets and not raw_tables:
            # Legacy single dataset: only when the new variables are unset, so a leftover
            # `export BQ_DATASET=...` can never silently widen an explicit scope.
            raw_datasets = _split([env.get("BQ_DATASET", "")])

    for name in raw_datasets:
        if "." in name:
            raise ConfigError(
                f"dataset adı nokta içeremez ({name!r}); tablo vermek için BQ_TABLES / --table kullanın (dataset.tablo)"
            )
        if not _DATASET.fullmatch(name):
            raise ConfigError(f"geçersiz dataset adı: {name!r}")

    parsed: list[tuple[str, str]] = []
    for entry in raw_tables:
        parts = entry.split(".")
        if len(parts) != 2 or not _DATASET.fullmatch(parts[0]) or not _TABLE.fullmatch(parts[1]):
            raise ConfigError(f"tablo 'dataset.tablo' biçiminde olmalı (proje BQ_PROJECT ile verilir): {entry!r}")
        parsed.append((parts[0], parts[1]))

    if not raw_datasets and not parsed:
        raise ConfigError("missing BQ_DATASETS / BQ_TABLES (or --dataset / --table)")
    return Scope(project, tuple(raw_datasets), tuple(parsed))
