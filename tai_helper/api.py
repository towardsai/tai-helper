from __future__ import annotations

import asyncio
import logging
import re
from threading import Lock
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import llm
from .academy_guidance import guidance_answer
from .business_advice import business_answer
from .catalog import (
    OFFER_QUERY_ALIASES,
    allowed_paths_by_host,
    coupon_intent,
    coverage_intent,
    evidence_offer_ids_for_query,
    forced_prompts,
    freshness,
    in_scope,
    offer_ids_for_query,
    page_is_allowed,
    retrieve,
    sources_from_pages,
    syllabus_freshness,
)
from .course_advice import course_evidence, is_course_advice
from .holiday_offer import holiday_answer
from .monitoring import HelperMonitor
from .program_faq import FAQ_URL, program_answer, public_page
from .rate_limiter import FixedWindowRateLimiter, RateLimit
from .schemas import HelperChatRequest, HelperChatResponse, SourceOut
from .settings import repo_root, settings

logger = logging.getLogger(__name__)

CONTACT_FORM_URL = "https://towardsai.com/academy/contact/#contact"

app = FastAPI(title="Towards AI Helper API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Retry-After"],
)


@app.middleware("http")
async def reject_oversized_bodies(request: Request, call_next):
    content_length = request.headers.get("content-length")
    try:
        too_large = (
            content_length is not None and int(content_length) > settings.max_body_bytes
        )
    except ValueError:
        too_large = False
    if too_large:
        return JSONResponse({"detail": "Request body too large"}, status_code=413)
    return await call_next(request)


STATIC_DIR = repo_root() / "static"
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


visitor_limiter = FixedWindowRateLimiter(
    (
        RateLimit("per_minute", settings.rate_limit_per_minute, 60),
        RateLimit("per_day", settings.rate_limit_per_day, 24 * 60 * 60),
    )
)
ip_limiter = FixedWindowRateLimiter(
    (
        RateLimit("ip_per_minute", settings.ip_rate_limit_per_minute, 60),
        RateLimit("ip_per_day", settings.ip_rate_limit_per_day, 24 * 60 * 60),
    )
)
global_limiter = FixedWindowRateLimiter(
    (RateLimit("global_per_minute", settings.rate_limit_global_per_minute, 60),)
)


def _client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        return forwarded_for.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def _header_host_allowed(value: str) -> bool:
    if not value:
        return False
    hostname = (urlparse(value).hostname or "").lower()
    return any(
        hostname == allowed.lower() or hostname.endswith("." + allowed.lower())
        for allowed in settings.allowed_hosts
    )


def _require_allowed_browser_origin(request: Request) -> None:
    origin = request.headers.get("origin", "")
    referer = request.headers.get("referer", "")
    if _header_host_allowed(origin) or _header_host_allowed(referer):
        return
    raise HTTPException(
        status_code=403,
        detail="Requests must come from a configured Towards AI public site.",
    )


def _rate_key(request: Request, payload: HelperChatRequest) -> str:
    visitor_id = payload.visitorId.strip()[:80]
    if visitor_id:
        return f"visitor:{visitor_id}"
    return f"ip:{_client_ip(request)}"


_limit_lock = Lock()


def _check_rate_limits(request: Request, payload: HelperChatRequest) -> None:
    checks = (
        (global_limiter, "global", "Global rate limit exceeded"),
        (ip_limiter, _client_ip(request), "Rate limit exceeded"),
        (visitor_limiter, _rate_key(request, payload), "Rate limit exceeded"),
    )
    # Check every scope before consuming any. A person already blocked by a
    # visitor limit must not burn shared-IP/global capacity for other visitors.
    with _limit_lock:
        for limiter, key, detail in checks:
            result = limiter.check(key, consume=False)
            if not result.allowed:
                raise HTTPException(
                    status_code=429,
                    detail=f"{detail}: {result.limit_name}",
                    headers={"Retry-After": str(result.retry_after_seconds)},
                )
        for limiter, key, _detail in checks:
            limiter.check(key)


DECIDE_STARTER = "I want help deciding which course to take."

