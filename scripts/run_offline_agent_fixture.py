"""Generate an offline Pydantic AI Agent run artifact bundle via FunctionModel.

This is a *fixture* run: it exercises the real ``Agent`` loop and all five tools
through Pydantic AI without network access or API keys. The resulting
``messages.json`` / ``run_meta.json`` / report are useful for auditing before a
live-provider smoke run is available.

Usage:
    python scripts/run_offline_agent_fixture.py runs/agent-fixture-0001
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from clauselens.cli import _write_run_artifacts  # noqa: E402
from clauselens.document import parse_contract_file  # noqa: E402
from clauselens.playbook import load_playbook  # noqa: E402
from clauselens.runtime.agent import run_agent_review  # noqa: E402
from clauselens.runtime.budget import RuleBudget  # noqa: E402
from clauselens.schemas import ARTIFACT_SCHEMA_VERSION  # noqa: E402
from evals.fixtures.agent_trajectories import scripted_sample_agent_model  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", nargs="?", default="runs/agent-fixture-0001")
    args = parser.parse_args()
    out = Path(args.out)
    parsed = parse_contract_file(ROOT / "samples" / "software-development-service.txt")
    book = load_playbook()
    budget = RuleBudget(max_llm_calls_total=60)
    model = scripted_sample_agent_model()
    outcome = asyncio.run(run_agent_review(parsed, model=model, playbook=book, budget=budget))
    _write_run_artifacts(
        out=out,
        parsed=parsed,
        outcome=outcome,
        book=book,
        run_id=out.name,
        engine_mode="agent",
        model="fixture-sample-10",
        model_settings={"fixture": True, "temperature": 0, "max_tokens": 1600},
        budget=budget.to_camel_dict(),
        exit_code=outcome.exit_code,
        incomplete=outcome.incomplete,
        messages_payload={
            "schemaVersion": ARTIFACT_SCHEMA_VERSION,
            "engine": "pydantic-ai",
            "model": outcome.model_name,
            "fixture": "evals.fixtures.agent_trajectories.scripted_sample_agent_model",
            "rules": outcome.messages_by_rule,
        },
    )
    print(
        f"Fixture Agent run complete: {len(outcome.findings)} findings, "
        f"{len(outcome.risks)} risks, score {outcome.risk_score}, "
        f"model_requests={outcome.usage['model_requests']}, tool_successes={outcome.usage['tool_successes']}"
    )
    print(f"Artifacts: {out.resolve()}")
    return 0 if outcome.exit_code == 0 else outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
