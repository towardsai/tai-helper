"""Exact public FAQ answers for the dated holiday/New Year campaign."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from .catalog import offer_ids_for_query, pages

_HOLIDAY = "https://towardsai.com/academy/holiday/"
_MENTOR = "https://towardsai.com/academy/mentorship/"
# Published FAQ states Sunday Jan 10, 11:59 p.m. Eastern Time (New York).
_END = datetime(2027, 1, 11, 5, tzinfo=UTC)
_INTENT = re.compile(
    r"holiday|new year|price|cost|how much|\$|offer|sale|deal|bundle|"
    r"include|access|lifetime|refund|cancel|renew|guarantee|upgrade|"
    r"difference|compare|what do i get|which|what about|promotion",
    re.IGNORECASE,
)
_SPECIAL = re.compile(r"student discount|scholarship|personal discount|special discount|coupon code|black friday40", re.IGNORECASE)


def _source(url, title):
    return {"title": title, "url": url, "kind": "offer_faq"}


def _spans(url):
    for page in pages():
        if page.get("url") != url:
            continue
        for chunk in page.get("chunks", []):
            if url == _HOLIDAY and chunk.get("heading") != "Frequently asked questions":
                continue
            for span in chunk.get("evidence_spans", []):
                yield span["text"]


def holiday_answer(query, current_url, *, instant=None):
    named = offer_ids_for_query(query)
    holiday = "holiday-bundle" in named
    page = urlsplit(current_url)
    on_campaign = page.hostname in {"towardsai.com", "www.towardsai.com"} and page.path.rstrip("/") == "/academy/holiday"
    explicit_regular = bool(re.search(
        r"\b(?:regular|standard|individual|monthly|normal|ordinary|standalone)\b",
        query, re.IGNORECASE,
    ))
    # A question about the $15 course or mentorship ON the campaign page usually
    # means this offer. Named unrelated courses and explicitly regular offers
    # keep their own evidence boundaries.
    if not (holiday or (
        on_campaign and not explicit_regular and named <= {"llm-primer", "mentorship"}
    )):
        return None
    if not _INTENT.search(query) or _SPECIAL.search(query):
        return None
    # Never answer technical curriculum coverage with the commercial offer FAQ.
    if re.search(r"\b(?:teach|cover|syllabus|content of|lesson about|prerequisites?)\b", query, re.IGNORECASE):
        return None
    # The public site contains both live and expired animation states in its HTML.
    # This explicit cutoff avoids serving hidden pre-expiry text after the deadline.
    if (instant or datetime.now(UTC)).astimezone(UTC) >= _END:
        return (
            "The published holiday offer deadline has passed. Please check the current offer page for available options.",
            [_source(_HOLIDAY, "Current Academy offer page")],
        )
    lines = list(_spans(_HOLIDAY))
    # The exact FAQ sentences are evidence, not rewritten sales claims.
    def find(*phrases):
        return next((s for s in lines if all(p in s.casefold() for p in phrases)), "")
    course = find("the course, $", "ai engineering fundamentals")
    annual = find("the full year, $", "one year of mentorship", "all 5 courses")
    renewal = find("after your first year", "continues at")
    keep = find("your courses stay yours for life")
    cancel = find("you can cancel anytime before it renews")
    annual_refund = find("for the full year", "30 days", "money back")
    course_refund = find("has no refund", "except where your law")
    later = find("courses we release later are not included")
    if not all((course, annual, renewal, keep, cancel, annual_refund, course_refund, later)):
        # If the campaign source changes, abstain instead of using outdated copy.
        return None
    q = query.casefold()
    sources = [_source(_HOLIDAY, "Current holiday offer FAQ")]
    if "upgrade" in q:
        # The upgrade answer is a contiguous FAQ sentence in verified page text.
        # Its inline formatting splits the prose across evidence span boundaries.
        page = next((p for p in pages() if p.get("url") == _HOLIDAY), None)
        match = re.search(
            r"Contact us by Sunday, January 10, 11:59 p\.m\. Eastern Time \(New York\)\s*, and you pay only the difference: \$[\d,]+\. We set it up for you by email\.",
            str(page.get("text")) if page else "",
        )
        if match:
            return match.group(0), sources
        return None

    if re.search(r"\b(?:refund|guarantee)\b", q):
        rows = [annual_refund, course_refund]
    elif re.search(r"\b(?:renew\w*|cancel\w*)\b", q):
        rows = [annual, renewal + " " + cancel + " " + keep]
    else:
        # A visitor asking about a named course in the campaign needs the
        # applicable offer first, not a generic list with the $15 course first.
        # Verify Agent Engineering in the actual fresh campaign inventory
        # before naming it as an included product. A historic price mentioned
        # by the visitor is not evidence and must not become an offer claim.
        named_agent = bool(re.search(r"\bagent engineering\b", q))
        agent_purchase = bool(re.search(
            r"\b(?:buy|purchase|enrol\w*|enroll\w*|offer|bundle|include\w*|sale|"
            r"promotion|access|price|cost|how much|year.end)\b|\$", q,
        ))
        agent_in_campaign = named_agent and agent_purchase and any(
            re.search(r"\bAgent Engineering\s*·", span["text"])
            for page in pages() if page.get("url") == _HOLIDAY
            for chunk in page.get("chunks", [])
            if chunk.get("heading") == "All 5 courses, for life"
            for span in chunk.get("evidence_spans", [])
        )
        annual_price = re.match(r"The full year, (\$[\d,]+):", annual, re.IGNORECASE)
        course_price = re.match(r"The course, (\$[\d,]+):", course, re.IGNORECASE)
        if agent_in_campaign and annual_price and course_price:
            rows = [
                f"**The current published {annual_price.group(1)} full-year offer includes Agent Engineering:**",
                annual,
                f"**The {course_price.group(1)} course is a separate offer:**",
                course,
                renewal + " " + cancel + " " + keep,
            ]
        else:
            rows = [
                "**Two current offers:**",
                course,
                annual,
                later,
                renewal + " " + cancel + " " + keep,
                annual_refund + " " + course_refund,
            ]
    if "mentorship" in named and re.search(r"compare|difference|versus|\bvs\.?\b|between", q):
        mentoring = list(_spans(_MENTOR))
        regular_price = next((s for s in mentoring if "yearly $" in s.casefold() and "monthly $" in s.casefold()), "")
        active = next((s for s in mentoring if "while your mentorship is active" in s.casefold() and "fundamentals" in s.casefold()), "")
        upgrade = next((s for s in mentoring if "if you cancel" in s.casefold() and "remaining $100" in s.casefold()), "")
        if not regular_price or not active or not upgrade:
            return None
        rows.extend(("**Regular individual mentorship:**", regular_price, active + " " + upgrade))
        sources.append(_source(_MENTOR, "Regular mentorship terms"))
    return "\n\n".join(rows), sources
