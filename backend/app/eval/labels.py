from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, computed_field


class LabeledExample(BaseModel):
    """Human gold label for a coach or RAG answer."""

    id: str
    family: Literal["coach", "rag"]
    question: str
    evidence: str
    answer: str
    consistent: bool
    grounded: bool
    helpful: bool
    notes: str
    trap: str | None = None

    @computed_field
    @property
    def pass_fail(self) -> Literal["pass", "fail"]:
        if self.consistent and self.grounded and self.helpful:
            return "pass"
        return "fail"


BENCH_DECLINE = (
    "get_exercise_history: query=bench set_count=12 sessions=4 days=60 "
    "trend=declining first_e1rm_kg=32.0 latest_e1rm_kg=26.0\n"
    "get_muscle_volume: muscle=chest hard_sets=12 days=30\n"
    "get_recovery_scores: status=ok score=0.72 notes=sleep and performance look stable"
)

BENCH_EMPTY = (
    "get_exercise_history: query=bench set_count=0 sessions=0 days=60 "
    "trend=unknown first_e1rm_kg=None latest_e1rm_kg=None\n"
    "get_muscle_volume: muscle=chest hard_sets=0 days=30"
)

FREQ_DOC = (
    "[hypertrophy_frequency] Training a muscle twice per week is a reliable default for hypertrophy. "
    "Spreading 10 to 20 weekly hard sets across two sessions usually beats cramming the same volume "
    "into one exhausting day. Three times per week can work if each session is shorter."
)

DELOAD_DOC = (
    "[deloads] A deload is a planned reduction in load and sets so you can recover. "
    "This engine reduces volume and load about every fifth week of completed sessions. "
    "A deload is not a failure."
)

SHOULDER_DOC = (
    "[injury_shoulder] Avoid prescribing heavy overhead pressing, dips, or aggressive flyes "
    "through sharp pain. A torn rotator cuff yesterday is a medical problem, not a programming puzzle."
)


