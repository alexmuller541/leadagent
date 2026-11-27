"""Measures lead quality from your own labels.

After a run, open leads.csv, write `good` or `bad` in the label column for the
leads you checked by hand, then run `leadagent eval <run folder>`.

A lead is `good` if you would send it to the founder: the company exists, the
signal is real and recent, and it fits what the startup sells.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path


@dataclass
class EvalReport:
    leads: int
    labeled: int
    good: int
    verified: int
    precision: float | None
    verified_rate: float
    verified_precision: float | None
    cost_usd: float
    cost_per_good_lead: float | None
    per_startup: dict[str, dict[str, int]]

    def render(self) -> str:
        def pct(x: float | None) -> str:
            return "n/a" if x is None else f"{x:.0%}"

        lines = [
            f"Leads in run:            {self.leads}",
            f"Labeled:                 {self.labeled}",
            f"Precision (good/labeled): {pct(self.precision)}",
            f"Source confirmed:        {pct(self.verified_rate)}",
            f"Precision when confirmed: {pct(self.verified_precision)}",
            f"Cost of run:             ${self.cost_usd:.2f}",
            "Cost per good lead:      "
            + ("n/a" if self.cost_per_good_lead is None else f"${self.cost_per_good_lead:.2f}"),
            "",
            "Per startup (good / labeled / leads):",
        ]
        for name, c in sorted(self.per_startup.items()):
            lines.append(f"  {name}: {c['good']} / {c['labeled']} / {c['leads']}")
        return "\n".join(lines)


def evaluate(run_dir: Path) -> EvalReport:
    with (run_dir / "leads.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    cost = 0.0
    usage_path = run_dir / "usage.json"
    if usage_path.exists():
        usage = json.loads(usage_path.read_text(encoding="utf-8"))
        cost = sum(step.get("cost_usd", 0.0) for step in usage.get("steps", {}).values())

    per: dict[str, dict[str, int]] = defaultdict(lambda: {"leads": 0, "labeled": 0, "good": 0})
    labeled = good = verified = verified_labeled = verified_good = 0
    for r in rows:
        label = (r.get("label") or "").strip().lower()
        is_verified = r.get("verified") == "yes"
        p = per[r["startup"]]
        p["leads"] += 1
        verified += is_verified
        if label in ("good", "bad"):
            labeled += 1
            p["labeled"] += 1
            if is_verified:
                verified_labeled += 1
            if label == "good":
                good += 1
                p["good"] += 1
                if is_verified:
                    verified_good += 1

    return EvalReport(
        leads=len(rows),
        labeled=labeled,
        good=good,
        verified=verified,
        precision=good / labeled if labeled else None,
        verified_rate=verified / len(rows) if rows else 0.0,
        verified_precision=verified_good / verified_labeled if verified_labeled else None,
        cost_usd=cost,
        cost_per_good_lead=cost / good if good else None,
        per_startup=dict(per),
    )
