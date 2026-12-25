from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _csv_env(name: str, default: str = "") -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_PRIMARY_MODEL = "deepseek/deepseek-v4-flash"
DEFAULT_FALLBACK_MODEL = "gemini-3.7-flash"


@dataclass(frozen=True)
class Settings:
    allowed_origins: tuple[str, ...] = field(
        default_factory=lambda: _csv_env(
            "HELPER_ALLOWED_ORIGINS",
            (
                "https://towardsai.com,https://www.towardsai.com,https://academy.towardsai.com,"
                "https://academy.towardsai.net,https://towardsai.net,"
                "https://www.towardsai.net"
            ),
        )
    )
    allowed_hosts: tuple[str, ...] = field(
        default_factory=lambda: _csv_env(
            "HELPER_ALLOWED_HOSTS",
            (
                "towardsai.com,www.towardsai.com,academy.towardsai.com,academy.towardsai.net,"
                "towardsai.net,www.towardsai.net"
            ),
        )
    )
    site_wide_hosts: tuple[str, ...] = field(
        default_factory=lambda: _csv_env(
            "HELPER_SITE_WIDE_HOSTS",
            "towardsai.com,www.towardsai.com",
        )
    )
    # The primary model is reached through OpenRouter, which keeps a topped-up
    # shared balance. A standalone DeepSeek account previously ran dry and took
    # the helper down, so the direct-to-DeepSeek path was removed on purpose.
    primary_api_key: str = field(
        default_factory=lambda: os.getenv("HELPER_PRIMARY_API_KEY", "").strip()
    )
    primary_base_url: str = field(
        default_factory=lambda: (
            os.getenv("HELPER_PRIMARY_BASE_URL", OPENROUTER_BASE_URL)
            .strip()
            .rstrip("/")
            or OPENROUTER_BASE_URL
        )
    )
    # Reasoning tokens are billed against max_output_tokens, so leaving this on
    # spends the budget reasoning and returns a truncated answer that cannot
    # pass grounding validation.
    primary_reasoning_enabled: bool = field(
        default_factory=lambda: _bool_env("HELPER_PRIMARY_REASONING", False)
    )
    primary_model_name: str = field(
        default_factory=lambda: (
            os.getenv("HELPER_PRIMARY_MODEL", DEFAULT_PRIMARY_MODEL).strip()
            or DEFAULT_PRIMARY_MODEL
        )
    )
    # OpenRouter serves one model id from many independent hosts at different
    # quantisations, and they are not interchangeable for extractive grounding:
    # measured on the same prompts, one host answered 3/3 while another
    # answered 0/3 and a third returned not_found every time. Left unpinned,
    # routing silently picks one and answer quality swings with it.
    openrouter_provider_order: tuple[str, ...] = field(
        default_factory=lambda: _csv_env(
            "HELPER_OPENROUTER_PROVIDER_ORDER", "novita"
        )
    )
    # Which provider answers first (Louis, 2026-12-03: "just use the best but
    # cheap google model"). "gemini": Gemini Flash on Google's own API first,
    # OpenRouter only if Gemini fails. "openrouter": the previous order.
    primary_provider: str = field(
        default_factory=lambda: (
            os.getenv("HELPER_PRIMARY_PROVIDER", "gemini").strip().lower() or "gemini"
        )
    )
    gemini_api_key: str = field(
        default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip()
    )
    fallback_model_name: str = field(
        default_factory=lambda: (
            os.getenv("HELPER_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL).strip()
            or DEFAULT_FALLBACK_MODEL
        )
    )
    # Gemini counts thinking tokens against max_output_tokens, the same trap as
    # primary_reasoning_enabled above. Only raise this alongside
    # HELPER_MAX_OUTPUT_TOKENS.
    gemini_thinking_budget: int = field(
        default_factory=lambda: _int_env("HELPER_GEMINI_THINKING_BUDGET", 0)
    )
    max_output_tokens: int = field(
        default_factory=lambda: _int_env("HELPER_MAX_OUTPUT_TOKENS", 420)
    )
    llm_request_timeout_seconds: float = field(
        default_factory=lambda: _float_env("HELPER_LLM_REQUEST_TIMEOUT_SECONDS", 20.0)
    )
    max_body_bytes: int = field(
        default_factory=lambda: _int_env("HELPER_MAX_BODY_BYTES", 64 * 1024)
    )
    max_query_chars: int = field(
        default_factory=lambda: _int_env("HELPER_MAX_QUERY_CHARS", 600)
    )
    max_history_turns: int = field(
        default_factory=lambda: _int_env("HELPER_MAX_HISTORY_TURNS", 8)
    )
    catalog_max_age_days: int = field(
        default_factory=lambda: _int_env("HELPER_CATALOG_MAX_AGE_DAYS", 14)
    )
    # The course syllabus is regenerated by hand from course repositories, so it
    # gets a longer window than the weekly-refreshed page catalog.
    syllabus_max_age_days: int = field(
        default_factory=lambda: _int_env("HELPER_SYLLABUS_MAX_AGE_DAYS", 180)
    )
    rate_limit_per_minute: int = field(
        default_factory=lambda: _int_env("HELPER_RATE_LIMIT_PER_MINUTE", 8)
    )
    rate_limit_per_day: int = field(
        default_factory=lambda: _int_env("HELPER_RATE_LIMIT_PER_DAY", 20)
    )
    # Separate a reasonable conversation burst from shared-network abuse.
    ip_rate_limit_per_minute: int = field(
        default_factory=lambda: _int_env("HELPER_IP_RATE_LIMIT_PER_MINUTE", 24)
    )
    ip_rate_limit_per_day: int = field(
        default_factory=lambda: _int_env("HELPER_IP_RATE_LIMIT_PER_DAY", 80)
    )
    rate_limit_global_per_minute: int = field(
        default_factory=lambda: _int_env("HELPER_GLOBAL_RATE_LIMIT_PER_MINUTE", 120)
    )
    opik_enabled: bool = field(default_factory=lambda: _bool_env("OPIK_ENABLED", False))
    opik_api_key: str = field(
        default_factory=lambda: os.getenv("OPIK_API_KEY", "").strip()
    )
    opik_workspace: str = field(
        default_factory=lambda: os.getenv("OPIK_WORKSPACE", "").strip()
    )
    opik_project_name: str = field(
        default_factory=lambda: (
            os.getenv(
                "OPIK_PROJECT_NAME",
                "towards-ai-helper",
            ).strip()
            or "towards-ai-helper"
        )
    )
    opik_max_text_chars: int = field(
        default_factory=lambda: _int_env("OPIK_MAX_TEXT_CHARS", 4000)
    )

    def cors_origins(self) -> list[str]:
        return list(self.allowed_origins)

    @property
    def model_name(self) -> str:
        return self.primary_model_name


settings = Settings()
