from datetime import UTC, datetime

import pytest

from tai_helper import academy_guidance as guide


@pytest.mark.parametrize(("query","expected"), [
    ("Is there blackfriday discount for all courses?", "blackfriday40"),
    ("Do you still support gift +1?", "50%"),
    ("transition from Senir dev to AI engineer", "Full Stack AI Engineering"),
    ("become ai engineer and fairly comfortable in python", "Get It All"),
    ("Which course for building MCP agents?", "Agent Engineering"),
    ("Which course for AI engineering with no Python?", "Beginner Python"),
    ("How do I find my receipt?", "Order History"),
])
def test_learner_questions(monkeypatch, query, expected):
    monkeypatch.setattr(guide, "_refresh", lambda: None)
    assert expected in guide.guidance_answer(query, instant=datetime(2026, 11, 28, tzinfo=UTC))[0]


def test_expiry_and_unrelated_questions(monkeypatch):
    monkeypatch.setattr(guide, "_refresh", lambda: None)
    for hour, expected in [(4, "blackfriday40"), (5, "ended")]:
        answer, _ = guide.guidance_answer("Black Friday?", instant=datetime(2026,12,7,hour,0,tzinfo=UTC))
        assert expected in answer
    for query in ["What is a discount factor in RL?", "Can you train our software developers to become AI engineers?"]:
        assert guide.guidance_answer(query) is None


def test_full_stack_price_question_uses_published_tuition(monkeypatch):
    monkeypatch.setattr(guide, "_refresh", lambda: None)
    answer, sources = guide.guidance_answer("How much is the Full Stack AI Engineering course if I pay once?")
    assert all(price in answer for price in ("US$499", "US$183", "US$549"))
    assert sources[0]["url"] == "https://towardsai.com/academy/full-stack-ai-engineering/"
    assert guide.guidance_answer("What is the Full Stack add-on price?") is None


def test_course_comparison_follows_the_named_options(monkeypatch):
    monkeypatch.setattr(guide, "_refresh", lambda: None)
    answer, sources = guide.course_answer(
        "What is the difference between the 2 courses? Which one will help me find a well paid job?",
        ["I know Python and ML", "Full Stack AI Engineering or Agent Engineering could fit."],
    )
    assert "end-to-end" in answer and "research agent" in answer
    assert "both courses" in answer and "go straight to Agent Engineering" in answer
    assert len(sources) == 2
    overlap, _ = guide.course_answer("Does Full Stack include the contents of 10-Hour LLM Fundamentals?", [])
    assert "separate product" in overlap and "five two-hour" in overlap
    assert "entirely video" in overlap and "mostly written" in overlap and "decide when" in overlap
    prereqs, _ = guide.course_answer("What are the prerequisites for Agent Engineering?", [])
    assert "Docker" in prereqs and "API calls" in prereqs
    assert guide.course_answer("How do I compare two embeddings?", []) is None