def _history_text(payload: HelperChatRequest) -> list[str]:
    return [turn.content for turn in payload.history[-settings.max_history_turns :]]


def _user_history_text(payload: HelperChatRequest) -> list[str]:
    return [
        turn.content
        for turn in payload.history[-settings.max_history_turns :]
        if turn.role == "user"
    ]


_REFERENT = re.compile(
    r"\b(it|its|this|that|these|those|them|they|this one|that one|the course)\b",
    re.IGNORECASE,
)


def _grounding_query(payload: HelperChatRequest, query: str) -> str:
    """Name the course a follow-up like "what are the prerequisites for it?"
    refers to, so the validator can match the evidence to that course.

    Only the visitor's own earlier sentences that name an offer are used (the
    course finder sends "I'm considering X." as a visitor turn); assistant text
    never decides the target.
    """

    if offer_ids_for_query(query) or not _REFERENT.search(query):
        return query
    # Only the course names go in: other words from the earlier sentence would
    # count as extra qualifiers the answer must address.
    for turn in reversed(_user_history_text(payload)):
        lowered = re.sub(r"\s+", " ", turn.casefold())
        names = []
        for offer_id in sorted(offer_ids_for_query(turn)):
            found = [a for a in OFFER_QUERY_ALIASES.get(offer_id, ()) if a in lowered]
            if found:
                names.append(max(found, key=len))
        if names:
            return f"{query} ({' and '.join(names)})"
    return query


def _retrieval_query(payload: HelperChatRequest) -> str:
    """Use current intent, adding only a real user referent when it is needed."""

    query = payload.query.strip()
    if not payload.history:
        return query

    words = set(re.findall(r"[a-z0-9'-]+", query.casefold()))
    contextual_terms = {
        "it",
        "that",
        "this",
        "they",
        "them",
        "those",
        "price",
        "cost",
        "discount",
        "included",
        "access",
        "refund",
        "duration",
        "hours",
        "lessons",
        "prerequisites",
    }
    needs_context = len(words) <= 12 and bool(words & contextual_terms)
    if not needs_context:
        return query

    starters = set(forced_prompts())
    prior_user_turns = [
        turn.strip()
        for turn in _user_history_text(payload)
        if turn.strip() and turn.strip() not in starters and turn.strip() != query
    ]
    if not prior_user_turns:
        return query
    return f"{prior_user_turns[-1]}\n{query}"


def _validate_payload(payload: HelperChatRequest) -> None:
    if payload.context.signedIn:
        raise HTTPException(
            status_code=403, detail="Helper is only for signed-out visitors."
        )
    if not page_is_allowed(payload.context.url):
        raise HTTPException(
            status_code=403, detail="Helper is only available on public pages."
        )
    if len(payload.query.strip()) > settings.max_query_chars:
        raise HTTPException(status_code=400, detail="Question is too long.")
    if not payload.history and payload.query.strip() not in forced_prompts():
        raise HTTPException(
            status_code=400,
            detail="Please choose one of the starter prompts first.",
        )


def _contact_intent(text: str) -> bool:
    lowered = text.casefold()
    return any(
        phrase in lowered
        for phrase in (
            "contact form",
            "contact the team",
            "contact a person",
            "contact someone",
            "customer support",
            "talk to a person",
            "talk to someone",
            "speak to a person",
            "speak to someone",
            "reach the team",
            "email the team",
        )
    )


def _contact_answer() -> str:
    return f"Please [contact the Towards AI team]({CONTACT_FORM_URL})."


def _out_of_scope_answer() -> str:
    return (
        "For free help with your AI questions, ask the "
        "[Learn AI Together community on Discord](https://discord.gg/learnaitogether). "
        "For personalized, professional guidance on your project, "
        "[join the paid Towards AI mentorship](https://towardsai.com/academy/mentorship/)."
    )


def _insufficient_evidence_answer() -> str:
    return (
        "I couldn't verify that from the current Towards AI pages, so I don't want "
        f"to guess. Please [contact the Towards AI team]({CONTACT_FORM_URL}) "
        "for confirmation."
    )


async def _flush_monitor(monitor: HelperMonitor) -> None:
    await asyncio.to_thread(monitor.flush)


