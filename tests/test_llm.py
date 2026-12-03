from __future__ import annotations

from typing import Any

from tai_helper import llm
from tai_helper.settings import Settings


class FakeOpenRouterResponse:
    def __init__(self, status_code: int, payload: dict[str, Any], text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> dict[str, Any]:
        return self._payload


class FakeUsageMetadata:
    prompt_token_count = 5
    candidates_token_count = 7
    total_token_count = 12


class FakeGeminiResponse:
    text = "Gemini fallback answer"
    usage_metadata = FakeUsageMetadata()


class FakeGeminiModels:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs) -> FakeGeminiResponse:
        self.calls.append(kwargs)
        return FakeGeminiResponse()


class FakeGeminiClient:
    models = FakeGeminiModels()

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key


def test_prompt_requires_direct_support_for_exact_offer_claims() -> None:
    prompt = llm.build_prompt(
        query="How many courses are included in mentorship?",
        selected_prompt="I want to find mentors",
        current_url="https://towardsai.com/academy/mentorship/",
        page_title="Towards AI Mentorship",
        history=[],
        selected_pages=[
            {
                "title": "Towards AI Mentorship",
                "kind": "mentorship",
                "url": "https://towardsai.com/academy/mentorship/",
                "headings": ["The curriculum comes with the team"],
                "text": (
                    "Towards AI Mentorship includes one course: the 10-Hour LLM "
                    "Fundamentals video course from day one."
                ),
            }
        ],
    )

    instruction = llm.SYSTEM_INSTRUCTION.lower()
    assert "only authority for factual claims" in instruction
    assert "number or names of included products or courses" in instruction
    assert "do not guess" in instruction
    assert "every factual claim must be directly supported" in prompt.lower()
    assert "cannot confirm it" in prompt.lower()
    assert "includes one course" in prompt


def test_prompt_corrects_unsupported_alternatives_with_supported_table_facts() -> None:
    prompt = llm.build_prompt(
        query=(
            "Does the mentorship include two courses of our choice, or only the "
            "LLM Fundamentals course?"
        ),
        selected_prompt="I want to find mentors",
        current_url="https://towardsai.com/academy/mentorship/",
        page_title="Towards AI Mentorship",
        history=[],
        selected_pages=[
            {
                "chunk_id": "mentorship-curriculum-table",
                "title": "Towards AI Mentorship",
                "kind": "mentorship",
                "url": "https://towardsai.com/academy/mentorship/",
                "headings": ["The curriculum comes with the team"],
                "text": (
                    "10-Hour LLM Fundamentals video course $199 Included from "
                    "day one Full Stack AI Engineering · Agent Engineering · "
                    "Master AI for Work $349–499 each 25% off, always"
                ),
            }
        ],
    )

    instruction = llm.SYSTEM_INSTRUCTION.lower()
    assert "unsupported premise or alternative" in instruction
    assert "do not return" in instruction
    assert "merely because the visitor's proposed premise is unsupported" in instruction
    assert 'never infer a total, use "only"' in instruction
    prompt_lower = prompt.lower()
    assert "correction rule" in prompt_lower
    assert (
        "return answered with those facts as separate extractive claims" in prompt_lower
    )
    assert "one table row says an item is included" in prompt_lower
    assert 'do not infer a total or say "only"' in prompt_lower
    assert "do not repeat or deny the visitor's unsupported premise" in prompt_lower
    assert 'never write "not included"' in prompt_lower
    assert (
        "unless those literal words occur in that claim's exact quote" in prompt_lower
    )


