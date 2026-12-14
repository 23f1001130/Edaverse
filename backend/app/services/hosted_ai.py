"""Server-funded AI provider ("edaverse AI").

Visitors on the hosted site have no local Ollama and rarely have their own API
key. When the operator sets HOSTED_AI_API_KEY, the "hosted" provider routes
requests to a cheap cloud model using that key, with a per-visitor daily quota
so a launch-day traffic spike cannot run up an unbounded bill.

Environment:
    HOSTED_AI_API_KEY        required to enable the provider
    HOSTED_AI_PROVIDER       groq (default) | openai | anthropic
    HOSTED_AI_MODEL          defaults to the provider's cheap default model
    HOSTED_AI_DAILY_LIMIT    AI calls per guest per UTC day (default 15)
    HOSTED_AI_DAILY_LIMIT_SIGNED_IN   per signed-in user (default 40)
"""
import os
import threading
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from slowapi.util import get_remote_address

from app.services.ai_providers import DEFAULT_MODELS
from app.services.auth import get_request_user_id

HOSTED = "hosted"
_SUPPORTED = {"groq", "openai", "anthropic"}

_lock = threading.Lock()
_usage: dict[str, int] = {}
_usage_day: str | None = None


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, default)))
    except ValueError:
        return default


def hosted_config() -> dict | None:
    key = os.getenv("HOSTED_AI_API_KEY", "").strip()
    provider = os.getenv("HOSTED_AI_PROVIDER", "groq").strip().lower()
    if not key or provider not in _SUPPORTED:
        return None
    model = os.getenv("HOSTED_AI_MODEL", "").strip() or DEFAULT_MODELS[provider]
    return {"provider": provider, "model": model, "api_key": key}


def _identity(request: Request) -> tuple[str, int]:
    user_id = get_request_user_id(request)
    if user_id:
        return f"user:{user_id}", _int_env("HOSTED_AI_DAILY_LIMIT_SIGNED_IN", 40)
    return f"ip:{get_remote_address(request)}", _int_env("HOSTED_AI_DAILY_LIMIT", 15)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _roll_day() -> None:
    global _usage_day
    today = _today()
    if _usage_day != today:
        _usage.clear()
        _usage_day = today


def hosted_status(request: Request) -> dict:
    cfg = hosted_config()
    if not cfg:
        return {"available": False}
    ident, limit = _identity(request)
    with _lock:
        _roll_day()
        used = _usage.get(ident, 0)
    return {
        "available": True,
        "model": cfg["model"],
        "daily_limit": limit,
        "remaining": max(0, limit - used),
    }


def consume_hosted_call(request: Request) -> None:
    """Count one AI call against the visitor's daily quota, or raise 429."""
    ident, limit = _identity(request)
    with _lock:
        _roll_day()
        used = _usage.get(ident, 0)
        if used >= limit:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"You've used today's {limit} free edaverse AI requests. "
                    "They reset at midnight UTC, or add your own Groq, OpenAI or Anthropic key to keep going."
                ),
            )
        _usage[ident] = used + 1


def refund_hosted_call(request: Request) -> None:
    """Give a request back when the provider failed, so errors don't eat the quota."""
    ident, _ = _identity(request)
    with _lock:
        if _usage.get(ident, 0) > 0:
            _usage[ident] -= 1


def resolve_provider(provider: str, model: str | None, api_key: str | None) -> tuple[str, str | None, str | None]:
    """Map the "hosted" pseudo-provider to the real provider, model and key.

    The client cannot choose the model or supply a key for hosted calls, so the
    operator's key is only ever used with the configured cheap model.
    """
    if provider != HOSTED:
        return provider, model, api_key
    cfg = hosted_config()
    if not cfg:
        raise HTTPException(status_code=503, detail="edaverse AI is not available right now. Add your own API key instead.")
    return cfg["provider"], cfg["model"], cfg["api_key"]


def _reset_for_tests() -> None:
    global _usage_day
    with _lock:
        _usage.clear()
        _usage_day = None
