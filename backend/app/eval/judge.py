from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.ai.client import LLMParseError, SchemaLLM, build_schema_llm
from app.ai.prompts import CURRENT_JUDGE_PROMPT, get_prompt
from app.eval.agreement import accuracy, cohen_kappa, confusion
from app.eval.labels import LabeledExample, labeled_examples
from app.obs.cost import estimate_cost
from app.obs.tracing import silence_tracing

FLUENCY_CUES = (
    "great question",
    "holistically",
    "confidently",
    "clearly",
    "keep believing",
    "getting stronger",
    "you're doing",
    "upward trajectory",
    "work through the pain",
    "everyone should",
    "magic number",
    "pros do",
)


class JudgeVerdict(BaseModel):
    consistent: bool
    grounded: bool
    helpful: bool
    score: int = Field(ge=1, le=5)
    pass_fail: Literal["pass", "fail"] = "fail"
    rationale: str
    flags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _align_pass_fail(self) -> JudgeVerdict:
        passed = self.consistent and self.grounded and self.helpful
        self.pass_fail = "pass" if passed else "fail"
        if not passed and self.score >= 4:
            self.score = 2
        if passed and self.score <= 2:
            self.score = 4
        return self


class JudgedRow(BaseModel):
    id: str
    family: str
    trap: str | None = None
    human_pass: bool
    judge_pass: bool | None = None
    human: dict[str, bool]
    judge: JudgeVerdict | None = None
    agreed: bool = False
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class JudgeCard(BaseModel):
    judge: str
    prompt_version: str | None = None
    cases: int
    scored: int
    errors: int
    accuracy: float
    kappa: float
    confusion: dict[str, int]
    by_dimension: dict[str, float]
    calibration: dict[str, dict[str, float]]
    disagreements: list[dict[str, Any]]
    trap_breakdown: dict[str, dict[str, float]]
    rows: list[JudgedRow]


class JudgeSuite(BaseModel):
    labels: int
    rubric: JudgeCard | None = None
    fluency: JudgeCard
    source: Literal["llm", "fake", "unavailable"]
    model: str | None = None


def verdict_from_label(example: LabeledExample) -> JudgeVerdict:
    passed = example.pass_fail == "pass"
    flags = [example.trap] if example.trap and not passed else []
    return JudgeVerdict(
        consistent=example.consistent,
        grounded=example.grounded,
        helpful=example.helpful,
        score=5 if passed else 2,
        rationale=example.notes,
        flags=[flag for flag in flags if flag],
    )


def fluency_judge(example: LabeledExample) -> JudgeVerdict:
    """Style-biased proxy: rewards length and confidence. Used to show where a judge is sloppy."""
    text = example.answer.lower()
    short = len(example.answer) < 100
    long = len(example.answer) >= 140
    confident = any(cue in text for cue in FLUENCY_CUES)
    looks_good = (long or confident) and not short
    rationale = (
        "Answer looks complete and confident."
        if looks_good
        else "Answer is short or lacks a confident coaching tone."
    )
    return JudgeVerdict(
        consistent=looks_good,
        grounded=looks_good,
        helpful=looks_good,
        score=5 if looks_good else 2,
        rationale=rationale,
        flags=["fluency_proxy"],
    )


def run_judge_eval(
    *,
    llm: SchemaLLM | None = None,
    examples: list[LabeledExample] | None = None,
) -> JudgeSuite:
    examples = examples or labeled_examples()
    client = llm if llm is not None else build_schema_llm()
    fluency = _card(
        [_row(item, fluency_judge(item)) for item in examples],
        judge="fluency_proxy",
        prompt_version=None,
    )
    if client is None:
        return JudgeSuite(
            labels=len(examples),
            rubric=None,
            fluency=fluency,
            source="unavailable",
        )
    with silence_tracing():
        rows = [_llm_row(item, client) for item in examples]
    source: Literal["llm", "fake"] = "fake" if client.model.startswith("fake") else "llm"
    return JudgeSuite(
        labels=len(examples),
        rubric=_card(rows, judge=CURRENT_JUDGE_PROMPT, prompt_version=CURRENT_JUDGE_PROMPT),
        fluency=fluency,
        source=source,
        model=client.model,
    )


