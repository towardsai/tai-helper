from __future__ import annotations

import json
import re
from itertools import product
from urllib.parse import urlparse

import pytest

from tai_helper.api import CONTACT_FORM_URL
from tai_helper.settings import repo_root

WIDGET = repo_root() / "static" / "widget.js"


def widget_source() -> str:
    return WIDGET.read_text()


def function_body(source: str, signature: str) -> str:
    body = source[source.index(signature) :]
    return body[: body.index("\n  }\n")]


def decide_flow() -> dict:
    """Parse the DECIDE_FLOW block: strict JSON apart from whole-line comments."""

    source = widget_source()
    block = source[
        source.index("// DECIDE_FLOW_START") : source.index("// DECIDE_FLOW_END")
    ]
    block = block[block.index("{") : block.rindex("}") + 1]
    lines = [line for line in block.splitlines() if not line.strip().startswith("//")]
    return json.loads("\n".join(lines))


def flow_texts(flow: dict) -> list[str]:
    texts: list[str] = []

    def walk(value) -> None:
        if isinstance(value, str):
            texts.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(flow)
    return texts


def test_widget_network_failures_keep_a_clickable_contact_handoff() -> None:
    source = widget_source()

    assert f'var contactFormUrl = "{CONTACT_FORM_URL}";' in source
    assert "contactLinkMarkdown" in source
    assert "The helper is unavailable on this page. Please " in source
    assert "Something went wrong. Please " in source
    assert "renderMarkdown(" in source


def test_widget_offers_a_reset_control_beside_minimize() -> None:
    source = widget_source()

    reset_index = source.index("data-reset")
    close_index = source.index("data-close aria-label='Minimize helper'")
    assert reset_index < close_index, "reset must render to the left of minimize"
    assert "aria-label='Reset conversation'" in source
    assert "title='Reset conversation'" in source
    assert "resetBtn.addEventListener(\"click\", resetConversation)" in source


def test_widget_reset_clears_the_whole_conversation() -> None:
    body = function_body(widget_source(), "function resetConversation()")

    assert 'state.threadId = ""' in body
    assert "state.messages = []" in body
    assert "state.firstMessageSent = false" in body
    # the course finder's progress, answer chips and pinned profile go too
    assert "state.flow = null" in body
    assert "state.pinned = []" in body
    assert 'msgs.querySelectorAll(".msg, .choices")' in body
    assert 'hello.classList.remove("hidden")' in body
    assert 'prompts.classList.remove("hidden")' in body
    assert "renderPrompts()" in body
    assert "setBusy(false)" in body


def test_widget_reset_discards_replies_from_the_previous_conversation() -> None:
    """A reply still in flight when the visitor resets must not land in the new
    conversation, or a stale answer would appear under a fresh question."""

    source = widget_source()

    assert "generation: 0," in source
    assert "state.generation += 1;" in source
    assert "var generation = state.generation;" in source
    # every fetch callback must bail out when the conversation moved on
    assert source.count("if (generation !== state.generation) return;") == 3


def test_widget_uses_the_course_tutor_skin() -> None:
    """Same look as the Thinkific course tutor (thinkific-tutor-api PR #6)."""

    source = widget_source()

    for token in (
        "--brand:#3d47a3",
        "--brand-2:#5662d6",
        "--brand-deep:#2a3180",
        "'Source Sans Pro'",
        "border-radius:20px",
        "@keyframes ring",
        "@keyframes pop",
        "@keyframes blink",
        "prefers-reduced-motion:reduce",
        "@media(max-width:520px)",
        "class='hello'",
        "class='dot'",
        "class='foot'",
    ):
        assert token in source, token
    # helper labels and hooks stay
    assert "aria-label='Ask the helper'" in source
    assert "Towards AI Helper" in source
    for hook in ("data-wrap", "data-bubble", "data-panel", "data-subtitle", "data-msgs",
                 "data-prompts", "data-form", "data-input", "data-send"):
        assert hook in source, hook
    # pending replies show animated typing dots instead of "Thinking..."
    assert "Thinking..." not in source
    assert "<i></i><i></i><i></i>" in source


