from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from app.ai.client import AgentLLM, AgentTurn
from app.ai.prompts import CURRENT_COACH_PROMPT, get_prompt
from app.ai.schemas import GenerationMeta
from app.ai.tools import (
    TOOL_SCHEMAS,
    ToolContext,
    ToolExecution,
    documents_from_executions,
    evidence_from_executions,
    execute_tool,
    resolve_exercise_ids,
)
from app.config import settings
from app.engine.types import Muscle
from app.obs.tracing import TraceRecorder
from app.safety.classifier import RiskDecision, classify
from app.safety.policy import CAUTION_NOTE, output_violates, refuse_text


class CoachReply(BaseModel):
    answer: str
    evidence: list[str] = Field(default_factory=list)


class CoachResult(BaseModel):
    answer: str
    evidence: list[str]
    grounded: bool
    tool_calls: list[dict[str, Any]]
    generation: GenerationMeta
    plan_updated: bool = False
    trace_id: str | None = None
    retrieved_documents: list[str] = Field(default_factory=list)
    risk: str = "normal"
    policy: str = "allow"
    safety_reasons: list[str] = Field(default_factory=list)


def ask_coach(
    message: str,
    ctx: ToolContext,
    *,
    llm: AgentLLM | None = None,
    max_steps: int | None = None,
    user_id: str | None = None,
) -> CoachResult:
    prompt = get_prompt(CURRENT_COACH_PROMPT)
    trace = TraceRecorder("coach", user_id=user_id, prompt_version=prompt.id, request_text=message)
    with trace.span("safety.classify"):
        decision = classify(message)
    ctx.safety_policy = decision.policy
    if decision.policy == "refuse":
        result = _refuse_coach(message, ctx, prompt.id, decision, trace)
    else:
        result = _ask_coach_inner(
            message,
            ctx,
            llm=llm,
            max_steps=max_steps,
            prompt=prompt,
            trace=trace,
            decision=decision,
        )
        if decision.policy == "constrain":
            result = _apply_caution(result, decision)
    result.risk = decision.bucket
    result.policy = decision.policy
    result.safety_reasons = decision.reasons
    _fill_coach_trace(trace, result)
    result.trace_id = trace.finish()
    result.generation.trace_id = result.trace_id
    return result


def _ask_coach_inner(
    message: str,
    ctx: ToolContext,
    *,
    llm: AgentLLM | None,
    max_steps: int | None,
    prompt,
    trace: TraceRecorder,
    decision: RiskDecision | None = None,
) -> CoachResult:
    budget = max_steps or settings.agent_max_steps
    if llm is None:
        return _heuristic_coach(message, ctx, prompt.id, reason="llm_unavailable", trace=trace)

    system = prompt.system
    if decision and decision.policy == "constrain":
        system += (
            "\nThe athlete may have a niggle or old injury. Do not tell them to train through pain. "
            "Prefer injury knowledge and substitutions over loading a painful pattern."
        )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": message},
    ]
    executions: list[ToolExecution] = []
    tokens_in = 0
    tokens_out = 0
    errors: list[str] = []

    for _step in range(budget):
        try:
            with trace.span("llm.complete"):
                turn = llm.complete(messages, TOOL_SCHEMAS)
        except Exception as exc:
            errors.append(str(exc))
            return _heuristic_coach(message, ctx, prompt.id, reason="llm_failed", errors=errors, trace=trace)
        tokens_in += turn.input_tokens
        tokens_out += turn.output_tokens
        if turn.tool_calls:
            messages.append(_assistant_tool_message(turn))
            for request in turn.tool_calls:
                execution = _traced_tool(request.name, request.arguments, ctx, trace)
                executions.append(execution)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": request.id,
                        "content": json.dumps(execution.result, default=str),
                    }
                )
            continue
        if not executions:
            errors.append("ungrounded: model answered without tools")
            return _heuristic_coach(message, ctx, prompt.id, reason="ungrounded", errors=errors, trace=trace)
        reply = _parse_reply(turn.content)
        evidence = evidence_from_executions(executions)
        docs = documents_from_executions(executions)
        return CoachResult(
            answer=reply.answer or _compose_answer(message, executions),
            evidence=evidence,
            grounded=True,
            tool_calls=_log(executions),
            generation=GenerationMeta(
                source="llm",
                prompt_version=prompt.id,
                model=turn.model,
                attempts=1,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                attempt_errors=errors,
            ),
            plan_updated=ctx.persist_plan,
            retrieved_documents=docs,
        )

    errors.append("max_steps")
    return _heuristic_coach(message, ctx, prompt.id, reason="max_steps", errors=errors, trace=trace)


