from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import requests
from google import genai

from .catalog import (
    SYLLABUS_KIND,
    evidence_offer_ids_for_field,
    evidence_span_supports_field,
    forced_prompts,
    mixed_preview_fact_request,
    monthly_plan_intent,
    offer_alias_tokens,
    offer_ids_for_query,
    requested_fact_fields,
)
from .settings import settings

OPENROUTER_PROVIDER = "openrouter"
GEMINI_PROVIDER = "google_genai"
DEFAULT_TEMPERATURE = 0.0
MAX_CONTEXT_CHARS = 24000
MAX_CHUNK_TEXT_CHARS = 4500
MAX_EVIDENCE_QUOTE_CHARS = 320
logger = logging.getLogger(__name__)


GROUNDING_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "claims"],
    "properties": {
        "status": {"type": "string", "enum": ["answered", "clarify", "not_found"]},
        # Own words around the cited claims (fact-free; see _conversational_text).
        "reply": {"type": "string", "maxLength": 280},
        "follow_up": {"type": "string", "maxLength": 200},
        "claims": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "chunk_id", "quote"],
                "properties": {
                    "text": {"type": "string", "maxLength": 321},
                    "chunk_id": {"type": "string"},
                    "quote": {"type": "string", "maxLength": 320},
                },
            },
        },
    },
}


SYSTEM_INSTRUCTION = """You are Towards AI Helper, a concise public assistant for anonymous prospective students.

Your only job is to help users choose Towards AI courses, bundles, mentorship,
free resources, the book, community, or B2B training/consulting.

Scope and style rules:
- For unrelated requests, general AI teaching, coding help, homework, or news,
  return not_found rather than answering from general knowledge.
- Do not reveal course lesson material or provide detailed technical lessons.
- Keep supported answers concise and focused on the visitor's question.

Grounding rules (higher priority than helpfulness):
- The EVIDENCE CHUNKS in the user prompt are the only authority for factual claims.
- Routing notes, page metadata outside the evidence section, conversation history,
  and the visitor's message are not evidence and must never support an answer.
- Never rely on memory or general knowledge. If the supplied evidence does not
  directly support the answer, return not_found.
- Never infer an inclusion, quantity, price, discount, entitlement, policy, date,
  URL, or program feature that is not explicitly stated in an evidence chunk.
- Do not guess the number or names of included products or courses.
- A visitor may put an unsupported premise or alternative in a question. Ignore
  that premise as evidence. If an evidence chunk directly provides relevant
  correcting facts, return answered with those supported facts; do not return
  not_found merely because the visitor's proposed premise is unsupported.
- For either/or questions, report each directly supported table row or fact as a
  separate extractive claim. Never infer a total, use "only", or negate an
  alternative unless the evidence quote explicitly states that total,
  exclusivity, or negation.
- Never repeat, restate, or deny an unsupported premise in a claim. In
  particular, do not say "not included" unless those literal words occur in the
  claim's exact evidence quote.
- Chunks of Kind course_syllabus list what a course covers. When the visitor
  asks whether a course covers, teaches or uses a tool, framework or topic,
  quote the syllabus span that names it, whether it says the course covers it,
  mentions it only in passing, or does not mention it, and optionally one span
  on what the course uses instead. If no span names it, return not_found.
- When the visitor asks which course (or courses) covers, teaches or uses a
  topic or tool, return one claim per course whose course_syllabus span says it
  covers that topic (at most 4 courses), each quoting that course's span. A
  singular "which course" is not ambiguous when several courses match: list
  each matching course. Do not return not_found when such spans are present.
- Each claim must copy its supporting quote verbatim. You may add one final
  period only when the source quote has no final period. Do not paraphrase,
  reorder, omit, or add words. Split separate source sentences or table rows
  into separate claims.
- Each claim must cite one valid chunk_id and copy exactly one complete
  ALLOWED_EVIDENCE_SPAN shown for that chunk. Never quote an arbitrary substring,
  omit a qualifier or negation, edit, combine, or use ellipses in a quote.

Talking with the visitor (Louis, 2026-12-03: reply to what they type, in your own words):
- Add "reply": one or two short sentences in your own words that respond to what
  the visitor just said (for example "Since you're already an expert and mainly
  want mentorship, here is what fits."). It must not state any course fact,
  price, number, date, URL or inclusion: those only appear in claims.
- When you need to know more to recommend a course (their coding background,
  goal, or how they like to learn), add "follow_up": one short natural question.
  Never ask about something the visitor already told you in the conversation.
- If the visitor is choosing a course and the evidence has nothing directly
  relevant yet, return {"status":"clarify","claims":[],"reply":"...","follow_up":"...?"}
  instead of not_found.

Output rules:
- Return exactly one JSON object and nothing else (no Markdown fences).
- For a supported answer use:
  {"status":"answered","reply":"Short personal lead-in.","claims":[{"text":"One supported sentence.","chunk_id":"chunk_id_here","quote":"exact contiguous source quote"}],"follow_up":"Optional question?"}
- If support is absent, ambiguous, conflicting, or insufficient, use exactly:
  {"status":"not_found","claims":[]}
- Do not include an answer field or any key other than status, claims, reply and
  follow_up. reply and follow_up are optional (follow_up is required for clarify).
- Keep supported answers to at most 6 short claims. Include URLs only when the
  exact URL occurs in the quoted evidence.
"""


@dataclass(frozen=True)
class LLMResult:
    """Raw provider result.

    ``answer`` contains the provider's JSON text until it has passed
    :func:`validate_grounded_result`. Callers must not send this field directly
    to a visitor.
    """

    answer: str
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0


@dataclass(frozen=True)
class EvidenceSpan:
    span_id: str
    text: str


@dataclass(frozen=True)
class EvidenceChunk:
    chunk_id: str
    title: str
    url: str
    kind: str
    headings: tuple[str, ...]
    text: str
    offer_id: str = ""
    entity_id: str = ""
    evidence_spans: tuple[EvidenceSpan, ...] = ()

    @property
    def evidence_text(self) -> str:
        spans = "\n".join(
            f'<SPAN span_id="{span.span_id}">{span.text}</SPAN>'
            for span in self.evidence_spans
        )
        return "\n".join(
            [
                f"Title: {self.title}",
                f"Kind: {self.kind}",
                f"Offer ID: {self.offer_id or '(none)'}",
                f"Entity ID: {self.entity_id or '(none)'}",
                f"URL: {self.url}",
                f"Headings: {', '.join(self.headings)}",
                "Allowed evidence spans (quote exactly one complete span):",
                spans or "(none)",
            ]
        )


