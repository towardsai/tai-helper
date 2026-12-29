import time
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from tai_helper import api
from tai_helper.academy_guidance import guidance_answer
from tai_helper.business_advice import business_answer
from tai_helper.holiday_offer import holiday_answer
from tai_helper.rate_limiter import FixedWindowRateLimiter, RateLimit

ORIGIN = {"Origin": "https://towardsai.com"}
MENTOR = "https://towardsai.com/academy/mentorship/"
HOLIDAY = "https://towardsai.com/academy/holiday/"
FIRST = "I want to find mentors."
FOUNDER = "I run a small company, do not code yet, and want to deploy AI systems for clients and hire forward-deployed engineers."


def post(client, query, history, visitor="founder", origin=None, url=MENTOR):
    return client.post(
        "/api/helper/chat",
        json={
            "query": query, "selectedPrompt": FIRST, "visitorId": visitor,
            "history": history, "context": {"url": url, "signedIn": False},
        },
        headers=origin or ORIGIN,
    )


def install_limits(monkeypatch):
    monkeypatch.setattr(api, "visitor_limiter", FixedWindowRateLimiter((RateLimit("per_minute", 8, 60), RateLimit("per_day", 20, 86400))))
    monkeypatch.setattr(api, "ip_limiter", FixedWindowRateLimiter((RateLimit("ip_per_minute", 24, 60), RateLimit("ip_per_day", 80, 86400))))
    monkeypatch.setattr(api, "global_limiter", FixedWindowRateLimiter((RateLimit("global_per_minute", 120, 60),)))


def forbid_model(*args, **kwargs):
    raise AssertionError("explicit verified advice should not need paid/model calls")


def test_five_turn_founder_conversation_is_useful_and_not_limited(monkeypatch):
    install_limits(monkeypatch)
    monkeypatch.setattr(api.llm, "generate_grounded_answer", forbid_model)
    monkeypatch.setattr("tai_helper.academy_guidance._refresh", lambda: None)
    client = TestClient(api.app)
    history = [{"role": "user", "content": FIRST}]
    turns = [
        (FOUNDER, ["Master AI for Work", "Beginner Python", "enterprise enablement", "Mentorship"]),
        ("Is the mentorship suitable for me?", ["two live group Q&As", "architecture and deployment"]),
        ("How do I hire an FDE?", ["scoping, integration, evaluation and rollout", "no hiring or placement guarantee"]),
        ("??", ["Sorry", "actual goal", "Beginner Python"]),
        ("What about the holiday bundle?", ["$15", "$899", "all 5 courses", "continues at $899 a year"]),
    ]
    answers = []
    for query, facts in turns:
        reply = post(client, query, history)
        assert reply.status_code == 200, reply.text
        body = reply.json()
        assert body["status"] == "answered", body
        for fact in facts:
            assert fact in body["answer"], fact
        assert body["answer"] not in answers
        assert body["sources"]
        answers.append(body["answer"])
        history.extend([{"role": "user", "content": query}, {"role": "assistant", "content": body["answer"]}])
    # No claim to staffing, no promised personalized calls, and no unauthorised send.
    assert "guarantee" in answers[2]


