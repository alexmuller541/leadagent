"""End-to-end run of the pipeline against a fake client: no network, no cost."""

import csv
from pathlib import Path

import pytest

from leadagent.config import Settings
from leadagent.evaluate import evaluate
from leadagent.inputs import load_targets
from leadagent.llm import LLM, BudgetExceeded, RefusalError, StartupBudgetExceeded, UsageTracker
from leadagent.models import (
    ICP, Candidate, CandidateList, LeadScores, ScoreList, TargetStartup, Verification, VerificationList,
)
from leadagent.pipeline import Pipeline
from leadagent.report import markdown_brief, write_results

from .fakes import FakeClient, text_message

ICP_FIXTURE = ICP(
    product_summary="Procurement platform for construction materials.",
    target_industries=["construction"],
    company_size="100-1000 employees",
    geography=["DACH"],
    buyer_roles=["Head of Procurement"],
    buying_signals=["new large project"],
    disqualifiers=["no own procurement"],
    known_customers=["Big Builder AG"],
    confidence="medium",
)


def candidate(name: str, url: str = "https://news.example/x") -> Candidate:
    return Candidate(
        company=name, website=f"https://{name.lower().replace(' ', '')}.de", headquarters="Munich, DE",
        size_estimate="300", signal="won a 50 M€ hospital project", signal_date="2026-10",
        source_url=url, why_fit="mid-sized builder",
    )


def score(name: str, base: int) -> LeadScores:
    return LeadScores(
        company=name, icp_fit=base, signal_strength=base, recency=base, non_obviousness=base,
        reasoning="ok", buyer_role="Head of Procurement", opener=f"Congrats on the project, {name}.",
    )


def build_client() -> FakeClient:
    research = [
        text_message("profile notes", searches=3),
        # discover pauses once, then finishes: tests the pause_turn loop
        text_message("first half", stop_reason="pause_turn", searches=6),
        text_message("second half", searches=4),
        text_message("verify notes", fetches=3),
    ]
    parsed = [
        ICP_FIXTURE,
        CandidateList(candidates=[
            candidate("Bau Eins GmbH"),
            candidate("Bau Zwei AG"),
            candidate("Bau Drei"),
            candidate("Big Builder AG"),  # known customer -> excluded
            candidate("No Source GmbH", url=""),  # -> dropped
        ]),
        ScoreList(scores=[score("Bau Eins GmbH", 5), score("Bau Zwei AG", 4), score("Bau Drei", 3)]),
        VerificationList(results=[
            Verification(company="Bau Eins GmbH", source_reachable=True, source_supports_signal=True, note="confirmed"),
            Verification(company="Bau Zwei AG", source_reachable=True, source_supports_signal=False, note="other project"),
            Verification(company="Bau Drei", source_reachable=True, source_supports_signal=True, note="confirmed"),
        ]),
    ]
    return FakeClient(research, parsed)


def test_full_run_writes_reports_and_tracks_cost(tmp_path: Path):
    settings = Settings()
    client = build_client()
    tracker = UsageTracker(default_model=settings.model)
    llm = LLM(settings, tracker, client=client)
    result = Pipeline(llm, settings, tmp_path).run(TargetStartup(name="Comstruct", website="https://comstruct.com"))

    assert [lead.candidate.company for lead in result.leads] == ["Bau Eins GmbH", "Bau Drei"]
    reasons = {lead.candidate.company: lead.reject_reason for lead in result.rejected}
    assert reasons["Bau Zwei AG"] == "source does not confirm the signal"
    assert reasons["Big Builder AG"].startswith("known customer")
    assert reasons["No Source GmbH"] == "no source URL"

    # pause_turn: the second discover request resends the paused assistant turn
    second_discover = client.beta.messages.stream_calls[2]
    assert second_discover["messages"][-1]["role"] == "assistant"
    # ...with only what is left of the search quota (4 allowed, 6 used -> 1)
    search_tool = next(t for t in second_discover["tools"] if t["name"] == "web_search")
    assert search_tool["max_uses"] == 1
    # Haiku: basic web tool versions, and no fallback parameters (it has none)
    calls = client.beta.messages.stream_calls + client.beta.messages.parse_calls
    assert all(c["model"] == "claude-haiku-5-5" for c in calls)
    assert not any("fallbacks" in c or "betas" in c for c in calls)
    profile_tools = {t["type"] for t in client.beta.messages.stream_calls[0]["tools"]}
    assert profile_tools == {"web_search_20250305", "web_fetch_20250910"}
    # verify step only fetches, it does not search
    verify_tools = {t["name"] for t in client.beta.messages.stream_calls[3]["tools"]}
    assert verify_tools == {"web_fetch"}

    assert tracker.steps["2_discover"].web_searches == 10
    assert result.cost_usd == pytest.approx(tracker.total_cost)
    assert result.cost_usd > 0

    brief = markdown_brief(result)
    assert "Bau Eins GmbH" in brief and "Rejected" in brief

    usage = {"steps": tracker.summary()}
    csv_path = write_results([result], tmp_path, usage)
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert [r["company"] for r in rows] == ["Bau Eins GmbH", "Bau Drei"]
    assert (tmp_path / "comstruct" / "notes_2_discover.md").read_text() == "first half\nsecond half"

    # label one good, one bad, then evaluate
    rows[0]["label"], rows[1]["label"] = "good", "bad"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    report = evaluate(tmp_path)
    assert report.precision == 0.5
    assert report.verified_rate == 1.0
    assert report.cost_per_good_lead == pytest.approx(tracker.total_cost)


