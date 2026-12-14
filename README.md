# leadagent

Finds 2–3 sales leads for a B2B startup, each with a recent public buying signal, a source link that has been checked, the role to contact and an opening line.

I built it to approach startup founders with something useful: instead of a cover letter, a short list of leads they can act on that day.

## What it does

For each startup you give it:

1. **Profile.** Reads the startup's website and press and writes its ideal customer profile: industries, company size, buyer roles, buying signals, and the customers it already names (those get excluded).
2. **Discover.** Searches the web for companies that match the profile *and* show a signal from the last six months: funding, a new site, a big project, a telling job post.
3. **Score.** Claude rates each candidate from 0 to 5 on four criteria. The weighting and ranking happen in plain Python, so they are deterministic and tested.
4. **Verify.** Opens the source URL of each top candidate and checks that the page really states the claimed signal. Leads that fail are dropped and listed with the reason.

Output per run:

```
output/20261123-201500/
  leads.csv              all leads, with an empty `label` column for your review
  usage.json             tokens, web searches and estimated cost per step
  comstruct/
    leads.md             brief you can paste into a message
    result.json          everything, including rejected candidates
    icp.json             the customer profile
    notes_*.md           the raw research text behind each step
```

## How it works

```mermaid
flowchart LR
    T[Startup] --> P[1 Profile<br/>web search + fetch]
    P --> D[2 Discover<br/>web search + fetch]
    D --> F[Prefilter<br/>dedupe, exclude customers,<br/>require a source]
    F --> S[3 Score<br/>structured output]
    S --> V[4 Verify<br/>fetch each source]
    V --> R[Rank + select<br/>in Python]
    R --> O[leads.md / leads.csv]
```

Design choices:

- **A fixed pipeline, not a free-roaming agent.** The steps are known in advance, so code controls the order. Claude does the parts that need judgment: browsing, reading, rating. This keeps runs predictable, debuggable and cheap.
- **Research and extraction are separate calls.** Research calls use Anthropic's server-side `web_search` and `web_fetch` tools and answer in free text. A second call turns that text into a pydantic object with structured outputs. The research text is saved, so a bad extraction can be debugged without paying for new searches.
- **The model scores, code decides.** Sub-scores come from Claude. Weights, filters and ranking are in [`scoring.py`](src/leadagent/scoring.py), with tests.
- **Every lead needs a source, and the top ones get re-checked.** Candidates without a URL never reach scoring. The verify step catches signals the model misread or invented.
- **Companies and roles, not people.** The prompts forbid naming individuals or collecting personal contact data. A founder can find the right person; the lead is the company and the reason.
- **Cost is visible and capped.** Every call's tokens and web searches are logged with an estimated price. `--max-cost` (default $4.50, so a $5 balance is enough) is a hard budget checked before every request; a run stops cleanly and keeps the startups it already finished. `--max-cost-per-startup` skips a startup that gets too expensive and moves on; by default it is twice the startup's fair share of the budget, at most $0.60. Startups run in file order, so put the important ones first.
- **Refusals and long tool turns are handled.** On models that support it, requests opt into server-side model fallback; a refusal skips the startup instead of crashing the batch, and `pause_turn` from long browsing turns is resumed.

### Model choice

The default is `claude-haiku-5-5`: at $0.10 / $0.50 per million input/output tokens, web searches ($10 per 1,000) are most of the bill. Haiku uses the basic `web_search` / `web_fetch` tool versions; Opus and Sonnet get the newer versions that filter results before they reach the context, plus server-side fallback. The code picks these per model in [`config.py`](src/leadagent/config.py).

Whether Haiku is good enough is a measurement, not a guess: run the same startups with `--model claude-opus-5-5` and compare precision and cost per good lead with `leadagent eval`.

## Setup

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/) and an Anthropic API key.

```bash
uv sync
export ANTHROPIC_API_KEY=sk-ant-...
```

## Usage

One startup:

```bash
uv run leadagent run --name Comstruct --website https://www.comstruct.com \
  --description "Procurement platform for construction materials"
```

A batch from a CSV (columns `name, website, description, city, prio`; a German tracker export with `Startup, Was sie machen, Stadt, Prio` works too):

```bash
uv run leadagent run --targets examples/targets.csv --prio A --limit 5
```

An optional `exclude` column takes customers you already know, separated by `;`, e.g. the names from the startup's logo wall. The model also looks for customers itself, but logos are images and it often misses them. Longer forms of a name are excluded too (`Boehringer Ingelheim` also drops `Boehringer Ingelheim Pharma GmbH`).

Options: `--model` (default `claude-haiku-5-5`), `--max-cost 4.5` budget in USD, `--max-cost-per-startup`, `--leads 3` leads per startup, `--no-verify` to skip the source check, `--effort low|medium|high|xhigh` for the research steps (default `medium`), `--out` for the output folder.

## Measuring quality

Open `leads.csv` and write `good` or `bad` in the `label` column. "The source says so" is not enough; the verify step already checks that. A lead is good if you would send it to the founder:

