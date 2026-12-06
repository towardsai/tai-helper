"""Reviewed course facts for grounded, conversational recommendations."""

import json
import re
from pathlib import Path

_FACTS = json.loads(Path(__file__).with_name("course_facts.json").read_text())
_COURSE = re.compile(
    r"\b(?:courses?|cours|programs?|programme|full[ -]stack|fundamentals|agent engineering|master ai for work|beginner python|mentorship|syllabus)\b",
    re.IGNORECASE,
)
_CHOICE = re.compile(
    r"compar|differ|différ|prerequis|prérequ|background|experience|recommend|recommand|which|should i|start|career|portfolio|prefer|job|coding|code|python|inclu|choisir|commencer|formation|learn|fit|next|better|rather|versus|vs\b|focus|video|vidéo|worth|skip",
    re.IGNORECASE,
)
_POLICY = re.compile(
    r"preview|discount|coupon|price|cost|refund|receipt|cancel|billing|gift|black friday|scholarship|rabais|tarif|prix|rembourse",
    re.IGNORECASE,
)


def is_course_advice(question, history):
    if _POLICY.search(question):
        return False
    return bool(
        _CHOICE.search(question) and _COURSE.search(" ".join([*history[-2:], question]))
    )


def course_evidence():
    return [
        {
            "title": row["title"],
            "url": row["url"],
            "offer_id": row["id"],
            "chunk_id": "course-advice-" + row["id"],
            "kind": "curriculum",
            "text": " ".join(row["facts"]),
            "evidence_spans": [{"text": fact} for fact in row["facts"]],
        }
        for row in _FACTS
    ]