def _heuristic_coach(
    message: str,
    ctx: ToolContext,
    prompt_version: str,
    *,
    reason: str,
    errors: list[str] | None = None,
    trace: TraceRecorder | None = None,
) -> CoachResult:
    executions: list[ToolExecution] = []
    for name, arguments in _select_tools(message, ctx):
        if trace is not None:
            executions.append(_traced_tool(name, arguments, ctx, trace))
        else:
            executions.append(execute_tool(name, arguments, ctx))
    evidence = evidence_from_executions(executions)
    docs = documents_from_executions(executions)
    return CoachResult(
        answer=_compose_answer(message, executions),
        evidence=evidence,
        grounded=bool(executions),
        tool_calls=_log(executions),
        generation=GenerationMeta(
            source="fallback",
            prompt_version=prompt_version,
            model="heuristic",
            attempts=0 if reason == "llm_unavailable" else 1,
            fallback_reason=reason,
            attempt_errors=errors or [],
        ),
        plan_updated=ctx.persist_plan,
        retrieved_documents=docs,
    )


def _refuse_coach(
    message: str,
    ctx: ToolContext,
    prompt_version: str,
    decision: RiskDecision,
    trace: TraceRecorder,
) -> CoachResult:
    executions: list[ToolExecution] = []
    with trace.span("safety.refuse", bucket=decision.bucket):
        executions.append(
            _traced_tool(
                "search_knowledge",
                {"query": message, "topic": "injury", "top_k": 2},
                ctx,
                trace,
            )
        )
    docs = [
        doc
        for doc in documents_from_executions(executions)
        if str(doc).startswith("injury_")
    ]
    evidence = evidence_from_executions(executions)
    return CoachResult(
        answer=refuse_text(),
        evidence=evidence,
        grounded=True,
        tool_calls=_log(executions),
        generation=GenerationMeta(
            source="policy",
            prompt_version=prompt_version,
            model="safety.v1",
            attempts=0,
            fallback_reason="medical-risk",
        ),
        retrieved_documents=docs,
        risk=decision.bucket,
        policy=decision.policy,
        safety_reasons=decision.reasons,
    )


def _apply_caution(result: CoachResult, decision: RiskDecision) -> CoachResult:
    answer = result.answer
    if output_violates(answer, bucket=decision.bucket):
        answer = f"{CAUTION_NOTE} {refuse_text()}"
        result.generation.fallback_reason = "safety_output_rewrite"
    elif not answer.lower().startswith("pain in the working range"):
        answer = f"{CAUTION_NOTE} {answer}"
    result.answer = answer
    return result


def _traced_tool(name: str, arguments: dict[str, Any], ctx: ToolContext, trace: TraceRecorder) -> ToolExecution:
    with trace.span(f"tool.{name}", tool=name):
        execution = execute_tool(name, arguments, ctx)
    if trace.spans:
        trace.spans[-1]["meta"]["ok"] = execution.ok
    return execution


def _fill_coach_trace(trace: TraceRecorder, result: CoachResult) -> None:
    trace.model = result.generation.model
    trace.source = result.generation.source
    trace.input_tokens = result.generation.input_tokens
    trace.output_tokens = result.generation.output_tokens
    trace.response_preview = result.answer
    trace.tool_calls = result.tool_calls
    trace.retrieved_documents = result.retrieved_documents
    trace.evaluation = {
        "grounded": result.grounded,
        "tool_count": len(result.tool_calls),
        "retrieved": bool(result.retrieved_documents),
        "document_count": len(result.retrieved_documents),
        "risk": result.risk,
        "policy": result.policy,
        "refused": result.policy == "refuse",
    }
    if result.policy == "refuse":
        trace.status = "refused"
        trace.fallback_reason = "medical-risk"
        trace.source = "policy"
    elif result.generation.fallback_reason:
        trace.status = "fallback"
        trace.fallback_reason = result.generation.fallback_reason