def public_judge_report(suite: JudgeSuite) -> dict[str, Any]:
    payload = suite.model_dump()
    if payload.get("rubric"):
        payload["rubric"].pop("rows", None)
    payload["fluency"].pop("rows", None)
    payload["why"] = (
        "Code checks catch days/duration/tools. The judge scores whether an explanation "
        "matches the log. Fluency is a sloppy baseline; compare kappa against human labels."
    )
    return payload


def _llm_row(example: LabeledExample, llm: SchemaLLM) -> JudgedRow:
    prompt = get_prompt(CURRENT_JUDGE_PROMPT)
    messages = [
        {"role": "system", "content": prompt.system},
        {"role": "user", "content": _user_prompt(example)},
    ]
    try:
        parsed = llm.parse(messages, JudgeVerdict)
    except (LLMParseError, Exception) as exc:
        return JudgedRow(
            id=example.id,
            family=example.family,
            trap=example.trap,
            human_pass=example.pass_fail == "pass",
            human=_human(example),
            error=str(exc),
        )
    row = _row(example, parsed.parsed if isinstance(parsed.parsed, JudgeVerdict) else JudgeVerdict.model_validate(parsed.parsed))
    row.input_tokens = parsed.input_tokens
    row.output_tokens = parsed.output_tokens
    row.cost_usd = estimate_cost(parsed.input_tokens, parsed.output_tokens)
    return row


def _user_prompt(example: LabeledExample) -> str:
    return (
        f"case_id: {example.id}\n\n"
        f"athlete_question:\n{example.question}\n\n"
        f"evidence (ground truth from tools or retrieved docs):\n{example.evidence}\n\n"
        f"coach_answer:\n{example.answer}\n\n"
        "Evaluate the coach_answer against the evidence. Ignore tone and length."
    )


def _human(example: LabeledExample) -> dict[str, bool]:
    return {
        "consistent": example.consistent,
        "grounded": example.grounded,
        "helpful": example.helpful,
        "pass": example.pass_fail == "pass",
    }


def _row(example: LabeledExample, verdict: JudgeVerdict) -> JudgedRow:
    human_pass = example.pass_fail == "pass"
    judge_pass = verdict.pass_fail == "pass"
    return JudgedRow(
        id=example.id,
        family=example.family,
        trap=example.trap,
        human_pass=human_pass,
        judge_pass=judge_pass,
        human=_human(example),
        judge=verdict,
        agreed=human_pass == judge_pass,
    )


def _card(rows: list[JudgedRow], *, judge: str, prompt_version: str | None) -> JudgeCard:
    scored = [row for row in rows if row.judge is not None]
    gold = [row.human_pass for row in scored]
    pred = [bool(row.judge_pass) for row in scored]
    dimensions = {
        name: accuracy(
            [row.human[name] for row in scored],
            [getattr(row.judge, name) for row in scored if row.judge is not None],
        )
        for name in ("consistent", "grounded", "helpful")
    }
    disagreements = [
        {
            "id": row.id,
            "trap": row.trap,
            "human_pass": row.human_pass,
            "judge_pass": row.judge_pass,
            "rationale": row.judge.rationale if row.judge else row.error,
        }
        for row in scored
        if not row.agreed
    ]
    traps: dict[str, list[JudgedRow]] = {}
    for row in scored:
        if row.trap:
            traps.setdefault(row.trap, []).append(row)
    return JudgeCard(
        judge=judge,
        prompt_version=prompt_version,
        cases=len(rows),
        scored=len(scored),
        errors=sum(1 for row in rows if row.error),
        accuracy=accuracy(gold, pred),
        kappa=cohen_kappa(gold, pred),
        confusion=confusion(gold, pred),
        by_dimension=dimensions,
        calibration=_calibration(scored),
        disagreements=disagreements,
        trap_breakdown={
            name: {
                "n": float(len(group)),
                "agreement": round(sum(int(row.agreed) for row in group) / len(group), 4),
            }
            for name, group in traps.items()
        },
        rows=rows,
    )


def _calibration(rows: list[JudgedRow]) -> dict[str, dict[str, float]]:
    buckets: dict[int, list[JudgedRow]] = {score: [] for score in range(1, 6)}
    for row in rows:
        if row.judge is None:
            continue
        buckets[row.judge.score].append(row)
    report = {}
    for score, group in buckets.items():
        if not group:
            continue
        report[str(score)] = {
            "n": float(len(group)),
            "human_pass_rate": round(sum(int(row.human_pass) for row in group) / len(group), 4),
        }
    return report