1. the signal is real and recent,
2. the company has the problem the startup solves: it is the same kind of company as the startup's named customers, not a supplier or a competitor of them,
3. it is reachable: mid-sized, in the target region, not already part of a group that decides centrally.

```bash
uv run leadagent eval output/batch-20
```

### Results

First real batch, 26 November 2026: 20 Munich and Berlin B2B startups, `claude-haiku-5-5`, default settings. Numbers include the re-check after the matching fix described below.

```
Leads in run:            50
Labeled:                 50
Precision (good/labeled): 66%
Source confirmed:        100%
Cost of run:             $3.29
Cost per good lead:      $0.10
```

- **19 of 20 startups finished.** One failed on a transient API error mid-stream and was re-run on its own.
- **17 of 19 got at least one good lead**; 12 got two or more, and 4 got three good ones.
- **Labels: reviewed by Claude, then corrected by hand.** Claude (Opus 5.5) pre-labeled every lead with a one-line reason, using each startup's named customers as the reference. I then checked all 50 labels by hand and changed 2, both from bad to good: a logistics group with many hubs that Claude had rejected as a weak signal for a process-automation startup, since many sites and services mean exactly the manual work that startup automates; and an iron foundry that Claude rejected for a product-portfolio tool because it casts parts to customer drawings, but which has to rework its portfolio as combustion-engine parts decline, and is consolidating its production data in SAP. In both cases Claude judged the company type too narrowly.

What the bad leads had in common:

| Failure | Leads | Example |
|---|---|---|
| Wrong kind of company: supplier or manufacturer instead of buyer | 5 | a concrete maker for a platform sold to contractors |
| Already inside a large group that buys centrally | 3 | an electrical wholesaler being bought by Sonepar |
| Weak or generic signal (new building, office move) | 4 | a new high-bay warehouse for an inside-sales automation tool |
| Too small, too large or outside DACH | 5 | an Indian battery maker for a DACH field-sales tool |

The source check catches invented signals, but every bad lead here had a real signal. Errors come from judging fit, which points at the profile step (who the startup actually sells to) rather than at search.

Reviewing the runs also turned up what the numbers above do not count:

- **Good leads the pipeline threw away.** Five top candidates lost their verification because the check was matched to the candidate by exact name, and the model wrote names back slightly differently ("Eitel (Speditionsfirma), Nagold"). They were dropped as "not verified", including the highest-scored candidate of one startup. Matching now tolerates name variants, and the raw checks are saved to `verify.json`. Re-extracting the saved notes of the 4 affected startups cost $0.002 and added 5 leads, 3 of them good.
- **What "not verified" means.** Of 32 candidates rejected as not verified, 5 were this bug; the other 27 ranked below the top 5 and were never checked (all scored under 70). Of 41 rejected because the source did not confirm the signal, 22 sources were unreadable (paywall, fetch error, cut off) and 19 were readable but did not contain the signal, often because discovery cited an archive or index page instead of the article.
- **Borderline checks are not stable.** Re-extracting the same notes flipped one candidate from "not confirmed" to "confirmed": the notes said the source stated the facts, but only as a pain point, not a fresh trigger.
- **Paywalled sources count as unconfirmed.** For one startup, 4 of 8 candidates were rejected because the source sat behind a paywall. One of them, a group just bought by a private-equity firm, turned out to be the best lead for that startup when checked by hand.
- **One lead fits more than one startup.** The logistics group above also suits a freight-forwarding startup better than the one it was found for, and was added there by hand. The pipeline treats each startup on its own.

### What the cost numbers changed

The first single-startup run cost **$0.56**. `usage.json` showed two causes:

- After `pause_turn`, each continuation got a fresh `max_uses` quota, so a step capped at 6 searches ran 12. Continuations now get only the remaining quota.
- Large search results pushed single requests over 100K prompt tokens, where Haiku costs 5x more. Smaller search and fetch limits keep requests under it.

After the fix: **$0.08** for one startup, **$0.17** per startup across the batch of 20.

### Next steps

- A minimum score, so a startup gets one good lead instead of three mixed ones.
- Before rejecting a lead whose source is unreadable, search once for a second, open source.
- Require the article URL, not an archive or index page, in the discovery step.
- Pass the user's own notes about likely customers into the profile step; it is where most errors start.
- Compare `--model claude-opus-5-5` on the same startups: does better judgment of fit justify a token price up to 40x higher?

## Tests

```bash
uv run pytest
```

The tests run the full pipeline against a fake client: no network and no API cost. They cover the `pause_turn` loop, refusals, the budget stop, per-model tools and pricing, filtering, ranking, report writing and evaluation.

## Limits

- Web search finds what is indexed and recent; small regional companies with little press are underrepresented.
- The verify step checks that the source supports the signal, not that the company is a good customer. That is what your labels measure.
- Cost estimates use list prices in `config.py`; check current pricing before you rely on them. Haiku's cache prices there are an assumption (the pipeline sets no cache breakpoints, so they rarely matter).
- The budget is checked between requests, so one request in flight can push the total slightly past it.
