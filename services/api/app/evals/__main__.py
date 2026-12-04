from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from ..agent.runner import AgentRunner
from ..business import HttpUmbrellaBusinessGateway
from ..config import Settings
from ..tools.executor import ToolExecutor
from ..tools.repository import ToolCallRepository
from .history import EvalHistory
from .reply import run_full_reply_evals
from .runner import SupportEvalRunner, load_eval_cases


def parse_args() -> argparse.Namespace:
    default_cases = Path(__file__).resolve().parents[2] / "evals" / "support_cases.json"
    parser = argparse.ArgumentParser(description="Run public umbrella support Agent evaluations")
    parser.add_argument("--cases", type=Path, default=default_cases)
    parser.add_argument("--business-base-url", help="Explicit mock or dedicated test business URL")
    parser.add_argument("--internal-token", help="Override APP_BUSINESS_INTERNAL_TOKEN for the test business service")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--save", action="store_true", help="Save results to APP_DATABASE_PATH for the admin dashboard")
    parser.add_argument("--full-reply", action="store_true", help="Evaluate the final H5 reply and save a per-case Trace snapshot")
    parser.add_argument("--live-model", action="store_true", help="Use the configured external model; may consume model credits")
    parser.add_argument("--case", action="append", default=[], help="Run only this case ID; repeat to select multiple")
    parser.add_argument("--env-file", type=Path, help="Load model settings from this dotenv file")
    args = parser.parse_args()
    if args.live_model and not args.full_reply:
        parser.error("--live-model requires --full-reply")
    if args.env_file is not None and not args.env_file.is_file():
        parser.error("--env-file must point to an existing file")
    return args


async def run() -> int:
    args = parse_args()
    cases = load_eval_cases(args.cases)
    if args.case:
        selected = set(args.case)
        missing = selected.difference(case.id for case in cases)
        if missing:
            print(f"Unknown evaluation case: {', '.join(sorted(missing))}", file=sys.stderr)
            return 2
        cases = [case for case in cases if case.id in selected]
    if args.env_file is not None:
        load_dotenv(args.env_file, override=False)
    settings = Settings.from_environment()
    if args.live_model and settings.model_provider.strip().lower() not in {"openai", "openai-compatible"}:
        print("--live-model requires a configured OpenAI-Compatible MODEL_PROVIDER.", file=sys.stderr)
        return 2
    business_url = args.business_base_url or settings.business_base_url
    can_use_implicit_business = urlsplit(business_url).hostname in {"127.0.0.1", "::1", "localhost", "mock-business"}
    if args.full_reply and args.business_base_url is None and not can_use_implicit_business:
        print("Full-reply evaluation requires --business-base-url for a non-local test business service.", file=sys.stderr)
        return 2
    gateway = HttpUmbrellaBusinessGateway(
        base_url=business_url,
        internal_token=args.internal_token or settings.business_internal_token,
        timeout_seconds=settings.business_timeout_seconds,
        dry_run_faults=True,
    )
    try:
        if args.full_reply:
            try:
                report = await run_full_reply_evals(
                    cases, settings if args.live_model else replace(settings, model_provider="fake"), gateway
                )
            except ValueError as error:
                print(f"Evaluation configuration error: {error}", file=sys.stderr)
                return 2
        else:
            with tempfile.TemporaryDirectory(prefix="agent-support-evals-") as temporary_directory:
                repository = ToolCallRepository(Path(temporary_directory) / "evals.db")
                await repository.initialize()
                executor = ToolExecutor(gateway=gateway, repository=repository)
                report = await SupportEvalRunner(AgentRunner(executor=executor)).run(cases)
    finally:
        await gateway.close()

    if args.save:
        run_id = await EvalHistory(settings.database_path).save(args.cases.name, report)
        print(f"Saved evaluation run {run_id}", file=sys.stderr)

    if args.as_json:
        print(report.model_dump_json(indent=2))
    else:
        if report.model:
            print(f"Mode: {report.mode} · Model: {report.model_provider}/{report.model}")
        for result in report.results:
            marker = "PASS" if result.passed else "FAIL"
            print(f"[{marker}] {result.case_id}: {result.actual_scenario}")
            for failure in result.failures:
                print(f"  - {failure}")
        print(f"\n{report.passed}/{report.total} passed ({report.pass_rate:.0%})")
    return 0 if report.passed == report.total else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
