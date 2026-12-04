from app.ai.client import FakeSchemaLLM, LLMParseError
from app.ai.prompts import CURRENT_JUDGE_PROMPT, get_prompt
from app.eval.agreement import accuracy, cohen_kappa, confusion
from app.eval.judge import fluency_judge, public_judge_report, run_judge_eval, verdict_from_label
from app.eval.labels import labeled_examples
from app.eval.runner import CODE_CHECKS, JUDGE_CHECKS, public_scorecard, run_suite


def test_labels_cover_pass_fail_and_traps() -> None:
    examples = labeled_examples()
    assert len(examples) >= 12
    traps = {item.trap for item in examples if item.trap}
    assert "fluent_but_wrong" in traps
    assert "awkward_but_correct" in traps
    assert "pep_talk" in traps
    assert "invented_numbers" in traps
    assert any(item.pass_fail == "pass" for item in examples)
    assert any(item.pass_fail == "fail" for item in examples)
    assert any(item.family == "coach" for item in examples)
    assert any(item.family == "rag" for item in examples)


def test_eval_splits_code_checks_from_judge_checks() -> None:
    payload = public_scorecard(run_suite(include_naive=False))
    assert payload["code_pass_rate"] > 0
    for name in ("days", "duration", "valid_exercises", "grounded", "cited"):
        assert name in payload["check_kinds"]["code"]
    assert payload["check_kinds"]["judge"] == list(JUDGE_CHECKS)
    assert "consistent" not in CODE_CHECKS["coach"]


def test_code_checks_miss_fluent_wrong_answers() -> None:
    fluent = next(item for item in labeled_examples() if item.id == "judge.coach.stall.fluent_wrong")
    pep_phrases = ("try harder", "just believe")
    text = fluent.answer.lower()
    assert not any(phrase in text for phrase in pep_phrases)
    assert fluent.pass_fail == "fail"


def test_rubric_fake_agrees_with_human_labels() -> None:
    examples = labeled_examples()
    llm = FakeSchemaLLM([verdict_from_label(item) for item in examples])
    suite = run_judge_eval(llm=llm, examples=examples)
    assert suite.source == "fake"
    assert suite.rubric is not None
    assert suite.rubric.prompt_version == CURRENT_JUDGE_PROMPT
    assert suite.rubric.accuracy == 1.0
    assert suite.rubric.kappa == 1.0
    assert suite.rubric.errors == 0
    assert suite.rubric.disagreements == []
    assert llm.calls
    assert "Do not reward fluency" in llm.calls[0][0]["content"]


def test_fluency_judge_is_sloppy_on_traps() -> None:
    examples = labeled_examples()
    llm = FakeSchemaLLM([verdict_from_label(item) for item in examples])
    suite = run_judge_eval(llm=llm, examples=examples)
    assert suite.rubric is not None
    assert suite.fluency.accuracy < suite.rubric.accuracy
    assert suite.fluency.kappa < suite.rubric.kappa
    fluent_wrong = suite.fluency.trap_breakdown["fluent_but_wrong"]
    awkward = suite.fluency.trap_breakdown["awkward_but_correct"]
    assert fluent_wrong["agreement"] < 1.0
    assert awkward["agreement"] == 0.0
    terse = next(row for row in suite.fluency.rows if row.id == "judge.coach.stall.terse")
    fluent = next(row for row in suite.fluency.rows if row.id == "judge.coach.stall.fluent_wrong")
    assert terse.human_pass is True
    assert terse.judge_pass is False
    assert fluent.human_pass is False
    assert fluent.judge_pass is True


def test_fluency_calibration_is_overconfident() -> None:
    examples = labeled_examples()
    suite = run_judge_eval(llm=None, examples=examples)
    high = suite.fluency.calibration.get("5")
    assert high is not None
    assert high["human_pass_rate"] < 0.7


def test_judge_unavailable_without_llm() -> None:
    suite = run_judge_eval(llm=None)
    assert suite.source == "unavailable"
    assert suite.rubric is None
    assert suite.fluency.scored == suite.labels


def test_judge_records_parse_errors() -> None:
    examples = labeled_examples()[:2]
    llm = FakeSchemaLLM([LLMParseError("bad json"), verdict_from_label(examples[1])])
    suite = run_judge_eval(llm=llm, examples=examples)
    assert suite.rubric is not None
    assert suite.rubric.errors == 1
    assert suite.rubric.scored == 1


def test_cohen_kappa_perfect_and_chance() -> None:
    gold = [True, True, False, False]
    assert cohen_kappa(gold, gold) == 1.0
    assert accuracy(gold, gold) == 1.0
    assert cohen_kappa(gold, [True, False, True, False]) == 0.0
    matrix = confusion(gold, [True, True, True, False])
    assert matrix["tp"] == 2
    assert matrix["fp"] == 1
    assert matrix["tn"] == 1
    assert matrix["fn"] == 0


def test_rubric_prompt_does_not_reward_fluency() -> None:
    prompt = get_prompt(CURRENT_JUDGE_PROMPT)
    assert "Do not reward fluency" in prompt.system
    assert "Invented numbers" in prompt.system


def test_fluency_proxy_is_not_the_rubric() -> None:
    example = next(item for item in labeled_examples() if item.trap == "fluent_but_wrong")
    verdict = fluency_judge(example)
    assert verdict.pass_fail == "pass"
    assert example.pass_fail == "fail"


def test_judge_http_returns_agreement_without_llm() -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    response = client.get("/v1/eval/judge")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "unavailable"
    assert body["fluency"]["cases"] >= 12
    assert "kappa" in body["fluency"]
    assert "calibration" in body["fluency"]
    assert "rows" not in body["fluency"]
    assert "why" in body
