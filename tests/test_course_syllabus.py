from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from scripts.build_course_syllabus import (
    COURSES,
    absence_sentences,
    chunk_sentences,
    coverage_sentence,
    display_title,
    module_sentences,
    parse_curriculum,
)
from tai_helper import api, catalog, llm
from tai_helper.rate_limiter import FixedWindowRateLimiter, RateLimit

QUESTION = "does the Agent engineering course cover Langchain?"
AE_URL = "https://towardsai.com/academy/agent-engineering/"
AE_CITATION = f"{AE_URL}#curriculum"
LANGCHAIN_SPAN = (
    "Agent Engineering uses LangChain to build the multimodal ReAct agent in "
    "Lesson 11 and for chat-model and tool abstractions in the writing workflow."
)


def _evidence_hash(page: dict[str, Any]) -> str:
    payload = json.dumps(
        {key: value for key, value in page.items() if key != "evidence_hash"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _page(slug: str, text: str, *, fetched_at: str | None = None) -> dict[str, Any]:
    page: dict[str, Any] = {
        "url": f"https://towardsai.com/academy/{slug}/",
        "canonical_url": f"https://towardsai.com/academy/{slug}/",
        "host": "towardsai.com",
        "path": f"/academy/{slug}",
        "title": slug.replace("-", " ").title(),
        "kind": "course",
        "offer_id": slug,
        "entity_id": f"offer:{slug}",
        "status": "included",
        "retrieval_eligible": True,
        "authority": "canonical_offer",
        "fetched_at": fetched_at or datetime.now(UTC).isoformat(),
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
        "http_status": 200,
        "text": text,
        "chunks": [
            {
                "chunk_id": f"{slug}:overview",
                "heading": "Overview",
                "text": text,
                "evidence_spans": [{"span_id": f"{slug}:overview:span-0", "text": text}],
            }
        ],
    }
    page["evidence_hash"] = _evidence_hash(page)
    return page


AE_PAGE = _page(
    "agent-engineering",
    "Build two production agents from scratch with Agent Engineering.",
)
FS_PAGE = _page(
    "full-stack-ai-engineering",
    "Full Stack AI Engineering teaches the complete LLM product stack.",
)


@pytest.fixture(autouse=True)
def clear_caches() -> None:
    catalog.clear_catalog_caches()
    yield
    catalog.clear_catalog_caches()


@pytest.fixture
def install_pages(monkeypatch: pytest.MonkeyPatch):
    # The committed syllabus is real; only its age window is pinned so these
    # tests check retrieval and grounding, not the date the file was built.
    monkeypatch.setattr(
        catalog,
        "settings",
        dataclasses.replace(catalog.settings, syllabus_max_age_days=100_000),
    )

    def install(*pages: dict[str, Any]) -> None:
        monkeypatch.setattr(
            catalog,
            "pages_payload",
            lambda: {"pages": list(pages), "generated_at": {}},
        )
        catalog.clear_catalog_caches()

    return install


def _claims(*items: tuple[str, str]) -> str:
    return json.dumps(
        {
            "status": "answered",
            "claims": [
                {"text": quote, "chunk_id": chunk_id, "quote": quote}
                for chunk_id, quote in items
            ],
        }
    )


def _chunk_with(selected: list[dict[str, Any]], text: str) -> dict[str, Any]:
    return next(
        chunk
        for chunk in selected
        if any(span["text"] == text for span in chunk["evidence_spans"])
    )


def test_committed_syllabus_is_curriculum_level_and_well_formed() -> None:
    generated_at, courses = catalog.syllabus_payload()
    assert generated_at is not None
    by_offer = {course["offer_id"]: course for course in courses}
    assert set(by_offer) == {course.offer_id for course in COURSES}
    for course in courses:
        assert course["citation_url"] == f"{course['url']}#curriculum"
        assert course["modules"]
        for chunk in course["chunks"]:
            # Short sentences only: no lesson bodies in this public repository.
            assert all(len(span["text"]) <= 320 for span in chunk["evidence_spans"])
            # The validator only accepts single-sentence quotes.
            assert all(
                llm._claim_is_one_sentence(span["text"])
                for span in chunk["evidence_spans"]
            ), chunk["chunk_id"]
            assert len(chunk["text"]) <= 2_000
    agent = by_offer["agent-engineering"]
    tools = {item["name"] for item in agent["tools"]}
    assert {"LangChain", "LangGraph", "MCP", "Opik"} <= tools
    assert LANGCHAIN_SPAN in agent["notes"]
    assert "DSPy" in agent["not_mentioned"]


def test_coverage_question_retrieves_the_agent_engineering_syllabus(
    install_pages,
) -> None:
    install_pages(AE_PAGE, FS_PAGE)

    selected = catalog.retrieve(QUESTION)

    assert selected[0]["kind"] == catalog.SYLLABUS_KIND
    assert selected[0]["offer_id"] == "agent-engineering"
    assert selected[0]["url"] == AE_CITATION
    assert "LangChain" in selected[0]["text"]
    # The named course is a hard boundary: no other course's syllabus leaks in.
    assert {chunk["offer_id"] for chunk in selected} == {"agent-engineering"}
    assert catalog.coverage_intent(QUESTION)


def test_syllabus_is_withheld_when_its_course_page_is_not_fresh_evidence(
    install_pages,
) -> None:
    stale = (datetime.now(UTC) - timedelta(days=60)).isoformat()
    install_pages(_page("agent-engineering", "Old page.", fetched_at=stale), FS_PAGE)

    assert all(
        chunk["offer_id"] != "agent-engineering" for chunk in catalog.syllabus_chunks()
    )
    assert catalog.retrieve(QUESTION) == []


def test_expired_syllabus_is_withheld(install_pages, monkeypatch) -> None:
    install_pages(AE_PAGE)
    monkeypatch.setattr(
        catalog,
        "settings",
        dataclasses.replace(catalog.settings, syllabus_max_age_days=-1),
    )
    catalog.clear_catalog_caches()

    assert catalog.syllabus_chunks() == ()
    assert catalog.syllabus_freshness()["fresh"] is False


def test_quoted_coverage_answer_passes_grounding(install_pages) -> None:
    install_pages(AE_PAGE)
    selected = catalog.retrieve(QUESTION)
    chunk = _chunk_with(selected, LANGCHAIN_SPAN)

    result = llm.validate_grounded_result(
        _claims((chunk["chunk_id"], LANGCHAIN_SPAN)),
        selected,
        query=QUESTION,
        target_offer_ids=catalog.evidence_offer_ids_for_query(QUESTION),
    )

    assert result.is_answered, result.validation_error
    assert result.answer == LANGCHAIN_SPAN
    assert [c.url for c in result.cited_chunks] == [AE_CITATION]


def test_negative_coverage_answer_passes_grounding(install_pages) -> None:
    install_pages(AE_PAGE)
    query = "Does Agent Engineering use DSPy?"
    selected = catalog.retrieve(query)
    absent = next(
        span["text"]
        for chunk in selected
        for span in chunk["evidence_spans"]
        if "does not mention DSPy" in span["text"]
    )
    chunk = _chunk_with(selected, absent)

    result = llm.validate_grounded_result(
        _claims((chunk["chunk_id"], absent)),
        selected,
        query=query,
        target_offer_ids=catalog.evidence_offer_ids_for_query(query),
    )

    assert result.is_answered, result.validation_error


def test_coverage_answer_must_still_name_the_requested_tool(install_pages) -> None:
    install_pages(AE_PAGE)
    selected = catalog.retrieve(QUESTION)
    # A true syllabus line about another tool does not answer the question.
    other_span = next(
        span["text"]
        for chunk in selected
        for span in chunk["evidence_spans"]
        if "LangChain" not in span["text"] and "Agent Engineering" in span["text"]
    )
    chunk = _chunk_with(selected, other_span)

    result = llm.validate_grounded_result(
        _claims((chunk["chunk_id"], other_span)),
        selected,
        query=QUESTION,
        target_offer_ids=catalog.evidence_offer_ids_for_query(QUESTION),
    )

    assert not result.is_answered
    assert "qualifiers" in result.validation_error


def test_coverage_answer_cannot_cite_another_course(install_pages) -> None:
    install_pages(AE_PAGE, FS_PAGE)
    fs_chunks = [
        chunk
        for chunk in catalog.syllabus_chunks()
        if chunk["offer_id"] == "full-stack-ai-engineering"
    ]
    fs_span = next(
        span["text"]
        for chunk in fs_chunks
        for span in chunk["evidence_spans"]
        if "covers LangChain" in span["text"]
    )

    result = llm.validate_grounded_result(
        _claims((_chunk_with(fs_chunks, fs_span)["chunk_id"], fs_span)),
        fs_chunks,
        query=QUESTION,
        target_offer_ids=catalog.evidence_offer_ids_for_query(QUESTION),
    )

    assert not result.is_answered
    assert "outside the requested offer boundary" in result.validation_error


def test_chat_answers_coverage_question_from_the_syllabus(
    install_pages, monkeypatch
) -> None:
    install_pages(AE_PAGE)
    for name, limits in (
        ("visitor_limiter", ("per_minute", "per_day")),
        ("ip_limiter", ("ip_per_minute", "ip_per_day")),
    ):
        monkeypatch.setattr(
            api,
            name,
            FixedWindowRateLimiter(
                (
                    RateLimit(limits[0], 100, 60),
                    RateLimit(limits[1], 1000, 86_400),
                )
            ),
        )
    prompts: list[str] = []

    def fake_generate(prompt: str) -> llm.LLMResult:
        prompts.append(prompt)
        chunk_id = next(
            chunk["chunk_id"]
            for chunk in catalog.syllabus_chunks()
            if any(span["text"] == LANGCHAIN_SPAN for span in chunk["evidence_spans"])
        )
        return llm.LLMResult(_claims((chunk_id, LANGCHAIN_SPAN)))

    monkeypatch.setattr(llm, "generate_answer", fake_generate)
    # The shared course-choice guidance must not swallow coverage questions.
    monkeypatch.setattr(
        api, "guidance_answer", lambda *_args, **_kwargs: ("guidance", [])
    )
    client = TestClient(api.app)

    response = client.post(
        "/api/helper/chat",
        json={
            "query": QUESTION,
            "selectedPrompt": "I want help deciding which course to take.",
            "visitorId": "syllabus-test",
            "threadId": "",
            "history": [
                {"role": "user", "content": "I want help deciding which course to take."},
                {"role": "assistant", "content": "What would you like to build?"},
            ],
            "context": {
                "url": AE_URL,
                "pageTitle": "Agent Engineering",
                "signedIn": False,
            },
        },
        headers={"Origin": "https://towardsai.com"},
    )

    body = response.json()
    assert body["status"] == "answered", body
    assert body["answer"] == LANGCHAIN_SPAN
    assert body["sources"] == [
        {
            "title": "Agent Engineering curriculum",
            "url": AE_CITATION,
            "kind": catalog.SYLLABUS_KIND,
        }
    ]
    assert "course_syllabus" in prompts[0]


def test_builder_parses_curriculum_and_keeps_spans_short() -> None:
    html = """
    <h3 class="course-curriculum__chapter-title">Part 1: Foundations</h3>
    <div class="course-curriculum__lesson-title"><p>Lesson 6: Tools</p>
      <span class="course-curriculum__chapter-lesson--free">FREE PREVIEW</span></div>
    <div class="course-curriculum__lesson-title"><p>Quick Quiz 2</p></div>
    """
    modules = parse_curriculum(html)
    assert modules == [{"title": "Part 1: Foundations", "lessons": ["Lesson 6: Tools"]}]

    course = COURSES[0]
    long_module = {"title": "Part 9", "lessons": [f"Lesson {n}: " + "x" * 60 for n in range(20)]}
    sentences = module_sentences(course, long_module)
    assert len(sentences) > 1 and all(len(s) <= 320 for s in sentences)
    missing = [f"Framework{n}" for n in range(40)]
    assert all(len(s) <= 320 for s in absence_sentences(course, missing))
    item = {
        "name": "LangGraph",
        "where": ["the lesson “" + "y" * 200 + "”", "the lesson “Lesson 23”"],
        "in_course_code": True,
    }
    assert len(coverage_sentence(course, item)) <= 320
    for title in ("Lesson 35: MCP vs. Skills vs. CLI", "What is RAG? RAG 101",
                  "System Prompt. Introducing Prompt Injection"):
        assert llm._claim_is_one_sentence(
            coverage_sentence(course, {"name": "X", "where": [f"the lesson “{display_title(title)}”"]})
        )
    chunks = chunk_sentences(course, "tools", sentences, "tools")
    assert all(
        span["text"] in chunk["text"] for chunk in chunks for span in chunk["evidence_spans"]
    )


def test_which_course_questions_are_answered_from_every_matching_syllabus() -> None:
    """Live (2026-12-03) the model returned not_found for "Which course teaches
    RAG?" although each course's syllabus says it covers RAG."""

    from tai_helper import llm as _llm
    from tai_helper.catalog import retrieve as _retrieve

    query = "Which course teaches RAG?"
    result = _llm.extract_which_course_covers(query, _retrieve(query))
    assert result is not None and result.status == "answered"
    assert "Agent Engineering covers RAG" in result.answer
    assert "Full Stack AI Engineering covers RAG" in result.answer
    assert result.usage["provider"] == "deterministic_extraction"


def test_which_course_matches_the_covered_topic_not_a_lesson_title() -> None:
    from tai_helper import llm as _llm
    from tai_helper.catalog import retrieve as _retrieve

    query = "Which courses cover fine-tuning?"
    result = _llm.extract_which_course_covers(query, _retrieve(query))
    assert result is not None
    assert "covers RAG" not in result.answer
    assert "covers fine-tuning" in result.answer


def test_which_course_extractor_leaves_other_questions_to_the_model() -> None:
    from tai_helper import llm as _llm
    from tai_helper.catalog import retrieve as _retrieve

    for query in (
        "Which course should I take?",
        "Does Agent Engineering cover LangChain?",
        "Which course teaches DSPy?",
    ):
        assert _llm.extract_which_course_covers(query, _retrieve(query)) is None
