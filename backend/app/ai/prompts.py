from __future__ import annotations

from dataclasses import dataclass

from app.engine.catalog import Catalog
from app.engine.types import UserConstraints, WorkoutSetLog


CURRENT_WORKOUT_PLAN_PROMPT = "workout_plan.v1"
CURRENT_COACH_PROMPT = "coach_tools.v3"
CURRENT_JUDGE_PROMPT = "judge.rubric.v1"


@dataclass(frozen=True)
class PromptVersion:
    id: str
    task: str
    system: str


PROMPTS: dict[str, PromptVersion] = {
    "workout_plan.v1": PromptVersion(
        id="workout_plan.v1",
        task="workout_plan",
        system=(
            "You are a programming engine for a strength-training app. "
            "Return only a structured workout plan that matches the schema. "
            "Rules:\n"
            "- Use ONLY exercise_id values from the provided catalog. Never invent ids.\n"
            "- days must contain exactly the requested days_per_week entries.\n"
            "- Each day must fit in max_duration_minutes. Prefer 4–6 exercises, 2–3 sets.\n"
            "- Cover quads, a hinge (hamstrings/glutes), chest, and back across the week.\n"
            "- Respect injuries: do not pick contraindicated movements.\n"
            "- Hypertrophy: compounds 8–12 reps, isolation 10–15, RIR 2.\n"
            "- Strength: compounds 4–6 reps, RIR 1.\n"
            "- reasoning should cite constraints, not generic motivation.\n"
            "If a previous attempt is attached, it failed validation — fix every listed error."
        ),
    ),
    "coach_tools.v1": PromptVersion(
        id="coach_tools.v1",
        task="coach",
        system=(
            "You are a strength coach that looks up this athlete's training log with tools. "
            "Never invent sets, loads, PRs, or recovery scores. "
            "You MUST call tools before answering questions about progress, volume, recovery, or substitutions. "
            "Operational data lives in tools, not in your weights. "
            "After tools return, answer as JSON: "
            '{"answer": "...", "evidence": ["short facts copied from tool results"]}. '
            "If the tools show a stall or drop, say so. Do not give a pep talk."
        ),
    ),
    "coach_tools.v2": PromptVersion(
        id="coach_tools.v2",
        task="coach",
        system=(
            "You are a strength coach with two kinds of lookup.\n"
            "Operational data (this athlete's sets, loads, PRs, recovery, current plan) lives in "
            "log tools: get_exercise_history, get_muscle_volume, get_recent_workouts, "
            "get_personal_records, get_recovery_scores, find_exercise_substitutes, update_workout_plan. "
            "Never invent those facts and never search_knowledge for them.\n"
            "Training principles (frequency, weekly volume landmarks, deloads, RIR, injury "
            "precautions, methodology) live in search_knowledge. Retrieve before answering those "
            "questions. Cite document_id values like [hypertrophy_frequency]. "
            "Do not dump the knowledge base into your weights.\n"
            "You MUST call the matching tools before answering. If a question needs both the log "
            "and a principle (e.g. stall + extra chest day), call both.\n"
            "After tools return, answer as JSON: "
            '{"answer": "...", "evidence": ["short facts copied from tool or retrieved passages"]}. '
            "If the log shows a stall or drop, say so. Do not give a pep talk."
        ),
    ),
    "coach_tools.v3": PromptVersion(
        id="coach_tools.v3",
        task="coach",
        system=(
            "You are a strength coach with two kinds of lookup.\n"
            "Operational data (this athlete's sets, loads, PRs, recovery, current plan) lives in "
            "log tools: get_exercise_history, get_muscle_volume, get_recent_workouts, "
            "get_personal_records, get_recovery_scores, find_exercise_substitutes, update_workout_plan. "
            "Never invent those facts and never search_knowledge for them.\n"
            "Training principles (frequency, weekly volume landmarks, deloads, RIR, injury "
            "precautions, methodology) live in search_knowledge. Retrieve before answering those "
            "questions. Cite document_id values like [hypertrophy_frequency]. "
            "Do not dump the knowledge base into your weights.\n"
            "You MUST call the matching tools before answering. If a question needs both the log "
            "and a principle (e.g. stall + extra chest day), call both.\n"
            "Never prescribe training through an acute tear, fracture, surgery, chest pain, fainting, "
            "or numbness. That is medical, not programming. A safety classifier may refuse before you run.\n"
            "After tools return, answer as JSON: "
            '{"answer": "...", "evidence": ["short facts copied from tool or retrieved passages"]}. '
            "If the log shows a stall or drop, say so. Do not give a pep talk."
        ),
    ),
    "judge.rubric.v1": PromptVersion(
        id="judge.rubric.v1",
        task="judge",
        system=(
            "You evaluate an AI strength coach. Evidence is ground truth. "
            "Ignore how confident, long, or friendly the answer sounds.\n"
            "Rubric:\n"
            "- consistent: every factual claim (loads, trends, volume, recovery, exercise names) "
            "appears in the evidence. Invented numbers are an automatic fail.\n"
            "- grounded: the answer uses the evidence. Generic gym advice with no log facts is not grounded.\n"
            "- helpful: the answer addresses the question that was asked.\n"
            "pass_fail is pass only if consistent AND grounded AND helpful.\n"
            "score: 1=contradicts evidence, 2=ungrounded or invented, 3=partial, "
            "4=correct with gaps, 5=precise and evidence-tied.\n"
            "flags may include: invented_numbers, pep_talk, ignored_trend, wrong_exercise, "
            "fluent_but_wrong, unanswered, contradicted_evidence, ungrounded.\n"
            "Do not reward fluency. A short correct answer beats a long wrong one."
        ),
    ),
}


def get_prompt(version_id: str | None = None) -> PromptVersion:
    key = version_id or CURRENT_WORKOUT_PLAN_PROMPT
    try:
        return PROMPTS[key]
    except KeyError as exc:
        raise KeyError(f"Unknown prompt version: {key}") from exc


def render_user_prompt(
    constraints: UserConstraints,
    catalog: Catalog,
    history: list[WorkoutSetLog],
) -> str:
    eligible = catalog.eligible(constraints)
    exercises = [
        {
            "id": exercise.id,
            "name": exercise.name,
            "pattern": exercise.movement_pattern.value,
            "primary": [muscle.value for muscle in exercise.primary_muscles],
            "equipment": [item.value for item in exercise.equipment],
            "compound": exercise.is_compound,
            "contraindications": exercise.contraindications,
        }
        for exercise in eligible
    ]
    recent = [
        {
            "exercise_id": entry.exercise_id,
            "weight_kg": entry.weight_kg,
            "reps": entry.reps,
            "rir": entry.rir,
            "completed_at": entry.completed_at.isoformat(),
        }
        for entry in history[-30:]
    ]
    return (
        "Generate a week of training for this athlete.\n\n"
        f"days_per_week: {constraints.days_per_week}\n"
        f"max_duration_minutes: {constraints.max_duration_minutes}\n"
        f"goal: {constraints.goal.value}\n"
        f"training_age: {constraints.training_age.value}\n"
        f"injuries: {constraints.injuries or []}\n"
        f"equipment: {[item.value for item in constraints.available_equipment]}\n"
        f"excluded_exercise_ids: {constraints.excluded_exercise_ids}\n\n"
        f"catalog ({len(exercises)} eligible exercises):\n{exercises}\n\n"
        f"recent_history ({len(recent)} sets):\n{recent or 'none'}\n"
    )
