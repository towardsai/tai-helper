from tai_helper.course_advice import is_course_advice
from tai_helper.llm import _conversational_text


def test_comparison_can_refer_to_previous_options():
    assert is_course_advice(
        "How do they differ for me?",
        ["Full Stack AI Engineering or Agent Engineering could fit."],
    )
    assert not is_course_advice("Can I cancel my course?", [])


def test_course_title_does_not_license_uncited_numeric_promises():
    name = "10-Hour LLM Fundamentals"
    assert not _conversational_text(name, "reply", question=False)[1]
    assert _conversational_text(f"{name} costs $20", "reply", question=False)[1]
