"""Data shapes passed between pipeline steps.

The *List models are the structured-output schemas the model must fill in.
Score fields are plain ints and are clamped to 0..5 in scoring.py, so a
slightly off value never crashes a run.
"""

from typing import Literal

from pydantic import BaseModel, Field


class TargetStartup(BaseModel):
    """The startup you want to give leads to."""

    name: str
    website: str | None = None
    description: str = ""
    city: str | None = None
    notes: str = ""
    exclude: list[str] = Field(
        default_factory=list,
        description="Companies you already know are customers or partners, e.g. from the logo wall.",
    )


class ICP(BaseModel):
    """Ideal customer profile of the target startup."""

    product_summary: str = Field(description="What the startup sells, in one or two sentences.")
    target_industries: list[str] = Field(description="Industries the startup sells into.")
    company_size: str = Field(description="Typical customer size, e.g. '50-500 employees, Mittelstand'.")
    geography: list[str] = Field(description="Regions or countries the startup sells in.")
    buyer_roles: list[str] = Field(description="Job titles that buy or champion the product.")
    buying_signals: list[str] = Field(
        description="Public events that make a company likely to buy now, e.g. 'new warehouse opened'."
    )
    disqualifiers: list[str] = Field(description="Traits that make a company a poor fit.")
    known_customers: list[str] = Field(
        description="Customers, partners or investors named publicly. These are excluded as leads."
    )
    confidence: Literal["low", "medium", "high"] = Field(
        description="How well the public sources support this profile."
    )


class Candidate(BaseModel):
    company: str
    website: str = Field(description="Company homepage, or '' if unknown.")
    headquarters: str = Field(description="City and country.")
    size_estimate: str = Field(description="Employees or revenue band, or 'unknown'.")
    signal: str = Field(description="The concrete public event that makes this company a lead now.")
    signal_date: str = Field(description="YYYY-MM of the signal, or 'unknown'.")
    source_url: str = Field(description="URL of the page that reports the signal.")
    why_fit: str = Field(description="Why this company matches the ideal customer profile.")


class CandidateList(BaseModel):
    candidates: list[Candidate]


class LeadScores(BaseModel):
    company: str = Field(description="Exactly as given in the candidate list.")
    icp_fit: int = Field(description="0-5: how well the company matches the profile.")
    signal_strength: int = Field(description="0-5: how strongly the signal implies a need now.")
    recency: int = Field(description="0-5: 5 = last 3 months, 3 = last 6 months, 0 = unknown or older than a year.")
    non_obviousness: int = Field(
        description="0-5: 5 = the startup is unlikely to know this lead already, 0 = famous or obvious."
    )
    reasoning: str = Field(description="Two sentences on the scores.")
    buyer_role: str = Field(description="Job title to contact at the lead. A role, never a person's name.")
    opener: str = Field(description="One sentence a salesperson could open with, referring to the signal.")


class ScoreList(BaseModel):
    scores: list[LeadScores]


class Verification(BaseModel):
    company: str = Field(description="Exactly as given.")
    source_reachable: bool = Field(description="True if the source page could be read.")
    source_supports_signal: bool = Field(description="True only if the page states the claimed signal.")
    note: str = Field(description="One sentence: what the page says, or why it could not be checked.")


class VerificationList(BaseModel):
    results: list[Verification]


class Lead(BaseModel):
    """A candidate with its scores, verification and final score."""

    candidate: Candidate
    scores: LeadScores
    verification: Verification | None = None
    total: float = 0.0
    reject_reason: str | None = None


class StartupResult(BaseModel):
    target: TargetStartup
    icp: ICP
    leads: list[Lead]
    rejected: list[Lead] = []
    cost_usd: float = 0.0
