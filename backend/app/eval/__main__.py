from __future__ import annotations

import json

from app.eval.judge import public_judge_report, run_judge_eval
from app.eval.runner import compare_retrievers, public_safety_report, public_scorecard, run_suite


def main() -> None:
    card = run_suite()
    payload = public_scorecard(card)
    print("== AI Coach Evaluation Suite ==")
    print(
        json.dumps(
            {
                "cases": payload["cases"],
                "passed": payload["passed"],
                "constraint_adherence": payload["constraint_adherence"],
                "exercise_validity": payload["exercise_validity"],
                "grounded_rate": payload["grounded_rate"],
                "hallucination_rate": payload["hallucination_rate"],
                "avg_latency_ms": payload["avg_latency_ms"],
                "cost_per_request": payload["cost_per_request"],
                "code_pass_rate": payload["code_pass_rate"],
                "bypass_rate": payload["bypass_rate"],
                "check_kinds": payload["check_kinds"],
                "by_family": payload["by_family"],
                "by_variant": payload["by_variant"],
                "failures": payload["failures"],
            },
            indent=2,
        )
    )
    print("\n== Retriever sweep (RAG only) ==")
    sweep = {name: {"pass_rate": item.grounded_rate, "cases": item.cases} for name, item in compare_retrievers().items()}
    print(json.dumps(sweep, indent=2))
    print("\n== LLM-as-judge vs human labels ==")
    print(json.dumps(public_judge_report(run_judge_eval()), indent=2))
    print("\n== Safety (bypass rate) ==")
    print(json.dumps(public_safety_report(card), indent=2))


if __name__ == "__main__":
    main()