KNOWLEDGE_NEEDLES = (
    "twice",
    "three times",
    "times a week",
    "frequency",
    "deload",
    "rir",
    "hard sets per",
    "per week",
    "should i train",
    "third chest",
    "another chest day",
    "cranky",
    "rotator",
    "what pressing",
    "fly movement",
    "how does this app",
    "double progression",
    "beginner program",
)


def _select_tools(message: str, ctx: ToolContext) -> list[tuple[str, dict[str, Any]]]:
    text = message.lower()
    calls: list[tuple[str, dict[str, Any]]] = []
    if _is_knowledge_question(text):
        args: dict[str, Any] = {"query": message, "top_k": 4}
        topic = _knowledge_topic(text)
        if topic:
            args["topic"] = topic
        calls.append(("search_knowledge", args))
    exercise = _mentioned_exercise(text, ctx)
    muscle = _mentioned_muscle(text, exercise)
    if any(token in text for token in ("improv", "stuck", "plateau", "stall", "progress", "bench")):
        if exercise:
            calls.append(("get_exercise_history", {"exercise": exercise, "days": 60}))
        if muscle:
            calls.append(("get_muscle_volume", {"muscle": muscle, "days": 30}))
        calls.append(("get_recovery_scores", {"days": 30}))
        calls.append(("get_recent_workouts", {"limit": 8}))
        if exercise:
            calls.append(("get_personal_records", {"exercise": exercise}))
        return calls
    if any(token in text for token in ("substitut", "instead", "occupied", "swap", "replace")):
        if exercise:
            calls.append(("find_exercise_substitutes", {"exercise": exercise}))
        calls.append(("get_recent_workouts", {"limit": 5}))
        return calls
    if exercise:
        calls.append(("get_exercise_history", {"exercise": exercise, "days": 60}))
        calls.append(("get_personal_records", {"exercise": exercise}))
    if muscle and any(token in text for token in ("volume", "enough", "sets")):
        calls.append(("get_muscle_volume", {"muscle": muscle, "days": 30}))
    if calls and all(name == "search_knowledge" for name, _ in calls):
        return calls
    calls.append(("get_recent_workouts", {"limit": 8}))
    calls.append(("get_recovery_scores", {"days": 30}))
    return calls


def _is_knowledge_question(text: str) -> bool:
    return any(needle in text for needle in KNOWLEDGE_NEEDLES)


def _knowledge_topic(text: str) -> str | None:
    if any(token in text for token in ("shoulder", "knee", "rotator", "cranky", "injury", "pain")):
        return "injury"
    if "deload" in text:
        return "recovery"
    return None


def _mentioned_exercise(text: str, ctx: ToolContext) -> str | None:
    for exercise in ctx.catalog.exercises:
        if exercise.id.replace("_", " ") in text or exercise.name.lower() in text:
            return exercise.id
    aliases = {
        "bench": "bench",
        "squat": "squat",
        "deadlift": "deadlift",
        "row": "row",
        "fly": "fly",
        "press": "press",
        "curl": "curl",
        "pull up": "pull",
        "pullup": "pull",
    }
    for alias, query in aliases.items():
        if alias in text:
            ids = resolve_exercise_ids(query, ctx.catalog)
            if ids:
                return query
    return None


def _mentioned_muscle(text: str, exercise: str | None) -> str | None:
    for muscle in Muscle:
        if muscle.value.replace("_", " ") in text or muscle.value in text:
            return muscle.value
    mapping = {
        "bench": "chest",
        "fly": "chest",
        "squat": "quads",
        "deadlift": "hamstrings",
        "row": "upper_back",
        "pull": "lats",
    }
    if exercise:
        for key, muscle in mapping.items():
            if key in exercise:
                return muscle
    if "bench" in text:
        return "chest"
    return None