def test_shared_ip_fairness_visitor_daily_and_global_caps(monkeypatch):
    install_limits(monkeypatch)
    monkeypatch.setattr(api.llm, "generate_grounded_answer", forbid_model)
    monkeypatch.setattr(api, "guidance_answer", lambda *a, **k: None)
    client = TestClient(api.app)
    history = [{"role": "user", "content": FIRST}]
    # Two people at the same address each get a normal conversation.
    for who in ("visitor-one", "visitor-two"):
        for _ in range(8):
            assert post(client, FOUNDER, history, visitor=who).status_code == 200
        blocked = post(client, FOUNDER, history, visitor=who)
        assert blocked.status_code == 429
        assert blocked.json()["detail"].endswith("per_minute")
        assert 1 <= int(blocked.headers["retry-after"]) <= 61
        assert "retry-after" in blocked.headers["access-control-expose-headers"].lower()
    # Denied visitor attempts consume no shared aggregate capacity.
    for _ in range(6):
        assert post(client, FOUNDER, history, visitor="visitor-one").status_code == 429
    for _ in range(8):
        assert post(client, FOUNDER, history, visitor="visitor-three").status_code == 200
    ip_limited = post(client, FOUNDER, history, visitor="visitor-four")
    assert ip_limited.status_code == 429 and ip_limited.json()["detail"].endswith("ip_per_minute")
    # Move the simulated clock forward without waiting or hitting real APIs.
    monkeypatch.setattr(api, "visitor_limiter", FixedWindowRateLimiter((RateLimit("per_minute", 8, 60), RateLimit("per_day", 20, 86400))))
    monkeypatch.setattr(api, "ip_limiter", FixedWindowRateLimiter((RateLimit("ip_per_minute", 24, 60), RateLimit("ip_per_day", 80, 86400))))
    base = time.time()
    clock = [base]
    monkeypatch.setattr("tai_helper.rate_limiter.time.time", lambda: clock[0])
    for i in range(20):
        clock[0] = base + 61 * i
        assert post(client, FOUNDER, history, visitor="daily").status_code == 200
    blocked = post(client, FOUNDER, history, visitor="daily")
    assert blocked.status_code == 429 and blocked.json()["detail"].endswith("per_day")
    monkeypatch.setattr(api, "global_limiter", FixedWindowRateLimiter((RateLimit("global_per_minute", 1, 60),)))
    assert post(client, FOUNDER, history, visitor="global-first").status_code == 200
    blocked = post(client, FOUNDER, history, visitor="global-second")
    assert blocked.status_code == 429 and blocked.json()["detail"].endswith("global_per_minute")


def test_specific_questions_and_course_tutor_not_overridden():
    history = [FOUNDER]
    assert business_answer("How much is mentorship?", history) is None
    assert business_answer("Does Full Stack teach RAG?", history) is None
    assert business_answer("Who won the World Cup?", history) is None
    assert business_answer("I want to find mentors.", []) is None
    assert business_answer("I am a software engineer interested in course comparisons.", []) is None


def test_holiday_uses_current_scoped_offer_and_expiry(monkeypatch):
    monkeypatch.setattr("tai_helper.academy_guidance._refresh", lambda: None)
    assert guidance_answer("What is the holiday sale?") is None
    answer, sources = holiday_answer("How much is the holiday bundle?", HOLIDAY)
    assert all(x in answer for x in ("$15", "$899", "all 5 courses", "Courses we release later are not included", "30 days"))
    assert sources[0]["url"] == HOLIDAY
    compare, sources = holiday_answer("What is the difference between regular mentorship and the holiday bundle?", MENTOR)
    assert "remaining $100" in compare and "$99" in compare and len(sources) == 2
    upgrade, _ = holiday_answer("Can I upgrade the holiday bundle from $15?", HOLIDAY)
    assert "$884" in upgrade and "Eastern Time" in upgrade
    assert holiday_answer("How much is regular mentorship?", MENTOR) is None
    assert holiday_answer("How much is regular mentorship?", HOLIDAY) is None
    price_context, _ = holiday_answer("Is the $15 AI Engineering Fundamentals refundable?", HOLIDAY + "?utm_source=test")
    assert "has no refund" in price_context and "except where your law" in price_context
    inclusion_context, _ = holiday_answer("Does mentorship include every course?", HOLIDAY)
    assert "all 5 courses in the Academy today, for life" in inclusion_context
    assert holiday_answer("What is the Full Stack course price?", HOLIDAY) is None
    cancel_context, _ = holiday_answer("If I cancel the $899 mentorship, do I keep all courses?", HOLIDAY)
    assert "Your courses stay yours for life" in cancel_context and "before it renews" in cancel_context
    assert holiday_answer("Does regular mentorship include every course?", MENTOR) is None
    expired, _ = holiday_answer("Holiday bundle price?", HOLIDAY, instant=datetime(2027, 1, 11, 5, tzinfo=UTC))
    assert "deadline has passed" in expired and "$899" not in expired


