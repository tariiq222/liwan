"""Live evaluation of one cell of the platform model map: ``python -m tests.evals.run --help`` (from ``apps/ai-service``).

It calls the real provider and spends its credits. The provider key is read from the given file only; the output and the
report name cases by id and carry no key, prompt, answer or argument text.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from liwan_ai_service.platform_provider import CAPABILITIES, QUALITIES, open_platform_model
from liwan_ai_service.settings import Settings, SettingsError
from liwan_ai_service.usage import RunModel
from tests.evals.schema import CASES_GLOB, dataset_problems, load_cases, load_catalog
from tests.evals.score import METRICS, models_under_test, score_cases

EXIT_BELOW_THRESHOLD = 1
EXIT_NOT_MEASURED = 2  # also argparse's own exit code for bad arguments


def share(value: str) -> float:
    number = float(value)
    if not 0 <= number <= 1:
        msg = "must be from 0 to 1"
        raise argparse.ArgumentTypeError(msg)
    return number


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="python -m tests.evals.run", description="Evaluate one cell of the platform model map. Spends provider credits.")
    result.add_argument("--provider-file", required=True, help="platform provider JSON file (the shape of AI_PLATFORM_PROVIDER_FILE)")
    result.add_argument("--capability", required=True, choices=CAPABILITIES, help="quick also measures the router, whose classifier it is")
    result.add_argument("--quality", required=True, choices=QUALITIES)
    result.add_argument("--cases", default=CASES_GLOB, metavar="GLOB", help="case files to run (default: all)")
    result.add_argument("--out", type=Path, metavar="FILE", help="write the JSON report here instead of standard output")
    for metric in METRICS:
        result.add_argument(f"--min-{metric.replace('_', '-')}", dest=metric, type=share, metavar="SHARE", help="fail below this accuracy (0 to 1)")
    return result


def cell_model(provider_file: str, capability: str, quality: str) -> RunModel:
    """The model the service would run for this cell, fallbacks included."""
    settings = Settings(platform_provider_file=provider_file, database_url=None, default_timeout_seconds=120)
    active = open_platform_model(settings).current
    if active is None:
        raise SettingsError("--provider-file", "the provider file cannot be read")
    return active.quality[quality].for_capability(capability)


def below_threshold(report: dict[str, Any], thresholds: dict[str, float | None]) -> list[str]:
    """The metrics under their threshold; one that no case measured cannot meet any."""
    problems = []
    for metric, minimum in thresholds.items():
        accuracy = report["metrics"][metric]["accuracy"]
        if minimum is not None and (accuracy is None or accuracy < minimum):
            problems.append(f"{metric}: {'not measured' if accuracy is None else f'{accuracy:.3f}'}, minimum {minimum}")
    return problems


def fail(code: int, *lines: str) -> int:
    print(*lines, sep="\n", file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.out and not args.out.parent.is_dir():  # found out before any credit is spent
        return fail(EXIT_NOT_MEASURED, "--out is in a directory that does not exist")
    catalog = load_catalog()
    try:
        cases = load_cases(args.cases)
    except ValueError as error:
        return fail(EXIT_NOT_MEASURED, str(error))
    if not cases:
        return fail(EXIT_NOT_MEASURED, "no case matches --cases")
    if problems := dataset_problems(cases, catalog, coverage=False):
        return fail(EXIT_NOT_MEASURED, *problems)
    try:
        run_model = cell_model(args.provider_file, args.capability, args.quality)
    except SettingsError as error:
        return fail(EXIT_NOT_MEASURED, str(error))

    scores = asyncio.run(score_cases(cases, catalog, models_under_test(run_model, classifies=args.capability == "quick")))
    identity = run_model.identity
    report = {
        "provider": identity.provider, "model": identity.model, "capability": args.capability, "quality": args.quality,
        "catalog": catalog.source, **scores,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(f"{text}\n", encoding="utf-8")
    else:
        print(text)
    if report["errors"]:
        return fail(EXIT_NOT_MEASURED, *(f"{result['id']}: {result['error']}" for result in report["results"] if result["error"]))
    problems = below_threshold(report, {metric: getattr(args, metric) for metric in METRICS})
    return fail(EXIT_BELOW_THRESHOLD, *problems) if problems else 0


if __name__ == "__main__":
    sys.exit(main())
