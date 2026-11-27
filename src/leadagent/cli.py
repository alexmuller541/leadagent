"""Command line: `leadagent run ...` and `leadagent eval ...`."""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import anthropic

from .config import DEFAULT_BUDGET_USD, DEFAULT_PER_STARTUP_USD, MODEL, PRICES_PER_MTOK, Settings
from .evaluate import evaluate
from .inputs import load_targets
from .llm import LLM, BudgetExceeded, RefusalError, StartupBudgetExceeded, UsageTracker
from .models import StartupResult, TargetStartup
from .pipeline import Pipeline
from .report import markdown_brief, write_results

log = logging.getLogger("leadagent")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="leadagent", description="Find and score sales leads for startups.")
    sub = p.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="find leads for one startup or a CSV of startups")
    src = run.add_mutually_exclusive_group(required=True)
    src.add_argument("--name", help="startup name")
    src.add_argument("--targets", type=Path, help="CSV with startups (e.g. tracker export)")
    run.add_argument("--website", help="startup website (with --name)")
    run.add_argument("--description", default="", help="what the startup does (with --name)")
    run.add_argument("--prio", help="only these priorities from the CSV, e.g. A or A,B")
    run.add_argument("--limit", type=int, help="at most this many startups")
    run.add_argument("--leads", type=int, default=3, help="leads per startup (default 3)")
    run.add_argument("--no-verify", action="store_true", help="skip the source check (cheaper, less reliable)")
    run.add_argument("--effort", choices=["low", "medium", "high", "xhigh"], help="effort for research steps")
    run.add_argument(
        "--model", default=MODEL, choices=sorted(PRICES_PER_MTOK),
        help=f"Claude model (default {MODEL})",
    )
    run.add_argument(
        "--max-cost", type=float, default=DEFAULT_BUDGET_USD,
        help=f"hard budget in USD for the whole run, checked before every request (default {DEFAULT_BUDGET_USD:g})",
    )
    run.add_argument(
        "--max-cost-per-startup", type=float,
        help="skip a startup once it costs this many USD "
        "(default: twice its fair share of --max-cost, at most $%g)" % DEFAULT_PER_STARTUP_USD,
    )
    run.add_argument("--out", type=Path, help="output folder (default: output/<timestamp>)")

    ev = sub.add_parser("eval", help="measure precision from your labels in leads.csv")
    ev.add_argument("run_dir", type=Path)

    p.add_argument("-v", "--verbose", action="store_true")
    return p


def per_startup_limit(budget: float, n: int) -> float:
    """Twice the fair share, so one harder startup can still finish; the run
    budget stays the hard limit. Startups are processed in file order, so put
    the most important ones first."""
    return min(DEFAULT_PER_STARTUP_USD, 2 * budget / max(n, 1))


def _run(args: argparse.Namespace) -> int:
    if args.targets:
        prio = {x.strip().upper() for x in args.prio.split(",")} if args.prio else None
        targets = load_targets(args.targets, prio=prio, limit=args.limit)
    else:
        targets = [TargetStartup(name=args.name, website=args.website, description=args.description)]
    if not targets:
        log.error("No startups to process.")
        return 1

    settings = Settings(
        model=args.model,
        leads_per_startup=args.leads,
        budget_usd=args.max_cost,
        per_startup_usd=args.max_cost_per_startup or per_startup_limit(args.max_cost, len(targets)),
    )
    if args.effort:
        settings = replace(settings, research_effort=args.effort)
    log.info(
        "%d startups, budget $%.2f, at most $%.2f per startup (%s)",
        len(targets), settings.budget_usd, settings.per_startup_usd, settings.model,
    )

    out_dir = args.out or Path("output") / datetime.now().strftime("%Y%m%d-%H%M%S")
    tracker = UsageTracker(default_model=settings.model)
    llm = LLM(settings, tracker)
    pipeline = Pipeline(llm, settings, out_dir, verify=not args.no_verify)

    results: list[StartupResult] = []
    failed: list[str] = []
    for i, t in enumerate(targets, 1):
        log.info("(%d/%d) %s", i, len(targets), t.name)
        try:
            results.append(pipeline.run(t))
        except StartupBudgetExceeded as e:
            log.warning("%s skipped: %s", t.name, e)
            failed.append(t.name)
        except BudgetExceeded as e:
            # The startup in progress is incomplete; earlier results are kept.
            log.warning("%s. Stopping; %s and later startups were not finished.", e, t.name)
            failed.append(t.name)
            break
        except RefusalError as e:
            log.error("%s skipped: %s", t.name, e)
            failed.append(t.name)
        except anthropic.AuthenticationError:
            log.error("The API key was rejected. Check ANTHROPIC_API_KEY or run `ant auth login`.")
            return 2
        except TypeError as e:
            if "authentication" not in str(e):
                raise
            # The SDK raises this before sending anything when it finds no credentials.
            log.error("No API key found. Set ANTHROPIC_API_KEY or run `ant auth login`.")
            return 2
        except anthropic.RateLimitError:
            log.error("Rate limited. Try again later or lower --limit.")
            failed.append(t.name)
            break
        except anthropic.APIStatusError as e:
            log.error("%s failed: API error %s (request %s)", t.name, e.status_code, e.request_id)
            failed.append(t.name)
        except anthropic.APIConnectionError:
            log.error("Network error, stopping.")
            break
        except Exception:  # keep the batch going; one bad startup should not lose the others
            log.exception("%s failed", t.name)
            failed.append(t.name)

    usage = {"model": settings.model, "steps": tracker.summary(), "total_cost_usd": tracker.total_cost}
    csv_path = write_results(results, out_dir, usage)

    if len(results) == 1:
        print(markdown_brief(results[0]))
    n_leads = sum(len(r.leads) for r in results)
    print(f"{n_leads} leads for {len(results)} startups -> {csv_path}")
    print(f"Estimated cost: ${tracker.total_cost:.2f} of ${settings.budget_usd:.2f} budget ({settings.model})")
    if failed:
        print(f"Failed: {', '.join(failed)}")
    return 0 if results else 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    if not args.verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.command == "run":
        return _run(args)
    if args.command == "eval":
        print(evaluate(args.run_dir).render())
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
