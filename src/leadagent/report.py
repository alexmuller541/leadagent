"""Writes results: one Markdown brief per startup, a CSV of all leads, a JSON log."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .models import Lead, StartupResult
from .pipeline import slugify

CSV_FIELDS = [
    "startup",
    "rank",
    "company",
    "total",
    "icp_fit",
    "signal_strength",
    "recency",
    "non_obviousness",
    "signal",
    "signal_date",
    "source_url",
    "verified",
    "buyer_role",
    "opener",
    "website",
    "headquarters",
    "label",  # fill in by hand: good / bad, for `leadagent eval`
]


def _verified(lead: Lead) -> str:
    v = lead.verification
    if v is None:
        return "not checked"
    return "yes" if v.source_supports_signal else "no"


def markdown_brief(r: StartupResult) -> str:
    """A short brief you can paste into the message to the founder."""
    lines = [f"# Leads for {r.target.name}", ""]
    lines += [
        f"**What they sell:** {r.icp.product_summary}",
        f"**Who buys:** {', '.join(r.icp.buyer_roles)} at {r.icp.company_size} companies "
        f"in {', '.join(r.icp.target_industries)}",
        f"**Profile confidence:** {r.icp.confidence}",
        "",
    ]
    if not r.leads:
        lines += ["No lead passed the checks. See the rejected list below.", ""]
    for i, lead in enumerate(r.leads, 1):
        c, s = lead.candidate, lead.scores
        lines += [
            f"## {i}. {c.company} ({c.headquarters}) — score {lead.total:.0f}/100",
            "",
            f"- **Why now:** {c.signal} ({c.signal_date}) — [source]({c.source_url})",
            f"- **Why it fits:** {c.why_fit}",
            f"- **Contact:** {s.buyer_role}",
            f"- **Opener:** {s.opener}",
            f"- **Source checked:** {_verified(lead)}"
            + (f" — {lead.verification.note}" if lead.verification else ""),
            "",
        ]
    if r.rejected:
        lines += ["## Rejected", "", "| Company | Reason | Score |", "|---|---|---|"]
        for lead in r.rejected:
            reason = lead.reject_reason or ""
            if lead.verification and not lead.verification.source_supports_signal:
                reason += f": {lead.verification.note}"
            lines.append(f"| {lead.candidate.company} | {reason} | {lead.total:.0f} |")
        lines.append("")
    lines.append(f"_Estimated cost of this run: ${r.cost_usd:.2f}_")
    return "\n".join(lines) + "\n"


def csv_rows(r: StartupResult) -> list[dict[str, str | float | int]]:
    rows = []
    for i, lead in enumerate(r.leads, 1):
        c, s = lead.candidate, lead.scores
        rows.append(
            {
                "startup": r.target.name,
                "rank": i,
                "company": c.company,
                "total": lead.total,
                "icp_fit": s.icp_fit,
                "signal_strength": s.signal_strength,
                "recency": s.recency,
                "non_obviousness": s.non_obviousness,
                "signal": c.signal,
                "signal_date": c.signal_date,
                "source_url": c.source_url,
                "verified": _verified(lead),
                "buyer_role": s.buyer_role,
                "opener": s.opener,
                "website": c.website,
                "headquarters": c.headquarters,
                "label": "",
            }
        )
    return rows


def write_results(results: list[StartupResult], out_dir: Path, usage: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in results:
        d = out_dir / slugify(r.target.name)
        d.mkdir(parents=True, exist_ok=True)
        (d / "leads.md").write_text(markdown_brief(r), encoding="utf-8")
        (d / "result.json").write_text(r.model_dump_json(indent=2), encoding="utf-8")

    csv_path = out_dir / "leads.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in results:
            w.writerows(csv_rows(r))

    (out_dir / "usage.json").write_text(json.dumps(usage, indent=2), encoding="utf-8")
    return csv_path
