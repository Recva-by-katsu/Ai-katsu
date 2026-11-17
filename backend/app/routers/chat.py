"""OpenAI-compatible chat completions + models + embeddings + usage."""
from __future__ import annotations

import json
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import check_quota, get_current_user
from ..models import ApiKey, Provider, UsageRecord, User
from ..schemas import ChatCompletionRequest, EmbeddingRequest
from ..services import rag
from ..services.embeddings import embed_texts
from ..services.providers import OllamaAdapter, ProviderError, has_images
from ..services.router import route_chat, route_chat_stream

settings = get_settings()
router = APIRouter(tags=["inference"])


def _completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex[:24]}"


@router.get("/models")
async def list_models(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    models = []
    # Local models
    ollama = OllamaAdapter()
    local_models = await ollama.list_models()
    for m in local_models:
        models.append({"id": m, "object": "model", "created": int(time.time()), "owned_by": "ollama"})
    if not local_models:
        models.append({"id": settings.ollama_default_model, "object": "model",
                       "created": int(time.time()), "owned_by": "ollama"})
    # External providers
    providers = db.query(Provider).filter(Provider.is_enabled.is_(True)).all()
    for p in providers:
        for m in (p.models or []):
            models.append({"id": m, "object": "model", "created": int(time.time()), "owned_by": p.name})
    # Vision model: used automatically when a request contains images and the
    # client asked for "auto".
    vision = settings.ollama_vision_model
    if vision and vision not in [m["id"] for m in models]:
        models.append({"id": vision, "object": "model", "created": int(time.time()),
                       "owned_by": "ollama-vision"})
    models.append({"id": "auto", "object": "model", "created": int(time.time()), "owned_by": "katsu-router"})
    return {"object": "list", "data": models}


@router.post("/chat/completions")
async def chat_completions(payload: ChatCompletionRequest, request: Request,
                           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # Quota enforcement when API key is used
    api_key: ApiKey | None = None
    token = request.headers.get("authorization", "")[7:].strip()
    if token.startswith("sk-katsu-"):
        from ..security import hash_api_key
        api_key = db.query(ApiKey).filter(ApiKey.key_hash == hash_api_key(token)).first()
        if api_key:
            check_quota(api_key, db)

    messages = [{"role": m.role, "content": m.content} for m in payload.messages]
    citations: list[dict] = []

    # Vision: images are only understood by a multimodal model. When the client
    # asks for "auto" we switch to the configured vision model instead of
    # sending image parts to a text-only model.
    wants_vision = has_images(messages)
    model_name = payload.model
    if wants_vision and (not model_name or model_name in ("auto", "hybrid", "vision")):
        model_name = settings.ollama_vision_model

    if payload.use_rag:
        # RAG queries text only; use the latest text part as the query.
        last_text = ""
        for m in reversed(messages):
            c = m.get("content")
            if isinstance(c, str):
                last_text = c
            elif isinstance(c, list):
                last_text = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
            if last_text:
                break
        results = rag.search(db, last_text, user,
                             top_k=payload.top_k, collection=payload.collection)
        citations = results
        ctx = rag.build_context(results)
        if ctx:
            messages = [{"role": "system",
                         "content": "Use the following retrieved knowledge. Cite sources as [n]. If unsure, say so.\n\n" + ctx}] + messages

    # A skill is a named system prompt (+ optional temperature) owned by a user.
    temperature = payload.temperature
    if payload.skill:
        from .skills import resolve_skill

        skill = resolve_skill(db, user, payload.skill)
        if not skill:
            raise HTTPException(status_code=404, detail=f"Unknown skill '{payload.skill}'")
        if not skill.is_enabled:
            raise HTTPException(status_code=400, detail=f"Skill '{skill.name}' is disabled")
        messages = [{"role": "system", "content": skill.system_prompt}] + messages
        if skill.temperature is not None:
            temperature = skill.temperature

    allowed = list(api_key.allowed_providers or []) if api_key else []

    if payload.stream:
        async def event_stream():
            cid = _completion_id()
            created = int(time.time())
            yield f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'created': created, 'model': model_name, 'choices': [{'index': 0, 'delta': {'role': 'assistant'}, 'finish_reason': None}]})}\n\n"
            try:
                async for token_text in route_chat_stream(db, messages, model=model_name,
                                                          temperature=temperature, allowed_providers=allowed):
                    yield f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'created': created, 'model': model_name, 'choices': [{'index': 0, 'delta': {'content': token_text}, 'finish_reason': None}]})}\n\n"
            except Exception as e:  # noqa: BLE001
                yield f"data: {json.dumps({'error': {'message': str(e), 'type': 'provider_error'}})}\n\n"
            yield f"data: {json.dumps({'id': cid, 'object': 'chat.completion.chunk', 'created': created, 'model': model_name, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    try:
        result = await route_chat(db, messages, model=model_name, temperature=temperature,
                                  max_tokens=payload.max_tokens, allowed_providers=allowed,
                                  user_id=user.id, api_key_id=api_key.id if api_key else None)
    except ProviderError as e:
        raise HTTPException(status_code=502, detail=str(e))

    if api_key:
        api_key.daily_used += 1
        api_key.monthly_used += 1
        db.commit()

    return {
        "id": _completion_id(),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": result["model"],
        "choices": [{"index": 0, "message": {"role": "assistant", "content": result["content"]}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": result["prompt_tokens"], "completion_tokens": result["completion_tokens"],
                  "total_tokens": result["prompt_tokens"] + result["completion_tokens"]},
        "provider": result["provider"],
        "citations": citations,
    }


@router.post("/embeddings")
async def embeddings(payload: EmbeddingRequest, db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    inputs = payload.input if isinstance(payload.input, list) else [payload.input]
    vectors = embed_texts(inputs)
    total = sum(max(1, len(t) // 4) for t in inputs)
    db.add(UsageRecord(user_id=user.id, model=payload.model, provider="local-embedding",
                       prompt_tokens=total, completion_tokens=0, total_tokens=total,
                       estimated_cost=0.0, endpoint="/embeddings"))
    db.commit()
    return {
        "object": "list",
        "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vectors)],
        "model": payload.model,
        "usage": {"prompt_tokens": total, "total_tokens": total},
    }


@router.get("/usage")
def usage(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(UsageRecord).filter(UsageRecord.user_id == user.id)
    if user.role in ("admin", "super_admin"):
        q = db.query(UsageRecord)
    records = q.order_by(UsageRecord.created_at.desc()).limit(500).all()
    total_tokens = sum(r.total_tokens for r in records)
    total_cost = sum(r.estimated_cost for r in records)
    # Aggregate by day for charts
    by_day: dict[str, dict] = {}
    for r in records:
        day = r.created_at.date().isoformat() if r.created_at else ""
        by_day.setdefault(day, {"requests": 0, "tokens": 0, "cost": 0.0})
        by_day[day]["requests"] += 1
        by_day[day]["tokens"] += r.total_tokens
        by_day[day]["cost"] += r.estimated_cost
    return {
        "total_requests": len(records),
        "total_tokens": total_tokens,
        "total_cost": round(total_cost, 6),
        "by_day": [{"date": k, **v} for k, v in sorted(by_day.items())],
        "recent": [
            {"id": r.id, "model": r.model, "provider": r.provider, "total_tokens": r.total_tokens,
             "estimated_cost": r.estimated_cost, "endpoint": r.endpoint,
             "created_at": r.created_at.isoformat() if r.created_at else ""}
            for r in records[:50]
        ],
    }
