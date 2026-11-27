"""Prompts for each pipeline step.

Rules that hold for every step live in SYSTEM. Step prompts say what to do and
what the answer must contain.
"""

from __future__ import annotations

import json
from datetime import date

from .models import ICP, Candidate, LeadScores, TargetStartup

SYSTEM = """You research B2B sales leads for early-stage startups in the DACH region.

Rules:
- Work only from what public web sources say. Every claim about a company needs a source URL you actually opened or saw in search results. If you cannot find a source, say so instead of guessing.
- Leads are companies, not people. Name roles to contact (e.g. "Head of Procurement"), never individual people, and never collect personal email addresses or phone numbers.
- Prefer mid-sized companies the startup is unlikely to know already over famous enterprises.
- A lead needs a concrete, recent public signal: a funding round, a new site or warehouse, an acquisition, a job posting that shows the pain, a new product line, a regulation that hits them.
- Write in English. Keep company names as they appear in the source."""


def today() -> str:
    return date.today().isoformat()


def profile_prompt(t: TargetStartup) -> str:
    known = f"\nWhat we already know: {t.description}" if t.description else ""
    site = f"\nWebsite: {t.website}" if t.website else ""
    return f"""Today is {today()}.

Build the ideal customer profile (ICP) of this startup.

Startup: {t.name}{site}{known}

Read its website and recent press. Write up:
1. What it sells and to whom, in two sentences.
2. Target industries, typical customer size, and regions.
3. The job titles that buy or champion it.
4. Public events that would make a company need it right now (buying signals).
5. Traits that rule a company out.
6. Every customer, partner or investor it names publicly. These will be excluded as leads.
7. How confident you are, given the sources.

Give the URL of each source you used."""


def profile_extract_prompt(research: str) -> str:
    return f"Turn these research notes into the ideal customer profile.\n\n<notes>\n{research}\n</notes>"


def discover_prompt(t: TargetStartup, icp: ICP, n: int, exclude: list[str]) -> str:
    excluded = ", ".join(sorted(set(exclude))) or "none"
    return f"""Today is {today()}.

Find {n} companies that would be strong sales leads for {t.name} right now.

Ideal customer profile:
{icp.model_dump_json(indent=2)}

Search for buying signals from the last 6 months (news, press releases, job postings, trade press, registers). For each company give:
- company name, website, headquarters, size estimate
- the concrete signal, its month (YYYY-MM), and the URL that reports it
- one sentence on why it fits the profile

Do not include these companies: {excluded}.
Do not include companies that are themselves software startups competing with {t.name}.
Skip a company rather than invent a signal or a URL."""


def discover_extract_prompt(research: str) -> str:
    return (
        "Extract every company from these research notes as a candidate. "
        "Copy URLs exactly. Use 'unknown' where the notes give no value; "
        "leave source_url empty if the notes give none.\n\n"
        f"<notes>\n{research}\n</notes>"
    )


def score_prompt(t: TargetStartup, icp: ICP, candidates: list[Candidate]) -> str:
    rows = json.dumps([c.model_dump() for c in candidates], indent=2, ensure_ascii=False)
    return f"""Today is {today()}.

Score each candidate as a sales lead for {t.name}.

Ideal customer profile:
{icp.model_dump_json(indent=2)}

Candidates:
{rows}

Scores are integers from 0 to 5:
- icp_fit: industry, size, region and buyer all match = 5; one clear mismatch = 2 or less.
- signal_strength: the signal directly creates the pain the product solves = 5; only loosely related = 1.
- recency: last 3 months = 5, 3-6 months = 3, 6-12 months = 1, older or unknown = 0.
- non_obviousness: a mid-sized company the founders are unlikely to know = 5; a household name or likely existing customer = 0.

Judge each candidate on its own evidence. Score every candidate, using the company name exactly as given."""


def verify_prompt(candidates: list[Candidate]) -> str:
    rows = "\n".join(
        f"- {c.company}: claimed signal \"{c.signal}\" ({c.signal_date}), source: {c.source_url}"
        for c in candidates
    )
    return f"""Check each claim below by opening its source URL with web_fetch.

{rows}

For each company report:
- whether the page could be read,
- whether the page actually states the claimed signal for that company (be strict: a related but different event does not count),
- one sentence on what the page says."""


def verify_extract_prompt(research: str) -> str:
    return f"Turn these verification notes into one result per company.\n\n<notes>\n{research}\n</notes>"


def scores_template(c: Candidate) -> LeadScores:
    """Zero scores for a candidate the model failed to score."""
    return LeadScores(
        company=c.company,
        icp_fit=0,
        signal_strength=0,
        recency=0,
        non_obviousness=0,
        reasoning="Not scored by the model.",
        buyer_role="",
        opener="",
    )