AGENT = "https://towardsai.com/academy/agent-engineering/"
AGENT_HOLIDAY_QUESTION = (
    "My training allowance expires December 31. Is Agent Engineering part "
    "of this year's holiday offer, or is the old $349 bundle still available?"
)


def test_named_agent_purchase_leads_with_verified_full_year_offer(monkeypatch):
    monkeypatch.setattr("tai_helper.academy_guidance._refresh", lambda: None)
    answer, sources = holiday_answer(
        AGENT_HOLIDAY_QUESTION, AGENT, instant=datetime(2026, 12, 29, tzinfo=UTC),
    )
    assert answer.startswith("**The current published $899 full-year offer includes Agent Engineering:**")
    assert answer.index("$899") < answer.index("$15")
    assert "all 5 courses in the Academy today, for life" in answer
    assert "AI Engineering Fundamentals" in answer
    assert "$349" not in answer
    assert [source["url"] for source in sources] == [HOLIDAY]

    # Exercise the real HTTP entry point without paid/model calls.
    install_limits(monkeypatch)
    monkeypatch.setattr(api.llm, "generate_grounded_answer", forbid_model)
    response = post(
        TestClient(api.app), AGENT_HOLIDAY_QUESTION,
        [{"role": "user", "content": FIRST}], url=AGENT,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered"
    assert body["answer"] == answer
    assert body["sources"][0]["url"] == HOLIDAY


def test_named_agent_campaign_requires_fresh_explicit_inventory(monkeypatch):
    from tai_helper import holiday_offer
    live_pages = holiday_offer.pages()
    # Exact FAQ remains, but the campaign no longer lists this course. Never
    # infer an inclusion from a stale/historical/non-campaign offer.
    monkeypatch.setattr(holiday_offer, "pages", lambda: [
        {**p, "chunks": [
            c for c in p.get("chunks", [])
            if c.get("heading") != "All 5 courses, for life"
        ]} if p.get("url") == HOLIDAY else p
        for p in live_pages
    ])
    result = holiday_answer(
        AGENT_HOLIDAY_QUESTION, AGENT, instant=datetime(2026, 12, 29, tzinfo=UTC),
    )
    assert result is not None
    assert "includes Agent Engineering" not in result[0]
    monkeypatch.setattr(holiday_offer, "pages", lambda: [])
    assert holiday_answer(
        AGENT_HOLIDAY_QUESTION, AGENT, instant=datetime(2026, 12, 29, tzinfo=UTC),
    ) is None


def test_named_agent_offer_does_not_escape_existing_scope_or_expiry():
    expired, _ = holiday_answer(
        AGENT_HOLIDAY_QUESTION, AGENT, instant=datetime(2027, 1, 11, 5, tzinfo=UTC),
    )
    assert "deadline has passed" in expired
    assert "$899" not in expired
    assert holiday_answer("Does Agent Engineering cover LangGraph?", AGENT) is None
    assert holiday_answer("What is the regular Agent Engineering price?", AGENT) is None
    assert holiday_answer("Is there a student discount on Agent Engineering holiday bundle?", AGENT) is None



def test_named_agent_offer_price_labels_follow_fresh_faq(monkeypatch):
    from tai_helper import holiday_offer
    original = holiday_offer._spans

    def changed_price(url):
        for line in original(url):
            yield line.replace("The full year, $899:", "The full year, $999:").replace(
                "The course, $15:", "The course, $25:",
            )

    monkeypatch.setattr(holiday_offer, "_spans", changed_price)
    answer, _ = holiday_answer(
        AGENT_HOLIDAY_QUESTION, AGENT, instant=datetime(2026, 12, 29, tzinfo=UTC),
    )
    assert answer.startswith("**The current published $999 full-year offer includes Agent Engineering:**")
    assert "**The $25 course is a separate offer:**" in answer
