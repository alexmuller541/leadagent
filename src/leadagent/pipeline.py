"""The four steps for one startup: profile -> discover -> score -> verify."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from . import prompts, scoring
from .config import Settings
from .llm import LLM
from .models import (
    ICP,
    Candidate,
    CandidateList,
    Lead,
    ScoreList,
    StartupResult,
    TargetStartup,
    VerificationList,
)

log = logging.getLogger(__name__)


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "startup"


class Pipeline:
    def __init__(self, llm: LLM, settings: Settings, out_dir: Path, verify: bool = True):
        self.llm = llm
        self.s = settings
        self.out_dir = out_dir
        self.verify = verify

    def _save(self, target: TargetStartup, name: str, text: str) -> None:
        d = self.out_dir / slugify(target.name)
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text, encoding="utf-8")

    # Step 1
    def profile(self, t: TargetStartup) -> ICP:
        notes = self.llm.research(
            step="1_profile",
            system=prompts.SYSTEM,
            prompt=prompts.profile_prompt(t),
            max_searches=self.s.profile_max_searches,
            max_fetches=self.s.profile_max_fetches,
        )
        self._save(t, "notes_1_profile.md", notes)
        icp = self.llm.extract(
            step="1_profile", system=prompts.SYSTEM, prompt=prompts.profile_extract_prompt(notes), schema=ICP
        )
        self._save(t, "icp.json", icp.model_dump_json(indent=2))
        return icp

    # Step 2
    def discover(self, t: TargetStartup, icp: ICP) -> list[Candidate]:
        exclude = [t.name, *t.exclude, *icp.known_customers]
        notes = self.llm.research(
            step="2_discover",
            system=prompts.SYSTEM,
            prompt=prompts.discover_prompt(t, icp, self.s.candidates_per_startup, exclude),
            max_searches=self.s.discover_max_searches,
            max_fetches=self.s.discover_max_fetches,
        )
        self._save(t, "notes_2_discover.md", notes)
        found = self.llm.extract(
            step="2_discover",
            system=prompts.SYSTEM,
            prompt=prompts.discover_extract_prompt(notes),
            schema=CandidateList,
        )
        return found.candidates

    # Step 3
    def score(self, t: TargetStartup, icp: ICP, candidates: list[Candidate]) -> list[Lead]:
        result = self.llm.extract(
            step="3_score",
            system=prompts.SYSTEM,
            prompt=prompts.score_prompt(t, icp, candidates),
            schema=ScoreList,
        )
        leads = []
        for cand, sc in scoring.match_scores(candidates, result.scores):
            if sc is None:
                log.warning("%s: no score for %s", t.name, cand.company)
                sc = prompts.scores_template(cand)
            leads.append(Lead(candidate=cand, scores=sc, total=scoring.total_score(sc, self.s.weights)))
        return scoring.rank(leads)

    # Step 4
    def verify_sources(self, t: TargetStartup, leads: list[Lead]) -> None:
        top = leads[: self.s.verify_top_n]
        if not top:
            return
        notes = self.llm.research(
            step="4_verify",
            system=prompts.SYSTEM,
            prompt=prompts.verify_prompt([lead.candidate for lead in top]),
            max_searches=0,
            max_fetches=max(self.s.verify_max_fetches, len(top)),
        )
        self._save(t, "notes_4_verify.md", notes)
        checked = self.llm.extract(
            step="4_verify",
            system=prompts.SYSTEM,
            prompt=prompts.verify_extract_prompt(notes),
            schema=VerificationList,
        )
        # Save the raw checks so a matching problem can be fixed without a new call.
        self._save(t, "verify.json", checked.model_dump_json(indent=2))
        for lead in top:
            lead.verification = scoring.match_verification(lead.candidate.company, checked.results)

    def run(self, t: TargetStartup) -> StartupResult:
        cost_before = self.llm.tracker.total_cost
        self.llm.start_startup()
        log.info("[%s] 1/4 building customer profile", t.name)
        icp = self.profile(t)

        log.info("[%s] 2/4 searching for candidates", t.name)
        raw = self.discover(t, icp)
        kept, dropped = scoring.prefilter(raw, exclude=[t.name, *t.exclude, *icp.known_customers])
        log.info("[%s] %d candidates, %d dropped before scoring", t.name, len(kept), len(dropped))

        rejected = [
            Lead(candidate=c, scores=prompts.scores_template(c), reject_reason=reason) for c, reason in dropped
        ]
        if not kept:
            return StartupResult(
                target=t, icp=icp, leads=[], rejected=rejected,
                cost_usd=self.llm.tracker.total_cost - cost_before,
            )

        log.info("[%s] 3/4 scoring", t.name)
        leads = self.score(t, icp, kept)

        if self.verify:
            log.info("[%s] 4/4 checking sources of the top %d", t.name, self.s.verify_top_n)
            self.verify_sources(t, leads)

        chosen, not_chosen = scoring.select(leads, self.s.leads_per_startup, require_verified=self.verify)
        return StartupResult(
            target=t,
            icp=icp,
            leads=chosen,
            rejected=not_chosen + rejected,
            cost_usd=self.llm.tracker.total_cost - cost_before,
        )