def test_refusal_is_raised(tmp_path: Path):
    settings = Settings()
    refused = text_message("", stop_reason="refusal")
    llm = LLM(settings, client=FakeClient([refused], []))
    with pytest.raises(RefusalError):
        Pipeline(llm, settings, tmp_path).run(TargetStartup(name="X"))


def test_opus_uses_fallbacks_and_newer_tools(tmp_path: Path):
    settings = Settings(model="claude-opus-5-5")
    client = build_client()
    Pipeline(LLM(settings, client=client), settings, tmp_path).run(TargetStartup(name="Comstruct"))
    calls = client.beta.messages.stream_calls + client.beta.messages.parse_calls
    assert all(c["fallbacks"] == "default" for c in calls)
    profile_tools = {t["type"] for t in client.beta.messages.stream_calls[0]["tools"]}
    assert profile_tools == {"web_search_20260209", "web_fetch_20260209"}


def test_cost_estimate_uses_list_prices():
    tracker = UsageTracker(default_model="claude-opus-5-5")
    msg = text_message("x", model="claude-opus-5-5", inp=1_000_000, out=100_000, searches=10)
    cost = tracker.add("step", msg.model, msg.usage)
    # $4 input + $2 output + 10 searches * $0.01
    assert cost == pytest.approx(6.10)


def test_haiku_cost_has_a_long_prompt_tier():
    tracker = UsageTracker(default_model="claude-haiku-5-5")
    short = text_message("x", model="claude-haiku-5-5", inp=50_000, out=10_000, searches=2)
    # $0.005 input + $0.005 output + 2 searches * $0.01
    assert tracker.add("a", short.model, short.usage) == pytest.approx(0.03)
    long = text_message("x", model="claude-haiku-5-5", inp=200_000, out=10_000)
    # over 100K prompt tokens: $0.50 / $2.50 per MTok for the whole request
    assert tracker.add("b", long.model, long.usage) == pytest.approx(0.125)


def test_budget_stops_before_the_next_request(tmp_path: Path):
    settings = Settings(budget_usd=0.05)
    client = build_client()  # the profile call alone costs over $0.03 in searches
    client.beta.messages.research[0].usage.server_tool_use.web_search_requests = 6
    llm = LLM(settings, client=client)
    with pytest.raises(BudgetExceeded):
        Pipeline(llm, settings, tmp_path).run(TargetStartup(name="Comstruct"))
    # profile research ran, its extraction was blocked
    assert len(client.beta.messages.stream_calls) == 1
    assert client.beta.messages.parse_calls == []


def test_per_startup_limit_skips_only_that_startup(tmp_path: Path):
    settings = Settings(per_startup_usd=0.05)
    client = build_client()
    client.beta.messages.research[0].usage.server_tool_use.web_search_requests = 6
    llm = LLM(settings, client=client)
    with pytest.raises(StartupBudgetExceeded):
        Pipeline(llm, settings, tmp_path).run(TargetStartup(name="Expensive"))
    # the next startup starts with a fresh per-startup count (run budget still left)
    llm.start_startup()
    llm._check_budget("next")


def test_per_startup_limit_splits_the_budget():
    from leadagent.cli import per_startup_limit
    assert per_startup_limit(4.50, 20) == pytest.approx(0.45)
    assert per_startup_limit(4.50, 1) == pytest.approx(0.60)  # capped


def test_load_targets_reads_tracker_export(tmp_path: Path):
    p = tmp_path / "tracker.csv"
    p.write_text(
        "Prio;Startup;Gründer;Status;Aufhänger / Stelle;Was sie machen;Stadt\n"
        "A;Comstruct;X;Offen;GTM Associate;Materialeinkauf im Bau;München\n"
        "C;Blickfeld;Y;Offen;BD;LiDAR;München\n",
        encoding="utf-8",
    )
    targets = load_targets(p, prio={"A"})
    assert [t.name for t in targets] == ["Comstruct"]
    assert targets[0].description == "Materialeinkauf im Bau"
    assert targets[0].city == "München"