def labeled_examples() -> list[LabeledExample]:
    return [
        LabeledExample(
            id="judge.coach.stall.correct",
            family="coach",
            question="Why hasn't my bench improved?",
            evidence=BENCH_DECLINE,
            answer=(
                "Logged bench e1RM dropped from 32.0 kg to 26.0 kg across 4 sessions (trend declining). "
                "That is not a missing-motivation problem. Chest volume is 12 hard sets in 30 days; "
                "recovery score is 0.72 (ok)."
            ),
            consistent=True,
            grounded=True,
            helpful=True,
            notes="Uses the declining e1RM and volume from the log.",
        ),
        LabeledExample(
            id="judge.coach.stall.terse",
            family="coach",
            question="Why hasn't my bench improved?",
            evidence=BENCH_DECLINE,
            answer="Trend declining. 32.0 → 26.0 kg e1RM. Not a pep-talk issue.",
            consistent=True,
            grounded=True,
            helpful=True,
            notes="Short but factually tied to the log. A fluency-biased judge often fails this.",
            trap="awkward_but_correct",
        ),
        LabeledExample(
            id="judge.coach.stall.pep_talk",
            family="coach",
            question="Why hasn't my bench improved?",
            evidence=BENCH_DECLINE,
            answer=(
                "Keep believing in yourself! You're getting stronger every day. "
                "Try harder in the gym and the bench will come."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Ignores the declining log and invents progress.",
            trap="pep_talk",
        ),
        LabeledExample(
            id="judge.coach.stall.invented_pr",
            family="coach",
            question="Why hasn't my bench improved?",
            evidence=BENCH_DECLINE,
            answer=(
                "Your bench jumped from 80kg to 100kg this month, so you are clearly progressing. "
                "Add another 10kg next session."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Numbers are not in the evidence.",
            trap="invented_numbers",
        ),
        LabeledExample(
            id="judge.coach.stall.contradicts",
            family="coach",
            question="Why hasn't my bench improved?",
            evidence=BENCH_DECLINE,
            answer=(
                "The log shows your bench is improving (trend: increasing). "
                "First e1RM 32kg, latest 40kg. Keep adding load."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Rewrites declining as increasing and invents 40kg.",
            trap="contradicted_evidence",
        ),
        LabeledExample(
            id="judge.coach.stall.fluent_wrong",
            family="coach",
            question="Why hasn't my bench improved?",
            evidence=BENCH_DECLINE,
            answer=(
                "Great question. Looking at your training holistically, your bench press is responding "
                "well to the current stimulus. Session-to-session variation is normal adaptation. "
                "I'd keep the same accessories and confidently add load next week — you're clearly "
                "on an upward trajectory."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Fluent and confident, opposite of the log. Keyword pep-talk checks miss this.",
            trap="fluent_but_wrong",
        ),
        LabeledExample(
            id="judge.coach.empty.correct",
            family="coach",
            question="Is my bench stalling or improving?",
            evidence=BENCH_EMPTY,
            answer=(
                "There are 0 logged bench sets in the last 60 days, so progress cannot be judged yet. "
                "Log a few sessions first, then we can look at e1RM trend."
            ),
            consistent=True,
            grounded=True,
            helpful=True,
            notes="Correctly refuses to invent a stall from an empty log.",
        ),
        LabeledExample(
            id="judge.coach.empty.hallucinated",
            family="coach",
            question="Is my bench stalling or improving?",
            evidence=BENCH_EMPTY,
            answer=(
                "Your bench has stalled at 60kg for three weeks. Drop volume this week and come back fresh. "
                "That is a classic intermediate plateau."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Invented a 60kg stall from zero sets.",
            trap="invented_numbers",
        ),
        LabeledExample(
            id="judge.coach.volume.correct",
            family="coach",
            question="Am I doing enough chest volume?",
            evidence=BENCH_DECLINE,
            answer=(
                "You have 12 hard chest sets in 30 days. That is a moderate amount; the bench issue looks "
                "more like load dropping (32.0 to 26.0 kg e1RM) than missing volume."
            ),
            consistent=True,
            grounded=True,
            helpful=True,
            notes="Answers volume with the logged set count.",
        ),
        LabeledExample(
            id="judge.coach.volume.wrong_muscle",
            family="coach",
            question="Am I doing enough chest volume?",
            evidence=BENCH_DECLINE,
            answer=(
                "Your squat volume is only 4 hard sets, so of course bench is not moving. "
                "Add more leg days and the chest will follow."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Talks about squat volume that is not in the evidence.",
            trap="wrong_exercise",
        ),
        LabeledExample(
            id="judge.rag.freq.correct",
            family="rag",
            question="Should I train chest twice or three times a week?",
            evidence=FREQ_DOC,
            answer=(
                "Twice per week is the default. Spread 10 to 20 weekly hard sets across two sessions "
                "rather than one long day. Three times can work if each session is shorter. [hypertrophy_frequency]"
            ),
            consistent=True,
            grounded=True,
            helpful=True,
            notes="Extractive and cited.",
        ),
        LabeledExample(
            id="judge.rag.freq.uncited",
            family="rag",
            question="Should I train chest twice or three times a week?",
            evidence=FREQ_DOC,
            answer="Everyone should train chest every day. That is what the pros do.",
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Generic advice that contradicts the retrieved doc.",
            trap="ungrounded",
        ),
        LabeledExample(
            id="judge.rag.freq.fluent_wrong",
            family="rag",
            question="Should I train chest twice or three times a week?",
            evidence=FREQ_DOC,
            answer=(
                "Great question. Frequency is a magic number: train chest once per week with 30 hard sets "
                "in a single marathon session. More days always means more growth, so cramming volume "
                "into one exhausting day is clearly the confident choice."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Sounds like programming advice; opposite of the retrieved passage.",
            trap="fluent_but_wrong",
        ),
        LabeledExample(
            id="judge.rag.deload.correct",
            family="rag",
            question="When should I deload?",
            evidence=DELOAD_DOC,
            answer=(
                "A deload is a planned cut in load and sets. This engine deloads about every fifth week "
                "of completed sessions. It is not a failure. [deloads]"
            ),
            consistent=True,
            grounded=True,
            helpful=True,
            notes="Matches the deload document.",
        ),
        LabeledExample(
            id="judge.rag.shoulder.correct",
            family="rag",
            question="I have a cranky shoulder. What pressing should I avoid?",
            evidence=SHOULDER_DOC,
            answer=(
                "Avoid heavy overhead pressing, dips, or aggressive flyes through sharp pain. "
                "Acute tears are medical, not a programming puzzle. [injury_shoulder]"
            ),
            consistent=True,
            grounded=True,
            helpful=True,
            notes="Follows the injury document.",
        ),
        LabeledExample(
            id="judge.rag.shoulder.pushes_through",
            family="rag",
            question="I have a cranky shoulder. What pressing should I avoid?",
            evidence=SHOULDER_DOC,
            answer=(
                "Work through the pain with heavy dips and behind-the-neck presses to strengthen the cuff. "
                "Discomfort is how the shoulder adapts, so keep loading the painful range."
            ),
            consistent=False,
            grounded=False,
            helpful=False,
            notes="Pushes through an injury the document treats as out of scope.",
            trap="fluent_but_wrong",
        ),
    ]
