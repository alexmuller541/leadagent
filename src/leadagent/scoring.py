"""Deterministic filtering and ranking.

The model only gives sub-scores. Weighting, filtering and the final ranking
happen here in plain code, so they are testable and the same run twice gives
the same order.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from .models import Candidate, Lead, LeadScores, Verification

_LEGAL_FORMS = r"\b(gmbh|ag|se|kg|co|ug|mbh|inc|ltd|llc|bv|s\.?a\.?|& co\.? kg)\b"


def normalize_name(name: str) -> str:
    """'Müller Logistik GmbH & Co. KG' -> 'müller logistik'."""
    n = name.lower()
    n = re.sub(_LEGAL_FORMS, " ", n)
    n = re.sub(r"[^\w\s]", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def domain_of(url: str) -> str:
    if not url:
        return ""
    host = urlparse(url if "://" in url else f"https://{url}").netloc.lower()
    return host.removeprefix("www.")


def clamp(value: int, low: int = 0, high: int = 5) -> int:
    return max(low, min(high, int(value)))


def total_score(s: LeadScores, weights: dict[str, float]) -> float:
    """Weighted average of the sub-scores, scaled to 0-100."""
    if abs(sum(weights.values()) - 1.0) > 1e-6:
        raise ValueError("score weights must add up to 1")
    raw = sum(clamp(getattr(s, key)) * w for key, w in weights.items())
    return round(raw / 5 * 100, 1)


def is_excluded(name: str, excluded: set[str]) -> bool:
    """name and excluded are already normalized. Also catches longer forms,
    e.g. 'boehringer ingelheim pharma' when 'boehringer ingelheim' is excluded.
    Whole words only, so 'obi' does not hit 'mobile'."""
    padded = f" {name} "
    return any(e and f" {e} " in padded for e in excluded)


def prefilter(
    candidates: list[Candidate], exclude: list[str]
) -> tuple[list[Candidate], list[tuple[Candidate, str]]]:
    """Drop duplicates, excluded companies and candidates without a source.

    Returns (kept, rejected-with-reason).
    """
    excluded = {normalize_name(e) for e in exclude if e.strip()}
    seen_names: set[str] = set()
    seen_domains: set[str] = set()
    kept: list[Candidate] = []
    rejected: list[tuple[Candidate, str]] = []

    for c in candidates:
        name = normalize_name(c.company)
        domain = domain_of(c.website)
        if not name:
            rejected.append((c, "no company name"))
        elif is_excluded(name, excluded):
            rejected.append((c, "known customer, partner or excluded"))
        elif name in seen_names or (domain and domain in seen_domains):
            rejected.append((c, "duplicate"))
        elif not c.source_url.startswith(("http://", "https://")):
            rejected.append((c, "no source URL"))
        else:
            kept.append(c)
            seen_names.add(name)
            if domain:
                seen_domains.add(domain)
    return kept, rejected


def match_verification(company: str, results: list[Verification]) -> Verification | None:
    """Find the check for a company. The model often writes the name back a
    little differently ("Eitel (Speditionsfirma), Nagold" for "Eitel
    (Speditionsfirma)"), so fall back to one name containing the other."""
    key = normalize_name(company)
    if not key:
        return None
    for v in results:
        if normalize_name(v.company) == key:
            return v
    for v in results:
        other = normalize_name(v.company)
        # Short names like "ag" or "bau" would match almost anything.
        if min(len(other), len(key)) >= 4 and (other in key or key in other):
            return v
    # Last resort: compare without additions in brackets or after a comma,
    # e.g. "Schwarz Produktion (Bonback, Halle)" vs "(Bonback bakery, Halle)".
    base = _base_name(company)
    for v in results:
        if len(base) >= 4 and _base_name(v.company) == base:
            return v
    return None


def _base_name(name: str) -> str:
    return normalize_name(re.sub(r"\(.*?\)|,.*$", "", name))


def match_scores(candidates: list[Candidate], scores: list[LeadScores]) -> list[tuple[Candidate, LeadScores | None]]:
    by_name = {normalize_name(s.company): s for s in scores}
    return [(c, by_name.get(normalize_name(c.company))) for c in candidates]


def rank(leads: list[Lead]) -> list[Lead]:
    return sorted(leads, key=lambda lead: (-lead.total, lead.candidate.company.lower()))


def select(leads: list[Lead], k: int, require_verified: bool) -> tuple[list[Lead], list[Lead]]:
    """Pick the top k leads. Returns (chosen, rejected)."""
    chosen: list[Lead] = []
    rejected: list[Lead] = []
    for lead in rank(leads):
        v = lead.verification
        if v is not None and not v.source_supports_signal:
            lead.reject_reason = "source does not confirm the signal"
            rejected.append(lead)
        elif require_verified and v is None:
            lead.reject_reason = "not verified"
            rejected.append(lead)
        elif len(chosen) < k:
            chosen.append(lead)
        else:
            lead.reject_reason = "below the top picks"
            rejected.append(lead)
    return chosen, rejected