def test_generate_answer_uses_openrouter_primary(monkeypatch) -> None:
    request_calls = []
    monkeypatch.setattr(
        llm,
        "settings",
        Settings(primary_provider="openrouter", primary_api_key="openrouter-key", gemini_api_key="gemini-key"),
    )

    def fake_post(*args, **kwargs):
        request_calls.append({"args": args, **kwargs})
        return FakeOpenRouterResponse(
            200,
            {
                "choices": [{"message": {"content": "Primary answer"}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 8,
                    "total_tokens": 18,
                },
            },
        )

    monkeypatch.setattr(llm.requests, "post", fake_post)

    result = llm.generate_answer("Visitor prompt")

    assert result.answer == "Primary answer"
    assert result.usage["provider"] == "openrouter"
    assert result.usage["model"] == "deepseek/deepseek-v4-flash"
    assert result.usage["total_tokens"] == 18
    assert request_calls[0]["args"] == (
        "https://openrouter.ai/api/v1/chat/completions",
    )
    assert request_calls[0]["headers"] == {
        "Authorization": "Bearer openrouter-key",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://towardsai.com",
        "X-Title": "Towards AI Helper",
    }
    assert request_calls[0]["json"]["model"] == "deepseek/deepseek-v4-flash"
    assert request_calls[0]["json"]["reasoning"] == {"enabled": False}
    assert "thinking" not in request_calls[0]["json"]
    assert request_calls[0]["json"]["messages"][0]["role"] == "system"
    assert request_calls[0]["json"]["messages"][1] == {
        "role": "user",
        "content": "Visitor prompt",
    }


def test_generate_answer_falls_back_to_gemini_when_primary_fails(
    monkeypatch,
) -> None:
    FakeGeminiClient.models = FakeGeminiModels()
    monkeypatch.setattr(
        llm,
        "settings",
        Settings(primary_provider="openrouter", primary_api_key="openrouter-key", gemini_api_key="gemini-key"),
    )
    monkeypatch.setattr(
        llm.requests,
        "post",
        lambda *_args, **_kwargs: FakeOpenRouterResponse(
            503, {}, "temporarily unavailable"
        ),
    )
    monkeypatch.setattr(llm.genai, "Client", FakeGeminiClient)

    result = llm.generate_answer("Visitor prompt")

    assert result.answer == "Gemini fallback answer"
    assert result.usage["provider"] == "google_genai"
    assert result.usage["model"] == "gemini-3.7-flash"
    assert result.usage["fallback_from"] == "openrouter"
    assert FakeGeminiClient.models.calls[0]["model"] == "gemini-3.7-flash"


def test_gemini_fallback_disables_thinking_so_it_can_actually_answer(
    monkeypatch,
) -> None:
    """Gemini 2.5 counts thinking tokens against max_output_tokens.

    With thinking left on, an 8k-token grounding prompt spent almost the whole
    420-token budget reasoning and emitted a truncated fragment, so every
    fallback answer failed validation. The fallback looked healthy while
    answering nothing, and only surfaced once the primary ran out of credit.
    """

    FakeGeminiClient.models = FakeGeminiModels()
    monkeypatch.setattr(
        llm,
        "settings",
        Settings(primary_provider="openrouter", primary_api_key="openrouter-key", gemini_api_key="gemini-key"),
    )
    monkeypatch.setattr(
        llm.requests,
        "post",
        lambda *_args, **_kwargs: FakeOpenRouterResponse(402, {}, "Insufficient Balance"),
    )
    monkeypatch.setattr(llm.genai, "Client", FakeGeminiClient)

    llm.generate_answer("Visitor prompt")

    config = FakeGeminiClient.models.calls[0]["config"]
    assert config["thinking_config"] == {"thinking_budget": 0}
    assert config["max_output_tokens"] == 420


def test_openrouter_style_disables_reasoning_with_openrouter_parameter(
    monkeypatch,
) -> None:
    """Each gateway ignores the other's reasoning switch without erroring.

    OpenRouter accepts DeepSeek's ``thinking`` field with HTTP 200 and simply
    does not apply it, so reasoning stays on and its tokens are billed against
    max_tokens. The JSON answer then comes back truncated and fails grounding
    validation, exactly as it did on the Gemini fallback.
    """

    captured: dict[str, object] = {}

    def fake_post(_url, **kwargs):
        captured.update(kwargs["json"])
        captured["headers"] = kwargs["headers"]
        return FakeOpenRouterResponse(
            200, {"choices": [{"message": {"content": "{}"}}]}, ""
        )

    monkeypatch.setattr(
        llm,
        "settings",
        Settings(
            primary_api_key="openrouter-key",
            primary_model_name="deepseek/deepseek-v4-flash",
        ),
    )
    monkeypatch.setattr(llm.requests, "post", fake_post)

    llm.generate_answer("Visitor prompt")

    assert captured["reasoning"] == {"enabled": False}
    assert "thinking" not in captured
    assert captured["model"] == "deepseek/deepseek-v4-flash"


def test_openrouter_request_pins_provider_routing(monkeypatch) -> None:
    """One OpenRouter model id is served by many independent hosts.

    They are not interchangeable for extractive grounding: on identical prompts
    one host answered 3/3 while another answered 0/3, and the host the default
    routing kept selecting returned not_found every time. require_parameters
    also drops hosts that would ignore response_format and reply with prose.
    """

    captured: dict[str, object] = {}

    def fake_post(_url, **kwargs):
        captured.update(kwargs["json"])
        return FakeOpenRouterResponse(
            200, {"choices": [{"message": {"content": "{}"}}]}, ""
        )

    monkeypatch.setattr(
        llm,
        "settings",
        Settings(
            primary_api_key="openrouter-key",
            openrouter_provider_order=("novita", "alibaba"),
        ),
    )
    monkeypatch.setattr(llm.requests, "post", fake_post)

    llm.generate_answer("Visitor prompt")

    assert captured["provider"] == {
        "require_parameters": True,
        "allow_fallbacks": True,
        "order": ["novita", "alibaba"],
    }


def test_openrouter_routing_omits_order_when_unset(monkeypatch) -> None:
    """An empty order must not pin routing to nothing and 404 the request."""

    captured: dict[str, object] = {}

    def fake_post(_url, **kwargs):
        captured.update(kwargs["json"])
        return FakeOpenRouterResponse(
            200, {"choices": [{"message": {"content": "{}"}}]}, ""
        )

    monkeypatch.setattr(
        llm,
        "settings",
        Settings(primary_api_key="openrouter-key", openrouter_provider_order=()),
    )
    monkeypatch.setattr(llm.requests, "post", fake_post)

    llm.generate_answer("Visitor prompt")

    assert captured["provider"] == {
        "require_parameters": True,
        "allow_fallbacks": True,
    }
    assert "order" not in captured["provider"]


def test_gemini_is_the_primary_by_default(monkeypatch) -> None:
    """Louis (2026-12-03): use the best cheap Google model first. OpenRouter
    is not called at all while Gemini answers."""

    FakeGeminiClient.models = FakeGeminiModels()
    monkeypatch.setattr(
        llm, "settings", Settings(primary_api_key="openrouter-key", gemini_api_key="gemini-key")
    )
    calls = []
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: calls.append(1))
    monkeypatch.setattr(llm.genai, "Client", FakeGeminiClient)

    result = llm.generate_answer("Visitor prompt")

    assert result.usage["provider"] == "google_genai"
    assert "fallback_from" not in result.usage
    assert calls == []
    assert FakeGeminiClient.models.calls[0]["config"]["thinking_config"] == {"thinking_budget": 0}


def test_openrouter_backs_up_gemini(monkeypatch) -> None:
    class FailingModels:
        def generate_content(self, **_kwargs):
            raise RuntimeError("gemini down")

    class FailingClient:
        def __init__(self, **_kwargs):
            self.models = FailingModels()

    monkeypatch.setattr(
        llm, "settings", Settings(primary_api_key="openrouter-key", gemini_api_key="gemini-key")
    )
    monkeypatch.setattr(llm.genai, "Client", FailingClient)
    monkeypatch.setattr(
        llm.requests,
        "post",
        lambda *_a, **_k: FakeOpenRouterResponse(
            200, {"choices": [{"message": {"content": "Backup answer"}}]}
        ),
    )

    result = llm.generate_answer("Visitor prompt")

    assert result.answer == "Backup answer"
    assert result.usage["provider"] == "openrouter"
    assert result.usage["fallback_from"] == "google_genai"