def _schedule_monitor(monitor: HelperMonitor) -> None:
    if not monitor.enabled:
        return
    task = asyncio.create_task(_flush_monitor(monitor))

    def log_failure(done: asyncio.Task) -> None:
        try:
            done.result()
        except Exception:
            logger.warning("Background Opik monitor flush failed.", exc_info=True)

    task.add_done_callback(log_failure)


@app.get("/program-faq", response_class=HTMLResponse)
def program_faq() -> str:
    return public_page()


@app.get("/healthz")
def healthcheck() -> dict[str, Any]:
    # Stays 200 even when degraded: this is the Space liveness probe, and
    # failing it would restart a container that is running perfectly well.
    # The catalog block is what the scheduled keepalive check inspects.
    catalog_state = freshness()
    return {
        "status": "ok" if catalog_state["fresh"] else "degraded",
        "catalog": catalog_state,
        "syllabus": syllabus_freshness(),
    }


@app.get("/helper-widget.js")
@app.get("/widget.js")
def widget() -> FileResponse:
    path = STATIC_DIR / "widget.js"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Widget not found")
    # Without a cache header browsers kept an old widget for hours after a
    # deploy (Louis saw a fixed bug again on 2026-12-03). Five minutes max.
    return FileResponse(
        path,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=300, must-revalidate"},
    )


@app.get("/api/helper/config")
def public_config() -> dict[str, Any]:
    opik_ready = bool(settings.opik_enabled and settings.opik_api_key)
    return {
        "name": "Towards AI Helper",
        "allowedHosts": list(settings.allowed_hosts),
        "siteWideHosts": list(settings.site_wide_hosts),
        "allowedPathsByHost": allowed_paths_by_host(),
        "forcedPrompts": forced_prompts(),
        "rateLimits": {
            "perMinute": settings.rate_limit_per_minute,
            "perDay": settings.rate_limit_per_day,
            "ipPerMinute": settings.ip_rate_limit_per_minute,
            "ipPerDay": settings.ip_rate_limit_per_day,
        },
        "monitoring": {
            "opikEnabled": opik_ready,
            "opikProject": settings.opik_project_name if opik_ready else "",
        },
    }


