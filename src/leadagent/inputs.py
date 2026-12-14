"""Reads target startups from a CSV file.

Works with a plain file (name, website, description, city) and with a CSV
export of the outreach tracker (Startup, Was sie machen, Stadt, Prio).
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

from .models import TargetStartup

COLUMNS = {
    "name": ["name", "startup", "company"],
    "website": ["website", "url", "domain"],
    "description": ["description", "was sie machen", "beschreibung"],
    "city": ["city", "stadt"],
    "prio": ["prio", "priority"],
    "notes": ["notes", "notizen", "aufhänger / stelle"],
    # Known customers to skip, separated by ";" or "|".
    "exclude": ["exclude", "customers", "kunden", "ausschließen"],
}


def _pick(row: dict[str, str], key: str) -> str:
    lowered = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
    for alias in COLUMNS[key]:
        if lowered.get(alias):
            return lowered[alias]
    return ""


def load_targets(path: Path, prio: set[str] | None = None, limit: int | None = None) -> list[TargetStartup]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        sample = f.read(4096)
        f.seek(0)
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        rows = list(csv.DictReader(f, dialect=dialect))

    targets: list[TargetStartup] = []
    for row in rows:
        name = _pick(row, "name")
        if not name:
            continue
        if prio and _pick(row, "prio").upper() not in prio:
            continue
        targets.append(
            TargetStartup(
                name=name,
                website=_pick(row, "website") or None,
                description=_pick(row, "description"),
                city=_pick(row, "city") or None,
                notes=_pick(row, "notes"),
                exclude=[x.strip() for x in re.split(r"[;|]", _pick(row, "exclude")) if x.strip()],
            )
        )
        if limit and len(targets) >= limit:
            break
    return targets