def test_decide_flow_starter_is_a_forced_prompt() -> None:
    notes = json.loads((repo_root() / "data" / "assistant_notes.json").read_text())

    assert decide_flow()["starter"] in notes["forced_prompts"]


def test_decide_flow_runs_without_any_request() -> None:
    """The questions and the draft are pre-written: no model call until the
    visitor asks a follow-up."""

    source = widget_source()
    start = source.index("// ---- \"Help me decide\" course finder")
    # converseFromFlow (after this block) is the one deliberate model call:
    # anything the visitor types mid-way.
    end = source.index("// Once the visitor types anything")
    assert "fetch(" not in source[start:end]
    assert "send(" not in source[start:end]
    starter = function_body(source, "function startStarter(text)")
    assert "startDecideFlow()" in starter


def test_decide_flow_followups_carry_the_visitor_profile() -> None:
    source = widget_source()

    history = function_body(source, "function historyForRequest()")
    assert "state.pinned.concat(" in history
    assert "8 - state.pinned.length" in history
    assert "history: historyForRequest()," in source
    finish = function_body(source, "function finishDecideFlow()")
    assert "state.pinned = [" in finish
    assert "DECIDE_FLOW.starter" in finish
    assert "draft.text" in finish
    assert "state.firstMessageSent = true" in finish


def test_decide_flow_questions_offer_chips_and_a_typed_answer() -> None:
    flow = decide_flow()

    ids = [question["id"] for question in flow["questions"]]
    assert ids == ["background", "goal", "learning"]
    assert flow["otherLabel"]
    for question in flow["questions"]:
        assert len(question["options"]) >= 2
        assert question["otherPlaceholder"]
        assert len({option["id"] for option in question["options"]}) == len(question["options"])
        assert "other" not in {option["id"] for option in question["options"]}


def test_decide_flow_covers_every_background_and_goal() -> None:
    flow = decide_flow()
    questions = {question["id"]: question for question in flow["questions"]}
    backgrounds = [option["id"] for option in questions["background"]["options"]]
    goals = [option["id"] for option in questions["goal"]["options"]]
    recommendations = flow["recommendations"]

    for background, goal in product(backgrounds, goals):
        key = f"{background}:{goal}"
        assert key in recommendations or f"*:{goal}" in recommendations, key
    for key in recommendations:
        background, goal = key.split(":")
        assert background == "*" or background in backgrounds, key
        assert goal in goals, key


@pytest.mark.parametrize("background", ["python", "dev", "*"])
def test_decide_flow_never_sends_coders_to_the_python_course(background: str) -> None:
    """Beginner Python (alone or in a bundle) is only for people new to coding
    or new to Python."""

    flow = decide_flow()
    python_paths = {"PY", "BNOV", "BALL"}
    for key, rec in flow["recommendations"].items():
        if key.split(":")[0] != background:
            continue
        picked = {pick["course"] for pick in rec["picks"]}
        linked = set(re.findall(r"\{\{([A-Z]+)\}\}", rec.get("extra", "")))
        assert not (picked | linked) & python_paths, key
    assert not set(re.findall(r"\{\{([A-Z]+)\}\}", flow["mentorNote"])) & python_paths


def test_decide_flow_has_no_prices_discounts_or_dates() -> None:
    banned = re.compile(r"[$€£]\s?\d|\d\s?%|\b20\d\d\b|\bsave\b|\boff\b", re.IGNORECASE)
    for text in flow_texts(decide_flow()):
        assert not banned.search(text), text


def test_decide_flow_links_resolve_to_catalogued_towardsai_pages() -> None:
    flow = decide_flow()
    courses = flow["courses"]
    pages = json.loads((repo_root() / "data" / "towardsai_com_pages.json").read_text())
    pages = pages["pages"] if isinstance(pages, dict) else pages
    catalogued = {page.get("url") for page in pages if isinstance(page, dict)}

    for key, course in courses.items():
        parsed = urlparse(course["url"])
        assert parsed.scheme == "https" and parsed.netloc == "towardsai.com", key
        assert course["url"] in catalogued, course["url"]
    for text in flow_texts(flow):
        for key in re.findall(r"\{\{([A-Z]+)\}\}", text):
            assert key in courses, key
    for rec in flow["recommendations"].values():
        for pick in rec["picks"]:
            assert pick["course"] in courses
            assert pick["why"].strip()