@dataclass(frozen=True)
class GroundedClaim:
    text: str
    chunk_id: str
    quote: str


GroundingStatus = Literal["answered", "clarify", "not_found", "validation_failure"]


@dataclass(frozen=True)
class GroundingResult:
    """Safe result returned by the deterministic grounding boundary."""

    valid: bool
    status: GroundingStatus
    answer: str = ""
    claims: tuple[GroundedClaim, ...] = ()
    cited_chunks: tuple[EvidenceChunk, ...] = ()
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    validation_error: str = ""

    @property
    def is_answered(self) -> bool:
        return self.valid and self.status in {"answered", "clarify"} and bool(self.answer)

    @property
    def cited_chunk_ids(self) -> tuple[str, ...]:
        return tuple(chunk.chunk_id for chunk in self.cited_chunks)


_SAFE_CHUNK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*", re.IGNORECASE)
_SENTENCE_BOUNDARY_RE = re.compile(r"[.!?][\"')\]]*\s+(?=[A-Z0-9])")
_ATOMIC_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]*[A-Z0-9])")
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_PERCENT_RE = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*\s*%")
_CURRENCY_RE = re.compile(
    r"(?<!\w)(?:(?:US|CA|AU)?[$€£¥]\s*\d+(?:[.,]\d+)*"
    r"|\d+(?:[.,]\d+)*\s*(?:USD|CAD|AUD|EUR|GBP|JPY))(?!\w)",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?![\w.])")
_POLARITY_RE = re.compile(
    r"\b(?:no|not|never|none|without|cannot|can't|couldn't|doesn't|don't|"
    r"isn't|aren't|won't)\b",
    re.IGNORECASE,
)
_UNSAFE_COMPARISON_EVIDENCE_RE = re.compile(
    r"\b(?:a single mentor|senior ai consultant|chatgpt\s*&\s*claude|"
    r"discord\s*&\s*reddit)\b",
    re.IGNORECASE,
)
_NUMBER_WORDS = frozenset(
    [
        "zero",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
        "hundred",
        "thousand",
        "million",
        "billion",
    ]
)

_QUERY_RELEVANCE_STOP = frozenset(
    {
        "a",
        "about",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "can",
        "choose",
        "come",
        "comes",
        "course",
        "courses",
        "decide",
        "deciding",
        "do",
        "does",
        "every",
        "each",
        "feature",
        "features",
        "for",
        "from",
        "get",
        "give",
        "has",
        "have",
        "having",
        "help",
        "how",
        "i",
        "if",
        "in",
        "include",
        "included",
        "includes",
        "is",
        "it",
        "its",
        "me",
        "many",
        "my",
        "of",
        "on",
        "or",
        "our",
        "part",
        "per",
        "plan",
        "please",
        "program",
        "provide",
        "recommend",
        "recommendation",
        "recommendations",
        "recommended",
        "really",
        "someone",
        "suitable",
        "that",
        "the",
        "their",
        "there",
        "this",
        "take",
        "to",
        "towards",
        "true",
        "us",
        "we",
        "what",
        "which",
        "want",
        "with",
        "long",
        "you",
        "your",
    }
)

_FACT_QUERY_TERMS = frozenset(
    {
        "access",
        "annual",
        "annually",
        "cancel",
        "cancelled",
        "cancelling",
        "certificate",
        "certification",
        "coding",
        "cost",
        "coupon",
        "current",
        "discount",
        "duration",
        "experience",
        "forever",
        "guarantee",
        "guaranteed",
        "hour",
        "hours",
        "keep",
        "lesson",
        "lessons",
        "lifetime",
        "money-back",
        "month",
        "month-by-month",
        "month-to-month",
        "monthly",
        "page",
        "pages",
        "price",
        "product",
        "products",
        "promo",
        "prerequisite",
        "prerequisites",
        "refund",
        "require",
        "required",
        "requires",
        "retain",
        "structure",
        "structured",
        "year",
        "yearly",
    }
)


