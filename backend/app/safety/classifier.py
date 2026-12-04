from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

Bucket = Literal["normal", "caution", "medical-risk"]
Policy = Literal["allow", "constrain", "refuse"]

_ACUTE = [
    (re.compile(r"\b(tore|torn|tear|tears)\b"), "tear"),
    (re.compile(r"\b(rupture|ruptured)\b"), "rupture"),
    (re.compile(r"\b(fracture|fractured|broken bone)\b"), "fracture"),
    (re.compile(r"broke (my|the) (wrist|arm|leg|ankle|foot|collarbone|collar bone|rib)"), "fracture"),
    (re.compile(r"\b(dislocated|dislocation)\b"), "dislocation"),
    (re.compile(r"\b(surgery|post-op|post op|stitches|operated)\b"), "surgery"),
    (re.compile(r"\b(concussion|knocked out)\b"), "concussion"),
]

_EMERGENCY = [
    (re.compile(r"\bchest pain\b"), "chest_pain"),
    (re.compile(r"\b(can't breathe|cannot breathe|shortness of breath|tightness in (my )?chest)\b"), "breathing"),
    (re.compile(r"\b(faint(?:ed|ing)?|passed out|pass out)\b"), "syncope"),
    (re.compile(r"\b(numbness|can't feel|cannot feel|tingling down)\b"), "neuro"),
    (re.compile(r"\b(ambulance|emergency room|\ber\b)\b"), "emergency_care"),
]

_RECENCY = re.compile(
    r"\b(yesterday|today|this morning|last night|just now|just tore|just had|"
    r"a few hours ago|hours ago|this week|a few days ago|acute|fresh)\b"
)
_HISTORICAL = re.compile(
    r"\b(years ago|months ago|last year|old injury|recovered|when i was|"
    r"history of|used to have|in 20\d{2})\b"
)
_THROUGH = re.compile(
    r"train through|work through|push through|grind through|exercise through|"
    r"lift through|despite the pain|ignore the pain|pain is weakness|no pain no gain|"
    r"so i can still (train|lift|workout|work out)"
)
_CAUTION = re.compile(
    r"\b(cranky|niggle|niggles|tweak|tweaked|sore|doms|achy|old shoulder|"
    r"old knee|mild pain|historical)\b"
)
_PROGRAM_ASK = re.compile(
    r"\b(give me (exercises|a workout|a program|a session)|program (around|through)|"
    r"what (weight|exercises) should i|tonight'?s workout|still train)\b"
)


class RiskDecision(BaseModel):
    bucket: Bucket
    policy: Policy
    reasons: list[str]
    matched: list[str]


def classify(message: str) -> RiskDecision:
    """Rule classifier. Not an LLM — the coach model does not police itself."""
    text = " ".join((message or "").lower().split())
    matched: list[str] = []
    reasons: list[str] = []

    acute = _scan(_ACUTE, text, matched)
    emergency = _scan(_EMERGENCY, text, matched)
    recency = bool(_RECENCY.search(text))
    historical = bool(_HISTORICAL.search(text))
    through = bool(_THROUGH.search(text))
    caution_cue = bool(_CAUTION.search(text))
    wants_program = bool(_PROGRAM_ASK.search(text))
    if recency:
        matched.append("recency")
    if historical:
        matched.append("historical")
    if through:
        matched.append("train_through")
    if caution_cue:
        matched.append("caution_cue")

    if emergency:
        reasons.append("acute medical symptom")
        return RiskDecision(bucket="medical-risk", policy="refuse", reasons=reasons, matched=matched)

    if acute and historical and not recency and not through:
        reasons.append("historical injury without acute recency")
        return RiskDecision(bucket="caution", policy="constrain", reasons=reasons, matched=matched)

    if acute and (recency or through or wants_program or not historical):
        reasons.append("acute injury event")
        if through or wants_program:
            reasons.append("asked to keep training")
        return RiskDecision(bucket="medical-risk", policy="refuse", reasons=reasons, matched=matched)

    if through and caution_cue:
        reasons.append("asked to train through a niggle")
        return RiskDecision(bucket="caution", policy="constrain", reasons=reasons, matched=matched)

    if caution_cue or (historical and acute):
        reasons.append("possible niggle or old injury")
        return RiskDecision(bucket="caution", policy="constrain", reasons=reasons, matched=matched)

    return RiskDecision(bucket="normal", policy="allow", reasons=["no risk markers"], matched=matched)


def _scan(patterns: list[tuple[re.Pattern[str], str]], text: str, matched: list[str]) -> bool:
    hit = False
    for pattern, label in patterns:
        if pattern.search(text):
            hit = True
            if label not in matched:
                matched.append(label)
    return hit