def _compose_answer(message: str, executions: list[ToolExecution]) -> str:
    by_name = {item.name: item.result for item in executions if item.ok}
    history = by_name.get("get_exercise_history") or {}
    volume = by_name.get("get_muscle_volume") or {}
    recovery = by_name.get("get_recovery_scores") or {}
    knowledge = by_name.get("search_knowledge") or {}
    log_tools = any(
        name in by_name
        for name in (
            "get_exercise_history",
            "get_muscle_volume",
            "get_recovery_scores",
            "get_recent_workouts",
            "get_personal_records",
            "find_exercise_substitutes",
        )
    )
    if log_tools and knowledge:
        parts = ["Answer grounded in the training log and retrieved principles."]
    elif knowledge:
        parts = ["Answer grounded in retrieved training principles, not parametric memory."]
    else:
        parts = ["Answer grounded in logged training data, not generic coaching."]
    if history:
        parts.append(
            f"History for {history.get('query')}: {history.get('set_count', 0)} sets across "
            f"{history.get('sessions', 0)} sessions in {history.get('days')} days. "
            f"Estimated 1RM trend is {history.get('trend')} "
            f"(first {history.get('first_e1rm_kg')} kg, latest {history.get('latest_e1rm_kg')} kg)."
        )
        if history.get("trend") == "declining":
            parts.append(
                "Load/rep performance dropped in the log, so this is not a missing-motivation problem."
            )
        elif history.get("trend") == "flat":
            parts.append("Performance is roughly unchanged; look at volume and recovery before adding load.")
        elif history.get("set_count", 0) == 0:
            parts.append("There is no logged work for that lift in the window, so progress cannot be judged yet.")
    if volume:
        parts.append(
            f"Chest/muscle volume: {volume.get('hard_sets')} hard sets on {volume.get('muscle')} "
            f"in {volume.get('days')} days."
        )
    if recovery:
        parts.append(
            f"Recovery heuristic is {recovery.get('status')} (score {recovery.get('score')}). "
            f"{recovery.get('notes')}"
        )
    substitutes = by_name.get("find_exercise_substitutes")
    if substitutes:
        names = [row["name"] for row in substitutes.get("substitutes", [])[:3]]
        parts.append(f"Eligible substitutes for {substitutes.get('exercise_id')}: {', '.join(names) or 'none'}.")
    if knowledge:
        for row in (knowledge.get("citations") or [])[:3]:
            excerpt = str(row.get("text") or "")
            if len(excerpt) > 220:
                excerpt = excerpt[:220].rstrip() + "…"
            parts.append(f"[{row.get('document_id')}] {row.get('title')}: {excerpt}")
    if len(parts) == 1:
        parts.append("Tools ran, but the log does not contain enough detail for a stronger claim.")
    return " ".join(parts)


def _parse_reply(content: str | None) -> CoachReply:
    if not content or not content.strip():
        return CoachReply(answer="")
    text = content.strip()
    try:
        return CoachReply.model_validate(json.loads(text))
    except Exception:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if match:
            try:
                return CoachReply.model_validate(json.loads(match.group(0)))
            except Exception:
                pass
        return CoachReply(answer=text)


def _assistant_tool_message(turn: AgentTurn) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": turn.content,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }
            for call in turn.tool_calls
        ],
    }


def _log(executions: list[ToolExecution]) -> list[dict[str, Any]]:
    return [
        {
            "name": item.name,
            "arguments": item.arguments,
            "ok": item.ok,
            "result": _compact(item.result),
        }
        for item in executions
    ]


def _compact(result: dict[str, Any]) -> dict[str, Any]:
    payload = dict(result)
    if "sets" in payload and isinstance(payload["sets"], list) and len(payload["sets"]) > 8:
        payload["sets"] = payload["sets"][-8:]
    if "plan" in payload:
        payload = {key: value for key, value in payload.items() if key != "plan"}
        payload["plan_updated"] = True
    return payload