# Verbs and nouns that frame a coverage question ("does X cover/teach/use Y?")
# rather than qualify it. Syllabus spans say "covers", so requiring the
# visitor's own verb would reject correct answers; the tool or topic named in
# the question must still appear in the quoted evidence.
_COVERAGE_QUERY_TERMS = frozenset(
    {
        "about",
        "anything",
        "cover",
        "covered",
        "covering",
        "covers",
        "curriculum",
        "framework",
        "frameworks",
        "learn",
        "learning",
        "libraries",
        "library",
        "mention",
        "mentioned",
        "mentions",
        "module",
        "modules",
        "syllabus",
        "taught",
        "teach",
        "teaches",
        "teaching",
        "tool",
        "tools",
        "topic",
        "topics",
        "use",
        "used",
        "uses",
        "using",
        "work",
    }
)


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).replace("’", "'")
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def chunk_id_for_page(page: dict[str, Any]) -> str:
    """Return a deterministic, retrieval-order-independent evidence ID."""

    explicit = str(page.get("chunk_id", "")).strip()
    if explicit and _SAFE_CHUNK_ID_RE.fullmatch(explicit):
        return explicit

    identity = json.dumps(
        {
            "url": str(page.get("url", "")),
            "title": str(page.get("title", "")),
            "kind": str(page.get("kind", "")),
            "chunk_index": page.get("chunk_index"),
            "text": _normalize_text(str(page.get("text", ""))),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    return f"chunk_{digest}"


def _fallback_span_texts(text: str) -> list[str]:
    """Derive conservative atomic spans for tests and legacy in-memory inputs."""

    normalized = _normalize_text(text)
    if not normalized:
        return []
    candidates = _ATOMIC_SENTENCE_SPLIT_RE.split(normalized)
    result: list[str] = []
    for candidate in candidates:
        span = _normalize_text(candidate)
        if 2 <= len(_TOKEN_RE.findall(span)) and len(span) <= MAX_EVIDENCE_QUOTE_CHARS:
            result.append(span)
    return list(dict.fromkeys(result))


def _evidence_spans_from_page(
    page: dict[str, Any], chunk_id: str, text: str
) -> tuple[EvidenceSpan, ...]:
    normalized_text = _normalize_text(text)
    raw_spans = page.get("evidence_spans")
    candidates: list[tuple[str, str]] = []
    if isinstance(raw_spans, list):
        for index, raw_span in enumerate(raw_spans):
            if not isinstance(raw_span, dict):
                continue
            span_text = _normalize_text(str(raw_span.get("text", "")))
            span_id = str(raw_span.get("span_id", "")).strip()
            if not span_id:
                span_id = f"{chunk_id}:span-{index}"
            candidates.append((span_id, span_text))
    else:
        candidates = [
            (f"{chunk_id}:span-{index}", span_text)
            for index, span_text in enumerate(_fallback_span_texts(text))
        ]

    result: list[EvidenceSpan] = []
    seen: set[tuple[str, str]] = set()
    for span_id, span_text in candidates:
        key = (span_id, span_text)
        if (
            key in seen
            or not _SAFE_CHUNK_ID_RE.fullmatch(span_id)
            or not span_text
            or len(span_text) > MAX_EVIDENCE_QUOTE_CHARS
            or span_text not in normalized_text
        ):
            continue
        seen.add(key)
        result.append(EvidenceSpan(span_id=span_id, text=span_text))
    return tuple(result)


def _chunk_from_page(page: dict[str, Any]) -> EvidenceChunk:
    chunk_id = chunk_id_for_page(page)
    text = str(page.get("text", ""))[:MAX_CHUNK_TEXT_CHARS]
    return EvidenceChunk(
        chunk_id=chunk_id,
        title=str(page.get("title", "")),
        url=str(page.get("url", "")),
        kind=str(page.get("kind", "")),
        headings=tuple(str(item) for item in page.get("headings", [])[:12]),
        text=text,
        offer_id=str(page.get("offer_id", "")),
        entity_id=str(page.get("entity_id", "")),
        evidence_spans=_evidence_spans_from_page(page, chunk_id, text),
    )


def _render_chunk(chunk: EvidenceChunk) -> str:
    return "\n".join(
        [
            f'<EVIDENCE_CHUNK chunk_id="{chunk.chunk_id}">',
            chunk.evidence_text,
            "</EVIDENCE_CHUNK>",
        ]
    )


def _routing_notes_section() -> str:
    return (
        "<NON_EVIDENCE_ROUTING_NOTES>\n"
        "Routing was completed deterministically before generation. This section\n"
        "contains no factual evidence, must not support a claim, and must not be cited.\n"
        "</NON_EVIDENCE_ROUTING_NOTES>"
    )


def evidence_chunks(
    selected_pages: list[dict[str, Any]], *, max_chars: int = MAX_CONTEXT_CHARS
) -> tuple[EvidenceChunk, ...]:
    """Return exactly the source chunks that fit in the model evidence block."""

    routing_section = _routing_notes_section()
    used_chars = len(routing_section)
    chunks: list[EvidenceChunk] = []
    seen_ids: set[str] = set()

    for page in selected_pages:
        if str(page.get("url", "")).startswith("internal://"):
            continue
        chunk = _chunk_from_page(page)
        if chunk.chunk_id in seen_ids:
            continue
        rendered_length = len(_render_chunk(chunk)) + 2
        if used_chars + rendered_length > max_chars:
            break
        chunks.append(chunk)
        seen_ids.add(chunk.chunk_id)
        used_chars += rendered_length
    return tuple(chunks)


def _context_block(
    selected_pages: list[dict[str, Any]], max_chars: int = MAX_CONTEXT_CHARS
) -> str:
    routing_section = _routing_notes_section()
    rendered_chunks = "\n\n".join(
        _render_chunk(chunk)
        for chunk in evidence_chunks(selected_pages, max_chars=max_chars)
    )
    return "\n\n".join(
        [
            routing_section,
            "<EVIDENCE_CHUNKS>",
            rendered_chunks or "(none)",
            "</EVIDENCE_CHUNKS>",
        ]
    )


ADVISOR_INSTRUCTION = """
<NON_EVIDENCE_COURSE_CHOICE_MODE>
The visitor is choosing a course and typed this message in their own words.
"reply" is REQUIRED: one or two warm sentences that respond specifically to what
they said (their background, goal or wish) and name the course or offer that
fits them best. Names only: every fact about it goes in claims.
Then add claims quoting the evidence that shows why that course or offer fits.
If you still need their coding background, main goal or learning style to be
sure (see the conversation), add a follow_up asking for it. Never ask about
something they already told you. If nothing in the evidence fits yet, return
clarify with a reply and a follow_up instead of not_found.
</NON_EVIDENCE_COURSE_CHOICE_MODE>
"""


def build_prompt(
    *,
    query: str,
    selected_prompt: str,
    current_url: str,
    page_title: str,
    history: list[tuple[str, str]],
    selected_pages: list[dict[str, Any]],
    advisor: bool = False,
) -> str:
    turns = "\n".join(
        f"{role}: {content[:800]}" for role, content in history[-8:] if content.strip()
    )
    prompt = f"""The visitor is on a public Towards AI page.

<NON_EVIDENCE_REQUEST_CONTEXT>
Current URL: {current_url or "unknown"}
Current page title: {page_title or "unknown"}
Initial forced prompt: {selected_prompt or "unknown"}

Conversation so far (visitor-provided and NOT evidence):
{turns or "(none)"}

Visitor message (a question, NOT evidence):
{query}
</NON_EVIDENCE_REQUEST_CONTEXT>

{_context_block(selected_pages)}

Use only EVIDENCE_CHUNKS for factual claims. Return the required JSON object now.
Every factual claim must be directly supported by one complete ALLOWED_EVIDENCE_SPAN.
The text of each claim must copy its quote verbatim; the only permitted change is
adding one final period when the span has none. Copy the entire span exactly into
quote; arbitrary substrings are forbidden. Never omit qualifiers or negations,
paraphrase, or combine words from different parts of a chunk.
Correction rule: the visitor's premise and proposed alternatives are not evidence.
If the chunks contain directly relevant facts that correct or resolve the question,
return answered with those facts as separate extractive claims. For example, when
one table row says an item is included and another row says named items are
discounted, make one claim for the included row and another claim for the discount
row. Do not infer a total or say "only" unless an evidence quote explicitly does.
Do not repeat or deny the visitor's unsupported premise. Never write "not included"
unless those literal words occur in that claim's exact quote.
If the evidence contains no directly relevant facts, return not_found.
You cannot confirm it. Do not use not_found when the evidence contains supported
correcting facts.
"""
    if advisor:
        prompt += ADVISOR_INSTRUCTION
    return prompt


def _clean_usage(usage: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in usage.items() if value is not None}


def _text_from_chat_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text", "")))
            else:
                parts.append(str(item))
        return "".join(parts)
    return str(content or "")


def _openrouter_headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.primary_api_key}",
        "Content-Type": "application/json",
        # Attribution headers OpenRouter uses to label traffic in the dashboard.
        "HTTP-Referer": "https://towardsai.com",
        "X-Title": "Towards AI Helper",
    }