@app.post("/api/helper/chat")
async def chat(request: Request, payload: HelperChatRequest) -> HelperChatResponse:
    _require_allowed_browser_origin(request)
    _validate_payload(payload)
    _check_rate_limits(request, payload)

    query = payload.query.strip()
    thread_id = payload.threadId.strip() or uuid4().hex
    selected_pages: list[dict[str, Any]] = []
    sources: list[dict[str, str]] = []
    usage: dict[str, Any] = {}
    latency_ms = 0
    error_message = ""
    response_status = "insufficient_evidence"

    # A visitor typing inside "Help me decide" gets a model reply in their own
    # terms (Louis, 2026-12-03), not canned guidance or the off-topic refusal.
    advisor = payload.advisor and bool(payload.history)
    try:
        choosing = is_course_advice(query, _history_text(payload))
        guide = None
        if not (coverage_intent(query) or advisor or choosing):
            guide = await asyncio.to_thread(guidance_answer, query, _user_history_text(payload), policy_only=True)
        if guide:
            answer, links = guide
            sources = [dict(link, kind="academy_guidance") for link in links]
            response_status = "answered"
        elif (holiday := holiday_answer(query, payload.context.url)):
            answer, sources = holiday
            response_status = "answered"
        elif coupon_intent(query):
            answer = "If you’re a student or need a special discount, please email Louis at louis@towardsai.net. Include the course you’re interested in and a brief note about your circumstances."
            response_status = "policy"
        elif _contact_intent(query):
            answer = _contact_answer()
            response_status = "policy"
        elif (business := business_answer(query, _user_history_text(payload))):
            answer, sources = business
            response_status = "answered"
        elif not choosing and (program := program_answer(query, _user_history_text(payload), payload.context.url)):
            answer, topic = program
            sources = [{"title": "Towards AI program FAQ", "url": f"{FAQ_URL}#{topic}", "kind": "program_faq"}]
            response_status = "answered"
        elif not (advisor or choosing) and not in_scope(query, _history_text(payload)):
            answer = _out_of_scope_answer()
            response_status = "out_of_scope"
        else:
            retrieval_text = _retrieval_query(payload)
            if advisor:
                retrieval_text = " ".join([retrieval_text, *_user_history_text(payload)])
            selected_pages = retrieve(retrieval_text, current_url=payload.context.url)
            if choosing:
                selected_pages = course_evidence() + selected_pages
            if not selected_pages:
                answer = _insufficient_evidence_answer()
            else:
                prompt = llm.build_prompt(
                    query=query,
                    selected_prompt=payload.selectedPrompt or query,
                    current_url=payload.context.url,
                    page_title=payload.context.pageTitle,
                    history=[
                        (turn.role, turn.content)
                        for turn in payload.history[-settings.max_history_turns :]
                    ],
                    selected_pages=selected_pages,
                    advisor=advisor or choosing,
                )
                if choosing:
                    prompt += "\nResolve references such as “the two courses” from the latest named options in the conversation. Compare those specific options only. Lead with a direct answer about the teaching approach or the learner’s goal. Use at most 150 words. Answer the actual question first. For course comparisons, distinguish format, overlapping topics, inclusion of videos, and the learner’s prior shipped projects when relevant. Give a clear starting point. For a career question, explain the sequence and when experienced builders can skip ahead. A reader asking about both content and access needs both answers. If naming a numbered course, copy its full title. Put teaching format and access in separate cited claims. Select only relevant evidence."
                retrieval_query = _retrieval_query(payload)
                target_offer_ids = evidence_offer_ids_for_query(retrieval_query)
                grounded = llm.extract_mentorship_course_access(
                    query,
                    selected_pages,
                    target_offer_ids=target_offer_ids,
                )
                if grounded is None:
                    grounded = llm.extract_enterprise_software_to_ai_engineer(
                        query,
                        selected_pages,
                    )
                if grounded is None and not choosing:
                    grounded = llm.extract_which_course_covers(query, selected_pages)
                if grounded is None:
                    grounded = await asyncio.to_thread(
                        llm.generate_grounded_answer,
                        prompt,
                        selected_pages,
                        # The advisor reply recommends; claims only need
                        # to be verbatim, not to answer a narrow question.
                        query="" if advisor or choosing else _grounding_query(payload, query),
                        target_offer_ids=None if choosing else target_offer_ids,
                    )
                usage = grounded.usage
                latency_ms = grounded.latency_ms
                if grounded.is_answered:
                    answer = grounded.answer
                    response_status = "answered"
                    sources = sources_from_pages(
                        [
                            {
                                "title": chunk.title,
                                "url": chunk.url,
                                "kind": chunk.kind,
                            }
                            for chunk in grounded.cited_chunks
                        ]
                    )
                else:
                    if not payload.history and query == DECIDE_STARTER:
                        # This starter supplies no goals or experience. Asking
                        # for those makes no factual claim and needs no citation.
                        answer = (
                            "What would you like to build or achieve, and how "
                            "comfortable are you with Python?"
                        )
                        response_status = "policy"
                    else:
                        answer = _insufficient_evidence_answer()
                    if grounded.status == "validation_failure":
                        error_message = (
                            "grounding validation failed: "
                            f"{grounded.validation_error[:400]}"
                        )
    except Exception:
        error_message = "helper generation failed"
        logger.exception("helper generation failed")
        answer = _insufficient_evidence_answer()
        sources = []
        response_status = "insufficient_evidence"

    monitor = HelperMonitor(
        query=query,
        answer=answer,
        current_url=payload.context.url,
        selected_prompt=payload.selectedPrompt or query,
        visitor_key=_rate_key(request, payload),
        thread_id=thread_id,
        sources=sources,
        usage=usage,
        latency_ms=latency_ms,
        error_message=error_message,
    )
    _schedule_monitor(monitor)

    return HelperChatResponse(
        answer=answer,
        threadId=thread_id,
        sources=[SourceOut(**source) for source in sources],
        status=response_status,
        usage=usage,
    )
