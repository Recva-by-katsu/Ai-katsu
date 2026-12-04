"""AI Router: hybrid local/external routing with fallback + cost guardrails."""
from __future__ import annotations

import asyncio
from typing import AsyncGenerator

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Provider, UsageRecord
from .providers import OllamaAdapter, OpenAICompatibleAdapter, ProviderError, message_text

settings = get_settings()

_ollama_semaphore = asyncio.Semaphore(settings.ollama_max_concurrent)


def _is_complex(messages: list[dict]) -> bool:
    text = " ".join(message_text(m) for m in messages).lower()
    return any(k in text for k in settings.router_complex_keywords)


def _route_order(messages: list[dict]) -> list[str]:
    """Enforce local/external modes and opt-in flags for both response types."""
    if settings.router_default == "local":
        order = ["local"]
    elif settings.router_default == "external":
        order = ["external"]
    else:
        order = ["external", "local"] if _is_complex(messages) else ["local", "external"]
    return [step for step in order if (settings.enable_local if step == "local" else settings.enable_external)]


async def route_chat(
    db: Session,
    messages: list[dict],
    model: str = "auto",
    temperature: float = 0.7,
    max_tokens: int | None = None,
    allowed_providers: list[str] | None = None,
    user_id: str | None = None,
    api_key_id: str | None = None,
    endpoint: str = "/chat/completions",
) -> dict:
    """Route a chat request. Returns dict with content/tokens/model/provider."""
    allowed = set(allowed_providers or [])
    providers = (
        db.query(Provider)
        .filter(Provider.is_enabled.is_(True))
        .order_by(Provider.priority.asc())
        .all()
    )
    if allowed:
        providers = [p for p in providers if p.name in allowed]

    if model and model not in ("auto", "hybrid", ""):
        # Explicit model: try matching provider first, else local if ollama model
        matched = [p for p in providers if model in (p.models or [])]
        if matched:
            providers = matched + [p for p in providers if p not in matched]

    errors: list[str] = []

    async def try_local() -> dict:
        async with _ollama_semaphore:
            adapter = OllamaAdapter(model=model if model not in ("auto", "hybrid", "") else None)
            return await adapter.chat(messages, model=adapter.model, temperature=temperature, max_tokens=max_tokens)

    async def try_external() -> dict:
        if not providers:
            raise ProviderError("No external providers configured")
        last: Exception | None = None
        for p in providers:
            try:
                adapter = OpenAICompatibleAdapter(p)
                result = await adapter.chat(messages, model=model if model not in ("auto", "hybrid", "") else None,
                                            temperature=temperature, max_tokens=max_tokens)
                # Cost guardrail: record usage; never silently exceed (quota checked upstream)
                cost = (result["prompt_tokens"] / 1000 * p.cost_per_1k_input
                        + result["completion_tokens"] / 1000 * p.cost_per_1k_output)
                if user_id:
                    db.add(UsageRecord(
                        user_id=user_id, api_key_id=api_key_id, model=result["model"],
                        provider=p.name, prompt_tokens=result["prompt_tokens"],
                        completion_tokens=result["completion_tokens"],
                        total_tokens=result["prompt_tokens"] + result["completion_tokens"],
                        estimated_cost=cost, endpoint=endpoint,
                    ))
                    db.commit()
                return result
            except Exception as e:  # noqa: BLE001
                last = e
                errors.append(f"{p.name}: {e}")
                continue
        raise ProviderError(f"All providers failed: {last}")

    order = _route_order(messages)

    for step in order:
        try:
            if step == "local":
                result = await try_local()
            else:
                result = await try_external()
            # Record local usage too
            if step == "local" and user_id:
                db.add(UsageRecord(
                    user_id=user_id, api_key_id=api_key_id, model=result["model"],
                    provider="ollama", prompt_tokens=result["prompt_tokens"],
                    completion_tokens=result["completion_tokens"],
                    total_tokens=result["prompt_tokens"] + result["completion_tokens"],
                    estimated_cost=0.0, endpoint=endpoint,
                ))
                db.commit()
            return result
        except Exception as e:  # noqa: BLE001
            errors.append(f"{step}: {e}")
            if not settings.router_fallback:
                raise ProviderError(str(e))
            continue
    raise ProviderError("No inference backend available. " + "; ".join(errors))


async def route_chat_stream(
    db: Session,
    messages: list[dict],
    model: str = "auto",
    temperature: float = 0.7,
    allowed_providers: list[str] | None = None,
) -> AsyncGenerator[str, None]:
    """Streaming route: prefer local, fall back to first external provider."""
    allowed = set(allowed_providers or [])
    providers = (
        db.query(Provider)
        .filter(Provider.is_enabled.is_(True))
        .order_by(Provider.priority.asc())
        .all()
    )
    if allowed:
        providers = [p for p in providers if p.name in allowed]

    errors = []
    for step in _route_order(messages):
        choices = [None] if step == "local" else providers
        if not choices:
            errors.append("No external providers configured")
            if not settings.router_fallback:
                break
            continue
        for provider in choices:
            emitted = False
            try:
                selected_model = model if model not in ("auto", "hybrid", "") else None
                if step == "local":
                    adapter = OllamaAdapter(model=selected_model)
                    async with _ollama_semaphore:
                        async for token in adapter.chat_stream(messages, model=adapter.model, temperature=temperature):
                            emitted = True
                            yield token
                else:
                    adapter = OpenAICompatibleAdapter(provider)
                    async for token in adapter.chat_stream(messages, model=selected_model, temperature=temperature):
                        emitted = True
                        yield token
                return
            except Exception as exc:
                errors.append(f"{step}: {exc}")
                # Never start a different provider after partial output; this would
                # splice responses and unexpectedly send the prompt elsewhere.
                if emitted or not settings.router_fallback:
                    raise ProviderError(str(exc)) from exc
    raise ProviderError("No inference backend available. " + "; ".join(errors))