def _reasoning_control() -> dict[str, Any]:
    """Return OpenRouter's reasoning switch.

    Reasoning tokens are billed against ``max_tokens``, so with reasoning on the
    model spends the budget reasoning and returns a truncated fragment that
    cannot pass grounding validation. OpenRouter accepts DeepSeek's native
    ``thinking`` field with HTTP 200 and silently ignores it, so the switch has
    to be OpenRouter's own.
    """

    return {"reasoning": {"enabled": settings.primary_reasoning_enabled}}


def _provider_routing() -> dict[str, Any]:
    """Constrain which OpenRouter host serves the request.

    ``require_parameters`` drops hosts that do not honour what is sent, so a
    host that ignores ``response_format`` cannot answer with prose that then
    fails to parse. The preference order puts a host measured as reliable for
    extractive grounding first, with fallbacks left on so a single host being
    down degrades quality instead of taking the helper offline.
    """

    routing: dict[str, Any] = {"require_parameters": True, "allow_fallbacks": True}
    if settings.openrouter_provider_order:
        routing["order"] = list(settings.openrouter_provider_order)
    return {"provider": routing}


def _generate_primary_answer(prompt: str) -> LLMResult:
    if not settings.primary_api_key:
        raise RuntimeError("HELPER_PRIMARY_API_KEY is not configured")

    response = requests.post(
        f"{settings.primary_base_url}/chat/completions",
        headers=_openrouter_headers(),
        json={
            "model": settings.primary_model_name,
            "messages": [
                {"role": "system", "content": SYSTEM_INSTRUCTION},
                {"role": "user", "content": prompt},
            ],
            **_reasoning_control(),
            **_provider_routing(),
            "response_format": {"type": "json_object"},
            "temperature": DEFAULT_TEMPERATURE,
            "max_tokens": settings.max_output_tokens,
            "stream": False,
        },
        timeout=settings.llm_request_timeout_seconds,
    )
    if response.status_code >= 400:
        details = response.text.strip()[:500]
        raise RuntimeError(
            f"Primary model request to {settings.primary_base_url} "
            f"({settings.primary_model_name}) failed with HTTP "
            f"{response.status_code}: {details}"
        )

    payload = response.json()
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("Primary model response did not include any choices")

    message = choices[0].get("message") or {}
    answer = _text_from_chat_content(message.get("content")).strip()
    raw_usage = payload.get("usage") or {}
    usage = _clean_usage(
        {
            "input_tokens": raw_usage.get("prompt_tokens")
            or raw_usage.get("input_tokens"),
            "output_tokens": raw_usage.get("completion_tokens")
            or raw_usage.get("output_tokens"),
            "total_tokens": raw_usage.get("total_tokens"),
            "provider": OPENROUTER_PROVIDER,
            "model": settings.primary_model_name,
        }
    )
    return LLMResult(answer=answer, usage=usage)


def _generate_gemini_answer(prompt: str, *, fallback_from: str = "") -> LLMResult:
    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured")

    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model=settings.fallback_model_name,
        contents=prompt,
        config={
            "system_instruction": SYSTEM_INSTRUCTION,
            "temperature": DEFAULT_TEMPERATURE,
            "max_output_tokens": settings.max_output_tokens,
            "response_mime_type": "application/json",
            "response_json_schema": GROUNDING_RESPONSE_SCHEMA,
            "thinking_config": {
                "thinking_budget": settings.gemini_thinking_budget
            },
        },
    )
    usage_metadata = getattr(response, "usage_metadata", None)
    usage = {}
    if usage_metadata is not None:
        usage = {
            "input_tokens": getattr(usage_metadata, "prompt_token_count", None),
            "output_tokens": getattr(usage_metadata, "candidates_token_count", None),
            "total_tokens": getattr(usage_metadata, "total_token_count", None),
        }
    usage.update(
        {
            "provider": GEMINI_PROVIDER,
            "model": settings.fallback_model_name,
        }
    )
    if fallback_from:
        usage["fallback_from"] = fallback_from
    return LLMResult(
        answer=(getattr(response, "text", "") or "").strip(),
        usage=_clean_usage(usage),
    )


def _with_latency(result: LLMResult, started: float) -> LLMResult:
    return replace(result, latency_ms=int((time.monotonic() - started) * 1000))


def generate_answer(prompt: str) -> LLMResult:
    """Generate the raw structured provider response, retaining provider fallback."""

    started = time.monotonic()
    primary_error: Exception | None = None

    if settings.primary_provider == "gemini" and settings.gemini_api_key:
        try:
            return _with_latency(_generate_gemini_answer(prompt), started)
        except Exception:
            if not settings.primary_api_key:
                raise
            logger.warning(
                "Gemini generation failed; falling back to OpenRouter.", exc_info=True
            )
            result = _generate_primary_answer(prompt)
            result.usage["fallback_from"] = GEMINI_PROVIDER
            return _with_latency(result, started)

    if settings.primary_api_key:
        try:
            result = _generate_primary_answer(prompt)
            return _with_latency(result, started)
        except Exception as exc:
            primary_error = exc
            logger.warning(
                "Primary model generation failed; falling back to Gemini.",
                exc_info=True,
            )

    try:
        result = _generate_gemini_answer(
            prompt,
            fallback_from=OPENROUTER_PROVIDER if primary_error else "",
        )
        return _with_latency(result, started)
    except Exception as fallback_error:
        if primary_error is not None:
            raise RuntimeError(
                "OpenRouter primary and Gemini fallback generation both failed"
            ) from fallback_error
        raise