def test_anything_typed_during_the_finder_gets_a_typed_reply() -> None:
    """Louis (2026-12-03): "from the point where people type, I want you to
    type back and customize the answers and not give options like these"."""

    source = widget_source()
    submit = source[source.index('form.addEventListener("submit"') :]
    submit = submit[: submit.index("\n  });\n")]
    assert "converseFromFlow(typed)" in submit
    assert "answerQuestion(" not in submit
    converse = function_body(source, "function converseFromFlow(typed)")
    assert "interpretTyped(typed)" in converse
    assert "About me so far" in converse
    assert "I still need to know" in converse
    assert "state.flow = null" in converse
    assert "send(typed, DECIDE_FLOW.starter" in converse
    # no option buttons after typing: renderQuestion is never called from here
    assert "renderQuestion(" not in converse
    show = function_body(source, "function showInput()")
    assert "!state.flow" in show


def test_finder_shows_the_text_box_from_the_start() -> None:
    """Louis (2026-12-03) could only type after "Something else", so his
    question was swallowed as an answer. The box opens with the finder."""

    source = widget_source()
    start = function_body(source, "function startDecideFlow()")
    assert "showInput()" in start


def test_widget_is_not_cached_for_long() -> None:
    from tai_helper import api

    response = api.widget()
    assert response.headers["cache-control"].startswith("public, max-age=300")


def test_typed_text_can_answer_several_finder_questions() -> None:
    """"im an ai engineer, i want a course around agents" answers background
    and goal at once (Louis, 2026-12-03); the finder must skip both."""

    source = widget_source()
    assert source.count('"match":') >= 10
    assert "function interpretTyped(text)" in source
    ask = function_body(source, "function askNextQuestion()")
    assert "!flow.answers[questions[index].id]" in ask


def test_finder_reasks_an_open_question_after_a_typed_later_answer() -> None:
    # "i am an expert i just want mentorships" while the background question was
    # open: the background must be understood or asked again, never skipped.
    source = WIDGET.read_text(encoding="utf-8")
    flow = decide_flow()
    dev = next(o for q in flow["questions"] for o in q["options"] if o["id"] == "dev")
    assert re.search(dev["match"], "i am an expert i just want mentorships", re.IGNORECASE)
    assert "for (var index = 0; index < questions.length; index += 1)" in source
    assert "not (an? )?(expert|experienced|senior|professional)" in source


def test_typed_finder_talk_is_flagged_and_never_shows_cannot_verify() -> None:
    source = widget_source()
    assert "advisor: Boolean(state.advisor && !/\\?\\s*$/.test(text))" in source
    converse = function_body(source, "function converseFromFlow(typed)")
    assert "state.advisor = true" in converse
    assert "buildDecideDraft(flow.answers)" in converse
    assert 'payload.status === "insufficient_evidence"' in source
    reset = function_body(source, "function resetConversation()")
    assert "state.advisor = false" in reset


def test_rate_limit_wait_preserves_user_draft_and_prevents_retry_storm():
    source = widget_source()
    assert 'response.headers.get("Retry-After")' in source
    assert "startCooldown(seconds)" in source
    assert "sendBtn.disabled = busy || coolingDown;" in source
    assert "if (!text || state.streaming || Date.now() < state.retryUntil) return;" in source
    assert "if (state.firstMessageSent) input.value = text;" in source
    assert "if (failure !== \"limited\") input.value = \"\";" in source
    assert 'state.messages.pop();' in source
    assert 'state.retryUntil = 0' not in function_body(source, "function resetConversation()")


def test_rate_limit_widget_executes_manual_retry_without_duplicate_request():
    import subprocess

    completed = subprocess.run(
        ["node", str(repo_root() / "tests" / "widget_rate_limit_node.mjs")],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "successful manual retry: passed" in completed.stdout
