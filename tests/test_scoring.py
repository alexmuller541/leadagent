import pytest

from leadagent import scoring
from leadagent.config import Settings
from leadagent.models import Candidate, Lead, LeadScores, Verification


def cand(name: str, url: str = "https://news.example/a", website: str = "") -> Candidate:
    return Candidate(
        company=name, website=website, headquarters="Munich, DE", size_estimate="200",
        signal="opened a new warehouse", signal_date="2026-10", source_url=url, why_fit="fits",
    )


def scores(name: str, *vals: int) -> LeadScores:
    a, b, c, d = vals
    return LeadScores(
        company=name, icp_fit=a, signal_strength=b, recency=c, non_obviousness=d,
        reasoning="", buyer_role="Head of Procurement", opener="",
    )


def test_normalize_name_strips_legal_forms():
    assert scoring.normalize_name("Müller Logistik GmbH & Co. KG") == "müller logistik"
    assert scoring.normalize_name("ACME AG") == scoring.normalize_name("acme")


def test_total_score_bounds_and_clamping():
    w = Settings().weights
    assert scoring.total_score(scores("x", 5, 5, 5, 5), w) == 100.0
    assert scoring.total_score(scores("x", 0, 0, 0, 0), w) == 0.0
    # Out-of-range values from the model are clamped, not trusted.
    assert scoring.total_score(scores("x", 9, 9, 9, 9), w) == 100.0


def test_total_score_rejects_bad_weights():
    with pytest.raises(ValueError):
        scoring.total_score(scores("x", 1, 1, 1, 1), {"icp_fit": 0.5})


def test_prefilter_drops_duplicates_excluded_and_unsourced():
    kept, rejected = scoring.prefilter(
        [
            cand("Alpha GmbH", website="https://www.alpha.de"),
            cand("Alpha", website="alpha.de"),  # duplicate by name
            cand("Beta AG", website="https://alpha.de/beta"),  # duplicate by domain
            cand("Known Customer GmbH"),
            cand("Gamma", url=""),
            cand("Delta"),
        ],
        exclude=["Known Customer"],
    )
    assert [c.company for c in kept] == ["Alpha GmbH", "Delta"]
    reasons = {c.company: r for c, r in rejected}
    assert reasons["Alpha"] == "duplicate"
    assert reasons["Beta AG"] == "duplicate"
    assert reasons["Known Customer GmbH"].startswith("known customer")
    assert reasons["Gamma"] == "no source URL"


def test_select_prefers_confirmed_and_drops_unconfirmed():
    def lead(name: str, total: float, ok: bool | None) -> Lead:
        v = None if ok is None else Verification(
            company=name, source_reachable=True, source_supports_signal=ok, note=""
        )
        return Lead(candidate=cand(name), scores=scores(name, 1, 1, 1, 1), total=total, verification=v)

    leads = [lead("A", 90, False), lead("B", 80, True), lead("C", 70, True), lead("D", 60, None)]
    chosen, rejected = scoring.select(leads, k=3, require_verified=True)
    assert [x.candidate.company for x in chosen] == ["B", "C"]
    assert {x.candidate.company: x.reject_reason for x in rejected} == {
        "A": "source does not confirm the signal",
        "D": "not verified",
    }

    chosen, _ = scoring.select(leads, k=3, require_verified=False)
    assert [x.candidate.company for x in chosen] == ["B", "C", "D"]


def test_match_verification_tolerates_name_variants():
    def v(name: str) -> Verification:
        return Verification(company=name, source_reachable=True, source_supports_signal=True, note="")

    results = [v("Eitel (Speditionsfirma), Nagold"), v("Spedition Müller"), v("Gruber AG")]
    assert scoring.match_verification("Eitel (Speditionsfirma)", results) is results[0]
    assert scoring.match_verification(
        "Ernst-Udo Müller Internationale Spedition GmbH (Spedition Müller)", results
    ) is results[1]
    assert scoring.match_verification("Gruber", results) is results[2]
    assert scoring.match_verification("Konrad Zippel", results) is None
    bakery = [v("Schwarz Produktion (Bonback, Halle)")]
    assert scoring.match_verification("Schwarz Produktion (Bonback bakery, Halle)", bakery) is bakery[0]


def test_prefilter_excludes_longer_forms_of_known_customers():
    from leadagent.models import Candidate
    from leadagent.scoring import prefilter

    def cand(name):
        return Candidate(company=name, website="", headquarters="", size_estimate="", signal="s",
                         signal_date="2026-11", source_url="https://example.com/" + name, why_fit="")

    kept, rejected = prefilter(
        [cand("Boehringer Ingelheim Pharma GmbH & Co. KG"), cand("OBI Group Holding"),
         cand("Mobile Solutions GmbH"), cand("Würth Elektronik")],
        exclude=["Boehringer Ingelheim", "OBI"],
    )
    assert [c.company for c in kept] == ["Mobile Solutions GmbH", "Würth Elektronik"]
    assert all(reason == "known customer, partner or excluded" for _, reason in rejected)


def test_load_targets_reads_exclude_column(tmp_path):
    from leadagent.inputs import load_targets

    p = tmp_path / "t.csv"
    p.write_text('name,website,exclude\nrevel8,https://www.revel8.ai,"OBI; Allianz | Stihl"\n', encoding="utf-8")
    [t] = load_targets(p)
    assert t.exclude == ["OBI", "Allianz", "Stihl"]
