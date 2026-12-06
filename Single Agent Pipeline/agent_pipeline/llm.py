from __future__ import annotations

import logging
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass

from langchain.chat_models import init_chat_model

from agent_pipeline.config import parse_seconds
from agent_pipeline.errors import ConfigError  # noqa: F401  (re-exported: agent_pipeline.llm.ConfigError)

logger = logging.getLogger(__name__)

DEFAULT_PROVIDER = "openai"
DEFAULT_TIMEOUT = 60.0  # seconds per request attempt
DEFAULT_MAX_RETRIES = 3  # retries after the first attempt


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    model: str
    api_key: str
    base_url: str | None = None
    timeout: float = DEFAULT_TIMEOUT
    max_retries: int = DEFAULT_MAX_RETRIES


def _parse_timeout(raw: str) -> float:
    return parse_seconds("LLM_TIMEOUT", raw, DEFAULT_TIMEOUT)


def _parse_max_retries(raw: str) -> int:
    raw = raw.strip()
    if not raw:
        return DEFAULT_MAX_RETRIES
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"LLM_MAX_RETRIES must be a whole number (0 or more), got {raw!r}") from None
    if value < 0:
        raise ConfigError(f"LLM_MAX_RETRIES must be 0 or more, got {raw!r}")
    return value


def load_llm_settings(env: Mapping[str, str] | None = None) -> LLMSettings:
    env = os.environ if env is None else env
    missing = [name for name in ("LLM_MODEL", "LLM_API_KEY") if not env.get(name, "").strip()]
    if missing:
        raise ConfigError("missing environment variable(s): " + ", ".join(missing))
    return LLMSettings(
        provider=env.get("LLM_PROVIDER", "").strip() or DEFAULT_PROVIDER,
        model=env["LLM_MODEL"].strip(),
        api_key=env["LLM_API_KEY"].strip(),
        base_url=env.get("LLM_BASE_URL", "").strip() or None,
        timeout=_parse_timeout(env.get("LLM_TIMEOUT", "")),
        max_retries=_parse_max_retries(env.get("LLM_MAX_RETRIES", "")),
    )


_versions_lock = threading.Lock()
_seen_versions: set[str] = set()


def note_model_version(ai) -> None:
    """Log the model version that actually answered (e.g. what a "-latest" alias resolved to), once per version.
    LangChain puts it in response_metadata["model_name"] for both Gemini and OpenAI. Safe across threads."""
    name = (getattr(ai, "response_metadata", None) or {}).get("model_name")
    if not name:
        return
    with _versions_lock:
        if name in _seen_versions:
            return
        _seen_versions.add(name)
    logger.info("LLM model version: %s", name)


def reset_model_versions() -> None:
    """Forget the versions already logged (start of a run, tests)."""
    with _versions_lock:
        _seen_versions.clear()


def build_chat_model(settings: LLMSettings, *, max_tokens: int = 16000):
    extra = {"base_url": settings.base_url} if settings.base_url else {}
    # OpenAI's max_retries = retries after the first attempt; langchain-google-genai's
    # max_retries = total attempts (0 and 1 both mean a single attempt). Normalise so that
    # LLM_MAX_RETRIES means "retries after the first attempt" for every provider.
    retries = settings.max_retries + 1 if settings.provider == "google_genai" else settings.max_retries
    logger.info(
        "LLM: provider=%s model=%s base_url=%s timeout=%.0fs max_retries=%d max_tokens=%d",
        settings.provider, settings.model, settings.base_url or "default", settings.timeout, settings.max_retries, max_tokens,
    )
    try:
        return init_chat_model(
            settings.model,
            model_provider=settings.provider,
            api_key=settings.api_key,
            max_tokens=max_tokens,
            max_retries=retries,
            timeout=settings.timeout,
            **extra,
        )
    except (ImportError, ValueError) as e:
        raise ConfigError(f"cannot initialise LLM provider {settings.provider!r}: {e}") from e