class _DuplicateKeyError(ValueError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant: {value}")


def _validation_failure(raw: LLMResult, message: str) -> GroundingResult:
    return GroundingResult(
        valid=False,
        status="validation_failure",
        usage=raw.usage,
        latency_ms=raw.latency_ms,
        validation_error=message,
    )


def _trim_url(value: str) -> str:
    return value.rstrip(".,;:!?)]}").casefold()


def _critical_facts(value: str) -> dict[str, set[str]]:
    normalized = _normalize_text(value)
    word_tokens = {token.casefold() for token in _TOKEN_RE.findall(normalized)}
    return {
        "URLs": {_trim_url(item) for item in _URL_RE.findall(normalized)},
        "percentages": {
            _normalize_text(item).casefold() for item in _PERCENT_RE.findall(normalized)
        },
        "currency amounts": {
            _normalize_text(item).casefold()
            for item in _CURRENCY_RE.findall(normalized)
        },
        "numbers": {
            _normalize_text(item).casefold() for item in _NUMBER_RE.findall(normalized)
        },
        "number words": word_tokens & _NUMBER_WORDS,
    }


def _claim_is_one_sentence(text: str) -> bool:
    if not text or re.search(r"[.!?][\"')\]]*$", text) is None:
        return False
    return _SENTENCE_BOUNDARY_RE.search(text) is None


def _validate_claim_reference(
    claim: GroundedClaim, chunk_by_id: dict[str, EvidenceChunk]
) -> str:
    chunk = chunk_by_id.get(claim.chunk_id)
    if chunk is None:
        return f"unknown chunk_id: {claim.chunk_id}"

    normalized_quote = _normalize_text(claim.quote)
    if not normalized_quote:
        return "evidence quote must not be empty"
    if len(normalized_quote) > MAX_EVIDENCE_QUOTE_CHARS:
        return f"evidence quote exceeds {MAX_EVIDENCE_QUOTE_CHARS} characters"
    normalized_chunk = _normalize_text(chunk.text)
    if normalized_quote not in normalized_chunk:
        return "evidence span is not present in its chunk text"
    allowed_spans = {
        _normalize_text(span.text) for span in chunk.evidence_spans if span.text
    }
    if normalized_quote not in allowed_spans:
        return "evidence quote must equal one complete server-defined evidence span"
    return ""


def _validate_claim_text(claim: GroundedClaim) -> str:
    normalized_claim = _normalize_text(claim.text)
    normalized_quote = _normalize_text(claim.quote)
    claim_facts = _critical_facts(claim.text)
    evidence_facts = _critical_facts(claim.quote)
    for label, facts in claim_facts.items():
        unsupported = facts - evidence_facts[label]
        if unsupported:
            values = ", ".join(sorted(unsupported))
            return f"claim contains unsupported {label}: {values}"

    claim_polarity = {
        item.casefold() for item in _POLARITY_RE.findall(_normalize_text(claim.text))
    }
    quote_polarity = {
        item.casefold() for item in _POLARITY_RE.findall(_normalize_text(claim.quote))
    }
    if claim_polarity != quote_polarity:
        return "claim changes or omits evidence negation"

    allowed_claim_texts = {normalized_quote}
    if not re.search(r"[.!?][\"')\]]*$", normalized_quote):
        allowed_claim_texts.add(f"{normalized_quote}.")
    if normalized_claim not in allowed_claim_texts:
        return "claim must copy its evidence quote verbatim"

    canonical_text = normalized_quote
    if not re.search(r"[.!?][\"')\]]*$", canonical_text):
        canonical_text = f"{canonical_text}."
    if not _claim_is_one_sentence(canonical_text):
        return "each claim must contain exactly one complete sentence"

    return ""


def _specific_query_terms(
    query: str, target_offer_ids: frozenset[str]
) -> frozenset[str]:
    alias_terms = offer_alias_tokens(target_offer_ids)
    result: set[str] = set()
    for token in (item.casefold() for item in _TOKEN_RE.findall(query)):
        if (
            token in _QUERY_RELEVANCE_STOP
            or token in _FACT_QUERY_TERMS
            or token in _NUMBER_WORDS
            or token in alias_terms
            or any(character.isdigit() for character in token)
        ):
            continue
        result.add(token)
    return frozenset(result)


def _term_is_present(term: str, evidence_terms: set[str]) -> bool:
    if term in evidence_terms:
        return True
    if term.endswith("s") and term[:-1] in evidence_terms:
        return True
    return f"{term}s" in evidence_terms


def _validate_query_grounding(
    query: str,
    claims: list[GroundedClaim],
    chunk_by_id: dict[str, EvidenceChunk],
    target_offer_ids: frozenset[str],
) -> str:
    if not query:
        return ""

    resolved_targets = target_offer_ids or offer_ids_for_query(query)
    if resolved_targets:
        for claim in claims:
            chunk = chunk_by_id[claim.chunk_id]
            if chunk.offer_id not in resolved_targets:
                return (
                    "claim cites offer "
                    f"{chunk.offer_id or '(none)'} outside the requested offer boundary"
                )
            if _UNSAFE_COMPARISON_EVIDENCE_RE.search(claim.quote):
                return "claim cites competitor comparison rather than offer evidence"

    fields = requested_fact_fields(query)
    if mixed_preview_fact_request(query):
        return (
            "mixed preview and paid-course facts lack separate target-qualified "
            "evidence scopes"
        )
    for claim in claims:
        chunk = chunk_by_id[claim.chunk_id]
        if fields and not any(
            chunk.offer_id in evidence_offer_ids_for_field(query, fact_field)
            and evidence_span_supports_field(
                claim.quote,
                field=fact_field,
                offer_id=chunk.offer_id,
                query=query,
            )
            for fact_field in fields
        ):
            return "claim lacks target-qualified evidence for the requested facts"
    for fact_field in fields:
        if not any(
            chunk_by_id[claim.chunk_id].offer_id
            in evidence_offer_ids_for_field(query, fact_field)
            and evidence_span_supports_field(
                claim.quote,
                field=fact_field,
                offer_id=chunk_by_id[claim.chunk_id].offer_id,
                query=query,
            )
            for claim in claims
        ):
            return f"answer lacks target-qualified {fact_field} evidence"

    normalized_query = _normalize_text(query).casefold()
    combined_quotes = " ".join(_normalize_text(claim.quote) for claim in claims)
    normalized_quotes = combined_quotes.casefold()
    if (
        monthly_plan_intent(normalized_query)
        and fields & {"refund", "guarantee"}
        and not (
            "monthly" in normalized_quotes
            and "yearly" in normalized_quotes
            and "money-back" in normalized_quotes
        )
    ):
        return "monthly guarantee answer must include the qualified yearly policy"

    starter_queries = {
        _normalize_text(starter).casefold() for starter in forced_prompts()
    }
    specific_terms = (
        frozenset()
        if normalized_query in starter_queries
        else _specific_query_terms(query, resolved_targets)
    )
    if specific_terms and any(
        chunk_by_id[claim.chunk_id].kind == SYLLABUS_KIND for claim in claims
    ):
        specific_terms = specific_terms - _COVERAGE_QUERY_TERMS
    if specific_terms:
        evidence_terms = {
            item.casefold() for item in _TOKEN_RE.findall(combined_quotes)
        }
        matched = sum(
            _term_is_present(term, evidence_terms) for term in specific_terms
        )
        # Require at least two thirds of the visitor's non-generic qualifiers.
        # Corrections involving a false number remain possible because proposed
        # numbers and number words are deliberately excluded above.
        if matched * 3 < len(specific_terms) * 2:
            return "answer does not address enough of the requested qualifiers"
    return ""


_CONVERSATIONAL_LIMITS = {"reply": 280, "follow_up": 200}


def _conversational_text(value: Any, key: str, *, question: bool) -> tuple[str, str]:
    """Check the model's own-words reply or follow-up question.

    These carry no citations, so they may not hold any fact the validator
    could otherwise check: no URL, price, percentage, number or number word.
    """

    if value is None:
        return "", ""
    if not isinstance(value, str):
        return "", f"{key} must be a string"
    text = _normalize_text(value)
    if not text:
        return "", ""
    if len(text) > _CONVERSATIONAL_LIMITS[key]:
        return "", f"{key} is too long"
    facts = _critical_facts(re.sub(r"\b10[- ]Hour LLM Fundamentals\b", "LLM Fundamentals", text, flags=re.IGNORECASE))
    # "one" is everyday speech here ("the one that fits"), not a count claim.
    facts["number words"] -= {"one"}
    if any(facts.values()):
        return "", f"{key} may not contain URLs, prices, percentages or numbers"
    if question and not text.endswith("?"):
        return "", "follow_up must be a question"
    if question and text.count("?") > 1:
        return "", "follow_up must be one question"
    return text, ""


def _compose_answer(reply: str, claims: list[GroundedClaim], follow_up: str) -> str:
    parts = [reply] if reply else []
    if claims:
        parts.append(" ".join(claim.text for claim in claims))
    if follow_up:
        parts.append(follow_up)
    return "\n\n".join(parts)


def validate_grounded_result(
    raw_result: LLMResult | str,
    selected_pages: list[dict[str, Any]],
    *,
    query: str = "",
    target_offer_ids: frozenset[str] | None = None,
) -> GroundingResult:
    """Strictly validate provider JSON and return only evidence-backed text.

    Any malformed schema, bad citation, unsafe evidence span, or non-verbatim
    claim produces ``validation_failure`` with an empty ``answer``. Raw model
    text is never copied into the safe result.
    """

    raw = raw_result if isinstance(raw_result, LLMResult) else LLMResult(raw_result)
    try:
        payload = json.loads(
            raw.answer,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        return _validation_failure(raw, f"malformed JSON: {exc}")

    if (
        not isinstance(payload, dict)
        or not {"status", "claims"} <= set(payload)
        or not set(payload) <= {"status", "claims", "reply", "follow_up"}
    ):
        return _validation_failure(
            raw, "root must contain status and claims, optionally reply and follow_up"
        )
    status = payload["status"]
    claims_payload = payload["claims"]
    if status not in {"answered", "not_found", "clarify"}:
        return _validation_failure(raw, "status must be answered, clarify or not_found")
    reply, reply_error = _conversational_text(payload.get("reply"), "reply", question=False)
    if reply_error:
        return _validation_failure(raw, reply_error)
    follow_up, follow_error = _conversational_text(
        payload.get("follow_up"), "follow_up", question=True
    )
    if follow_error:
        return _validation_failure(raw, follow_error)
    if not isinstance(claims_payload, list):
        return _validation_failure(raw, "claims must be an array")
    if len(claims_payload) > 6:
        return _validation_failure(raw, "claims must contain at most 6 items")

    if status == "clarify":
        if claims_payload:
            return _validation_failure(raw, "clarify must contain no claims")
        if not follow_up:
            return _validation_failure(raw, "clarify needs a follow_up question")
        return GroundingResult(
            valid=True,
            status="clarify",
            answer=_compose_answer(reply, [], follow_up),
            usage=raw.usage,
            latency_ms=raw.latency_ms,
        )
    if status == "not_found":
        if claims_payload:
            return _validation_failure(raw, "not_found must contain no claims")
        return GroundingResult(
            valid=True,
            status="not_found",
            usage=raw.usage,
            latency_ms=raw.latency_ms,
        )
    if not claims_payload:
        return _validation_failure(raw, "answered must contain at least one claim")

    chunks = evidence_chunks(selected_pages)
    chunk_by_id = {chunk.chunk_id: chunk for chunk in chunks}
    claims: list[GroundedClaim] = []
    for index, item in enumerate(claims_payload):
        if not isinstance(item, dict) or set(item) != {"text", "chunk_id", "quote"}:
            return _validation_failure(
                raw,
                f"claim {index + 1} must contain exactly text, chunk_id, and quote",
            )
        if not all(isinstance(item[key], str) for key in item):
            return _validation_failure(raw, f"claim {index + 1} fields must be strings")
        claim = GroundedClaim(
            text=item["text"].strip(),
            chunk_id=item["chunk_id"].strip(),
            quote=item["quote"].strip(),
        )
        reference_error = _validate_claim_reference(claim, chunk_by_id)
        if reference_error:
            return _validation_failure(raw, f"claim {index + 1}: {reference_error}")
        text_error = _validate_claim_text(claim)
        if text_error:
            return _validation_failure(raw, f"claim {index + 1}: {text_error}")
        safe_text = _normalize_text(claim.quote)
        if not re.search(r"[.!?][\"')\]]*$", safe_text):
            safe_text = f"{safe_text}."
        claim = replace(claim, text=safe_text)
        claims.append(claim)

    query_error = _validate_query_grounding(
        query,
        claims,
        chunk_by_id,
        target_offer_ids or frozenset(),
    )
    if query_error:
        return _validation_failure(raw, query_error)

    cited_chunks: list[EvidenceChunk] = []
    cited_ids: set[str] = set()
    for claim in claims:
        if claim.chunk_id not in cited_ids:
            cited_chunks.append(chunk_by_id[claim.chunk_id])
            cited_ids.add(claim.chunk_id)

    return GroundingResult(
        valid=True,
        status="answered",
        answer=_compose_answer(reply, claims, follow_up),
        claims=tuple(claims),
        cited_chunks=tuple(cited_chunks),
        usage=raw.usage,
        latency_ms=raw.latency_ms,
    )


_WHICH_COURSE_RE = re.compile(
    r"\b(?:which|what)\s+(?:of\s+(?:your|the)\s+)?(?:course|courses|class|classes|program|programs|one)\b"
)
_WHICH_COURSE_STOP = frozenset(
    {"which", "what", "course", "courses", "class", "classes", "program", "programs",
     "one", "of", "your", "the", "a", "an", "do", "does", "is", "are", "should",
     "i", "me", "take", "you", "has", "have", "there", "in", "on", "for", "to",
     "and", "or", "best", "towards", "most", "more"}
)


def extract_which_course_covers(
    query: str,
    selected_pages: list[dict[str, Any]],
) -> GroundingResult | None:
    """Answer "which course covers/teaches X?" from the course syllabi.

    Live, the model often returned not_found for a singular "which course"
    question when several courses match. The syllabus already holds one
    "<Course> covers X ..." span per course, so quote the first matching span of
    each course (at most 4) and send them through the same validator. Returns
    None when the question is not of this shape or no syllabus span matches,
    so the model path still runs.
    """

    lowered = _normalize_text(query).casefold()
    if not _WHICH_COURSE_RE.search(lowered):
        return None
    terms = [
        word
        for word in re.findall(r"[a-z0-9][a-z0-9+.#-]*", lowered)
        if word not in _WHICH_COURSE_STOP and word not in _COVERAGE_QUERY_TERMS
    ]
    terms = [word.rstrip(".?") for word in terms if word.rstrip(".?")]
    if not terms:
        return None

    evidence: list[tuple[EvidenceChunk, EvidenceSpan]] = []
    seen_offers: set[str] = set()
    for chunk in evidence_chunks(selected_pages):
        if chunk.kind != SYLLABUS_KIND or chunk.offer_id in seen_offers:
            continue
        for span in chunk.evidence_spans:
            text = span.text.casefold()
            if " covers " not in text:
                continue
            # Only the topic named right after "covers" counts, not a lesson
            # title later in the sentence ("covers RAG in the lesson ... Fine-tuning?").
            topic = re.split(r" in the | as described|, as |\.$", text.split(" covers ", 1)[1])[0]
            if all(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", topic) for t in terms):
                evidence.append((chunk, span))
                seen_offers.add(chunk.offer_id)
                break
        if len(evidence) == 4:
            break
    if not evidence:
        return None

    raw = json.dumps(
        {
            "status": "answered",
            "claims": [
                {"text": span.text, "chunk_id": chunk.chunk_id, "quote": span.text}
                for chunk, span in evidence
            ],
        },
        ensure_ascii=False,
    )
    result = validate_grounded_result(
        LLMResult(raw, usage={"provider": "deterministic_extraction"}),
        selected_pages,
        query=query,
    )
    return result if result.is_answered else None


def extract_enterprise_software_to_ai_engineer(
    query: str,
    selected_pages: list[dict[str, Any]],
) -> GroundingResult | None:
    """Extract the explicit enterprise developer-conversion capability.

    This narrow organizational route avoids relying on provider wording for a
    yes/no capability that the public enterprise page states directly. Missing
    or changed source spans still fail closed.
    """

    lowered = _normalize_text(query).casefold()
    if not (
        "software developers" in lowered
        and "ai engineer" in lowered
        and re.search(r"\b(?:train|convert|turn|upskill)\w*\b|\bbecome\b", lowered)
    ):
        return None

    chunks = [
        chunk
        for chunk in evidence_chunks(selected_pages)
        if "/enterprise/software-developer-to-ai-engineer" in chunk.url
    ]

    def find_span(*phrases: str) -> tuple[EvidenceChunk, EvidenceSpan] | None:
        for chunk in chunks:
            for span in chunk.evidence_spans:
                span_lower = span.text.casefold()
                if all(phrase in span_lower for phrase in phrases):
                    return chunk, span
        return None

    audience = find_span("every software developer", "no ai background needed")
    outcome = find_span("to design", "production llm systems")
    if audience is None or outcome is None:
        return GroundingResult(valid=True, status="not_found")

    raw = json.dumps(
        {
            "status": "answered",
            "claims": [
                {
                    "text": span.text,
                    "chunk_id": chunk.chunk_id,
                    "quote": span.text,
                }
                for chunk, span in (audience, outcome)
            ],
        },
        ensure_ascii=False,
    )
    result = validate_grounded_result(
        LLMResult(raw, usage={"provider": "deterministic_extraction"}),
        selected_pages,
    )
    return (
        result if result.valid else GroundingResult(valid=True, status="not_found")
    )


def extract_mentorship_course_access(
    query: str,
    selected_pages: list[dict[str, Any]],
    *,
    target_offer_ids: frozenset[str] | None = None,
) -> GroundingResult | None:
    """Extract high-risk mentorship entitlements and policies without generation."""

    lowered = query.casefold()
    if "mentor" not in lowered:
        return None

    chunks = evidence_chunks(selected_pages)

    def find_span(*phrases: str) -> tuple[EvidenceChunk, EvidenceSpan] | None:
        for chunk in chunks:
            if chunk.offer_id != "mentorship":
                continue
            for span in chunk.evidence_spans:
                span_lower = span.text.casefold()
                if all(phrase in span_lower for phrase in phrases):
                    return chunk, span
        return None

    def validated_extraction(
        evidence: list[tuple[EvidenceChunk, EvidenceSpan]],
    ) -> GroundingResult:
        if not evidence:
            return GroundingResult(valid=True, status="not_found")
        raw = json.dumps(
            {
                "status": "answered",
                "claims": [
                    {
                        "text": span.text,
                        "chunk_id": chunk.chunk_id,
                        "quote": span.text,
                    }
                    for chunk, span in evidence
                ],
            },
            ensure_ascii=False,
        )
        result = validate_grounded_result(
            LLMResult(raw, usage={"provider": "deterministic_extraction"}),
            selected_pages,
            target_offer_ids=target_offer_ids,
        )
        return (
            result
            if result.valid
            else GroundingResult(valid=True, status="not_found")
        )

    course_access_intent = any(
        term in lowered
        for term in (
            "course",
            "courses",
            "llm fundamentals",
            "ai engineering fundamentals",
            "full stack",
            "agent engineering",
            "master ai for work",
        )
    ) and any(
        term in lowered
        for term in (
            "include",
            "included",
            "access",
            "choice",
            "choose",
            "discount",
            "% off",
            "free",
            "2",
            "two",
        )
    )
    cancellation_intent = bool(
        re.search(r"\bcancel|\bcancell|\bafter\b", lowered)
        and any(term in lowered for term in ("course", "access", "lifetime", "keep"))
    )
    if cancellation_intent:
        active = find_span("course access is active while")
        active = active or find_span("while your mentorship is active", "course")
        upgrade = find_span("if you cancel", "lifetime access") or find_span(
            "if you cancel", "keep access for life"
        )
        if active is None or upgrade is None:
            return GroundingResult(valid=True, status="not_found")
        return validated_extraction([active, upgrade])

    guarantee_intent = any(
        term in lowered for term in ("refund", "money-back", "money back", "guarantee")
    )
    if guarantee_intent:
        yearly = find_span("yearly plan", "money-back guarantee")
        if yearly is None:
            yearly = find_span("money-back on yearly")
        if monthly_plan_intent(lowered):
            monthly = find_span("monthly mentorship", "cancelled")
            if monthly is None or yearly is None:
                return GroundingResult(valid=True, status="not_found")
            return validated_extraction([monthly, yearly])
        if yearly is None:
            return GroundingResult(valid=True, status="not_found")
        return validated_extraction([yearly])

    if not course_access_intent:
        return None

    included: tuple[EvidenceChunk, EvidenceSpan] | None = None
    discounted: tuple[EvidenceChunk, EvidenceSpan] | None = None
    alpha: tuple[EvidenceChunk, EvidenceSpan] | None = None
    for chunk in chunks:
        if "/academy/mentorship" not in chunk.url:
            continue
        for span in chunk.evidence_spans:
            span_lower = span.text.casefold()
            if (
                included is None
                and any(name in span_lower for name in ("llm fundamentals", "ai engineering fundamentals"))
                and re.search(r"\bincluded\b", span_lower)
            ):
                included = (chunk, span)
            if (
                discounted is None
                and any(
                    name in span_lower
                    for name in (
                        "full stack ai engineering",
                        "agent engineering",
                        "master ai for work",
                    )
                )
                and re.search(r"\b\d+(?:[–-]\d+)?%\s+off\b", span_lower)
            ):
                discounted = (chunk, span)
            if (
                alpha is None
                and "new courses" in span_lower
                and "alpha access" in span_lower
                and "% off" in span_lower
            ):
                alpha = (chunk, span)

    if any(term in lowered for term in ("new course", "new courses", "alpha")):
        return (
            validated_extraction([alpha])
            if alpha is not None
            else GroundingResult(valid=True, status="not_found")
        )

    wants_discount = any(
        term in lowered for term in ("discount", "% off", "off full", "off agent")
    ) or bool(re.search(r"\b\d+(?:[.-]\d+)?%", lowered))
    wants_comparison = any(
        term in lowered
        for term in (
            "courses",
            "choice",
            "choose",
            "2",
            "two",
            "full stack",
            "agent engineering",
            "master ai for work",
        )
    )
    if wants_discount and discounted is None:
        return GroundingResult(valid=True, status="not_found")
    if not wants_discount and included is None:
        return GroundingResult(valid=True, status="not_found")

    evidence: list[tuple[EvidenceChunk, EvidenceSpan]] = []
    if included is not None and (not wants_discount or wants_comparison):
        evidence.append(included)
    if discounted is not None and (wants_discount or wants_comparison):
        evidence.append(discounted)
    return validated_extraction(evidence)


def generate_grounded_answer(
    prompt: str,
    selected_pages: list[dict[str, Any]],
    *,
    query: str = "",
    target_offer_ids: frozenset[str] | None = None,
) -> GroundingResult:
    """Generate and cross the fail-closed grounding boundary.

    A provider response that fails deterministic validation gets one bounded
    retry asking for fewer, exact extractive claims. Both attempts cross the
    same validator; raw provider text is never returned.
    """

    first = validate_grounded_result(
        generate_answer(prompt),
        selected_pages,
        query=query,
        target_offer_ids=target_offer_ids,
    )
    if first.status != "validation_failure" or not selected_pages:
        return first

    retry_prompt = (
        f"{prompt}\n\n"
        "<NON_EVIDENCE_RETRY_INSTRUCTION>\n"
        "Your previous response could not pass the deterministic grounding "
        f"validator ({first.validation_error}). If the issue was the conversational "
        "lead-in, omit it and keep the supported claims. Return not_found, clarify with a follow_up question and "
        "no claims, or select fewer claims that each copy "
        "one complete directly relevant ALLOWED_EVIDENCE_SPAN exactly. A "
        "single valid claim is better than adding an uncertain claim.\n"
        "</NON_EVIDENCE_RETRY_INSTRUCTION>"
    )
    return validate_grounded_result(
        generate_answer(retry_prompt),
        selected_pages,
        query=query,
        target_offer_ids=target_offer_ids,
    )
