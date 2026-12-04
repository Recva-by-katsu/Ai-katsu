"""Core API tests: health, auth, chat validation, memory, knowledge, quotas."""
from __future__ import annotations

import pytest


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] in ("ok", "degraded")


def test_root(client):
    # `/` is a human-facing HTML landing page (see test_root_serves_html_landing_page).
    r = client.get("/")
    assert r.status_code == 200
    assert "KATSU" in r.text


def test_login_success(client, admin_user):
    r = client.post("/v1/auth/login", json={"email": "admin@example.com", "password": "admin-password-123"})
    assert r.status_code == 200
    assert "access_token" in r.json()


def test_login_failure(client):
    r = client.post("/v1/auth/login", json={"email": "admin@example.com", "password": "wrong-password"})
    assert r.status_code == 401


def test_unauthorized(client):
    r = client.get("/v1/models")
    assert r.status_code == 401


def test_models_list(client, auth_headers):
    r = client.get("/v1/models", headers=auth_headers)
    assert r.status_code == 200
    data = r.json()
    assert data["object"] == "list"
    assert any(m["id"] == "auto" for m in data["data"])


def test_chat_validation(client, auth_headers):
    r = client.post("/v1/chat/completions", headers=auth_headers, json={"messages": []})
    # Empty messages still routes; without backends it 502s — either is acceptable, not 422/401
    assert r.status_code in (200, 502)


def test_memory_crud(client, auth_headers):
    r = client.post("/v1/memory", headers=auth_headers, json={"kind": "fact", "content": "User likes tea"})
    assert r.status_code == 201
    mem_id = r.json()["id"]
    r = client.get("/v1/memory", headers=auth_headers)
    assert r.status_code == 200
    assert any(m["id"] == mem_id for m in r.json())
    r = client.delete(f"/v1/memory/{mem_id}", headers=auth_headers)
    assert r.status_code == 204


def test_memory_search(client, auth_headers):
    client.post("/v1/memory", headers=auth_headers, json={"kind": "preference", "content": "Prefers dark mode interface"})
    r = client.get("/v1/memory?q=dark%20mode", headers=auth_headers)
    assert r.status_code == 200


def test_knowledge_upload_and_search(client, auth_headers):
    files = {"file": ("notes.txt", b"KATSU AI is a hybrid inference platform with RAG.", "text/plain")}
    r = client.post("/v1/knowledge/upload", headers=auth_headers, files=files, data={"collection": "test"})
    assert r.status_code == 200
    doc_id = r.json()["id"]
    r = client.get("/v1/knowledge/search?q=hybrid%20inference", headers=auth_headers)
    assert r.status_code == 200
    assert len(r.json()) >= 1
    r = client.delete(f"/v1/knowledge/{doc_id}", headers=auth_headers)
    assert r.status_code == 204


def test_knowledge_rejects_bad_type(client, auth_headers):
    files = {"file": ("evil.exe", b"MZ", "application/octet-stream")}
    r = client.post("/v1/knowledge/upload", headers=auth_headers, files=files)
    assert r.status_code == 400


def test_embeddings(client, auth_headers):
    r = client.post("/v1/embeddings", headers=auth_headers, json={"input": "hello world"})
    assert r.status_code == 200
    assert len(r.json()["data"][0]["embedding"]) == 384


def test_usage(client, auth_headers):
    r = client.get("/v1/usage", headers=auth_headers)
    assert r.status_code == 200
    assert "total_requests" in r.json()


def test_api_key_lifecycle(client, auth_headers):
    r = client.post("/v1/api-keys", headers=auth_headers, json={"name": "test-key"})
    assert r.status_code == 201
    key_id = r.json()["id"]
    assert r.json()["raw_key"].startswith("sk-katsu-")
    r = client.post(f"/v1/api-keys/{key_id}/rotate", headers=auth_headers)
    assert r.status_code == 200
    r = client.post(f"/v1/api-keys/{key_id}/revoke", headers=auth_headers)
    assert r.status_code == 204


def test_admin_providers_crud(client, auth_headers):
    r = client.post("/v1/admin/providers", headers=auth_headers, json={
        "name": "test-provider", "base_url": "https://example.com/v1", "models": ["m1"]})
    assert r.status_code == 201
    pid = r.json()["id"]
    r = client.get("/v1/admin/providers", headers=auth_headers)
    assert any(p["id"] == pid for p in r.json())
    r = client.delete(f"/v1/admin/providers/{pid}", headers=auth_headers)
    assert r.status_code == 204


def test_research_ssrf_blocked(client, auth_headers):
    r = client.post("/v1/admin/research/sources", headers=auth_headers,
                    json={"url": "http://169.254.169.254/latest/meta-data/"})
    assert r.status_code == 400


def test_backup_export_contains_tables(client, auth_headers):
    r = client.get("/v1/admin/backup/export", headers=auth_headers)
    assert r.status_code == 200
    assert "attachment" in r.headers.get("content-disposition", "")
    body = r.json()
    assert body["format"] == "katsu-json-v1"
    assert "users" in body["tables"]
    assert "api_keys" in body["tables"]


def test_default_research_sources_seeded(client, auth_headers):
    r = client.get("/v1/admin/research/sources", headers=auth_headers)
    assert r.status_code == 200
    assert len(r.json()) >= 1


def test_rag_retrieval_ranks_relevant_document(client, auth_headers):
    docs = {
        "leave-policy.txt": "Employees receive 24 days of paid annual leave per year. Submit requests two weeks in advance.",
        "security-policy.txt": "Report phishing or data breaches to security@example.com immediately and preserve logs.",
        "invoice-policy.txt": "Vendors are paid within 30 days of a valid invoice. Late payments accrue interest.",
    }
    for name, body in docs.items():
        r = client.post(
            "/v1/knowledge/upload",
            headers=auth_headers,
            files={"file": (name, body, "text/plain")},
            data={"collection": "ranking-test"},
        )
        assert r.status_code == 200, r.text

    cases = {
        "how many annual leave days do I get": "leave-policy.txt",
        "how do I report a phishing email": "security-policy.txt",
        "when are vendor invoices paid": "invoice-policy.txt",
    }
    for query, expected in cases.items():
        r = client.get("/v1/knowledge/search", headers=auth_headers,
                       params={"q": query, "top_k": 3, "collection": "ranking-test"})
        assert r.status_code == 200, r.text
        results = r.json()
        assert results, f"no results for {query!r}"
        assert results[0]["title"] == expected, f"{query!r} ranked {results[0]['title']} first"


def test_rate_limit_key_uses_forwarded_client_ip():
    from starlette.requests import Request

    from app.main import client_ip

    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"203.0.113.7, 10.0.0.5")],
        "client": ("172.18.0.5", 12345),
    }
    assert client_ip(Request(scope)) == "203.0.113.7"

    scope_no_header = {"type": "http", "headers": [], "client": ("172.18.0.5", 12345)}
    assert client_ip(Request(scope_no_header)) == "172.18.0.5"


def test_root_serves_html_landing_page(client):
    """`/` must be renderable HTML — a bare/untyped body gets downloaded by browsers."""
    r = client.get("/")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/html")
    assert "KATSU" in r.text
    assert "/docs" in r.text


def test_bare_api_prefix_redirects_to_docs(client):
    for path in ("/v1", "/v1/"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code in (302, 307), (path, r.status_code)
        assert r.headers["location"].endswith("/docs"), r.headers["location"]


def test_health_reports_the_same_version_as_the_app(client):
    from app.version import __version__

    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["version"] == __version__


# --------------------------------------------------------------------------- #
# Skills (named system prompts)
# --------------------------------------------------------------------------- #
def test_skill_crud_and_validation(client, auth_headers):
    payload = {
        "name": "support-id",
        "description": "Balas ramah dalam Bahasa Indonesia",
        "system_prompt": "Kamu adalah agen dukungan Katsu AI. Jawab singkat dan ramah.",
        "temperature": 0.2,
    }
    r = client.post("/v1/skills", json=payload, headers=auth_headers)
    assert r.status_code == 201, r.text
    skill = r.json()
    assert skill["name"] == "support-id"
    assert skill["is_enabled"] is True

    # duplicate name is rejected
    dup = client.post("/v1/skills", json=payload, headers=auth_headers)
    assert dup.status_code == 409

    # empty prompt is rejected
    bad = client.post("/v1/skills", json={"name": "empty", "system_prompt": "   "}, headers=auth_headers)
    assert bad.status_code == 400

    listed = client.get("/v1/skills", headers=auth_headers).json()
    assert any(s["id"] == skill["id"] for s in listed)

    upd = client.patch(f"/v1/skills/{skill['id']}", json={"is_enabled": False}, headers=auth_headers)
    assert upd.status_code == 200 and upd.json()["is_enabled"] is False

    assert client.delete(f"/v1/skills/{skill['id']}", headers=auth_headers).status_code == 204
    assert all(s["id"] != skill["id"] for s in client.get("/v1/skills", headers=auth_headers).json())


def test_chat_applies_skill_system_prompt(client, auth_headers, monkeypatch):
    created = client.post("/v1/skills", json={
        "name": "formal-en",
        "system_prompt": "You are Katsu AI. Answer in one short sentence.",
        "temperature": 0.1,
    }, headers=auth_headers)
    assert created.status_code == 201, created.text

    captured: dict = {}

    async def fake_route_chat(db, messages, **kwargs):
        captured["messages"] = messages
        captured["temperature"] = kwargs.get("temperature")
        return {"content": "ok", "model": "fake", "provider": "fake",
                "prompt_tokens": 3, "completion_tokens": 1}

    monkeypatch.setattr("app.routers.chat.route_chat", fake_route_chat)

    r = client.post("/v1/chat/completions", json={
        "model": "auto", "skill": "formal-en",
        "messages": [{"role": "user", "content": "hi"}],
    }, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert captured["messages"][0]["role"] == "system"
    assert captured["messages"][0]["content"].startswith("You are Katsu AI.")
    assert captured["messages"][-1] == {"role": "user", "content": "hi"}
    assert captured["temperature"] == 0.1


def test_chat_rejects_unknown_skill(client, auth_headers):
    r = client.post("/v1/chat/completions", json={
        "model": "auto", "skill": "does-not-exist",
        "messages": [{"role": "user", "content": "hi"}],
    }, headers=auth_headers)
    assert r.status_code == 404
    assert "skill" in r.json()["detail"].lower()


# --------------------------------------------------------------------------- #
# Vision (images) and archives
# --------------------------------------------------------------------------- #
PNG_1PX = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def test_to_ollama_messages_converts_image_parts():
    from app.services.providers import ProviderError, to_ollama_messages

    converted = to_ollama_messages([
        {"role": "system", "content": "Kamu Katsu AI"},
        {"role": "user", "content": [
            {"type": "text", "text": "gambar apa ini?"},
            {"type": "image_url", "image_url": {"url": PNG_1PX}},
        ]},
    ])
    assert converted[0] == {"role": "system", "content": "Kamu Katsu AI"}
    user = converted[1]
    assert user["content"] == "gambar apa ini?"
    assert user["images"] and isinstance(user["images"][0], str)
    assert not user["images"][0].startswith("data:")  # Ollama wants raw base64

    # Remote URLs are refused (SSRF surface) instead of silently dropped.
    with pytest.raises(ProviderError):
        to_ollama_messages([{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "https://example.com/cat.png"}},
        ]}])


def test_chat_with_image_uses_vision_model(client, auth_headers, monkeypatch):
    from app.config import get_settings

    captured: dict = {}

    async def fake_route_chat(db, messages, **kwargs):
        captured["model"] = kwargs.get("model")
        captured["messages"] = messages
        return {"content": "Ini gambar kucing.", "model": kwargs.get("model"), "provider": "ollama",
                "prompt_tokens": 5, "completion_tokens": 3}

    monkeypatch.setattr("app.routers.chat.route_chat", fake_route_chat)

    r = client.post("/v1/chat/completions", json={
        "model": "auto",
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "apa isi gambar ini?"},
            {"type": "image_url", "image_url": {"url": PNG_1PX}},
        ]}],
    }, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert captured["model"] == get_settings().ollama_vision_model
    # The multimodal parts are forwarded untouched to the router/adapter.
    assert isinstance(captured["messages"][0]["content"], list)


def test_models_endpoint_exposes_vision_model(client, auth_headers):
    ids = [m["id"] for m in client.get("/v1/models", headers=auth_headers).json()["data"]]
    from app.config import get_settings
    assert get_settings().ollama_vision_model in ids


def make_zip(files: dict[str, bytes]) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        zf.writestr("__MACOSX/._junk", b"ignored")
        zf.writestr("image.png", b"\x89PNG not indexable")
    return buf.getvalue()


def test_zip_upload_indexes_supported_documents(client, auth_headers):
    payload = make_zip({
        "notes/handbook.md": b"# Handbook\n\nKatsu AI memakai pgvector untuk retrieval dokumen.",
        "notes/faq.txt": b"Pertanyaan umum: bagaimana cara membuat API key di dashboard?",
    })
    r = client.post("/v1/knowledge/upload", headers=auth_headers,
                    files={"file": ("bundle.zip", payload, "application/zip")},
                    data={"collection": "zip-test"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 2
    titles = {d["title"] for d in body["documents"]}
    assert titles == {"handbook.md", "faq.txt"}

    found = client.get("/v1/knowledge/search", headers=auth_headers,
                       params={"q": "pgvector retrieval", "collection": "zip-test"}).json()
    assert found, "archive content should be searchable"


def test_zip_without_supported_files_is_rejected(client, auth_headers):
    payload = make_zip({"video.mp4": b"not a document"})
    r = client.post("/v1/knowledge/upload", headers=auth_headers,
                    files={"file": ("media.zip", payload, "application/zip")},
                    data={"collection": "zip-empty"})
    assert r.status_code == 422
    assert "No supported documents" in r.json()["detail"]


def test_removed_features_are_not_exposed(client):
    paths = client.get('/openapi.json').json()['paths']
    assert not any('telegram' in p or 'whatsapp' in p or 'finetune' in p for p in paths)
    for path in ('/v1/telegram/webhook', '/v1/whatsapp/webhook', '/v1/admin/finetune/jobs'):
        assert client.get(path).status_code == 404


def test_streaming_reserves_api_key_quota(client, auth_headers, monkeypatch):
    from app.routers import chat

    async def fake_stream(*args, **kwargs):
        yield 'hello'

    monkeypatch.setattr(chat, 'route_chat_stream', fake_stream)
    key = client.post('/v1/api-keys', headers=auth_headers,
                      json={'name': 'stream-quota', 'daily_limit': 1, 'monthly_limit': 5}).json()['raw_key']
    headers = {'Authorization': f'Bearer {key}'}
    body = {'model': 'auto', 'messages': [{'role': 'user', 'content': 'hi'}], 'stream': True}
    assert client.post('/v1/chat/completions', headers=headers, json=body).status_code == 200
    assert client.post('/v1/chat/completions', headers=headers, json=body).status_code == 429


def test_admin_cannot_grant_or_modify_super_admin(client, auth_headers, admin_user):
    r = client.post('/v1/admin/users', headers=auth_headers,
                    json={'email': 'limited-admin@example.com', 'password': 'test-password', 'role': 'admin'})
    assert r.status_code == 201
    from app.security import create_access_token
    limited = {'Authorization': 'Bearer ' + create_access_token(r.json()['id'], 'admin')}
    assert client.post('/v1/admin/users', headers=limited,
                       json={'email': 'bad@example.com', 'password': 'test-password', 'role': 'super_admin'}).status_code == 403
    assert client.patch(f'/v1/admin/users/{admin_user.id}', headers=limited,
                        json={'is_active': False}).status_code == 403


def test_default_rate_limit_is_enforced(client):
    from app.main import limiter
    headers = {'x-forwarded-for': '203.0.113.177'}
    limiter.reset()
    try:
        responses = [client.get('/v1/meta', headers=headers).status_code for _ in range(121)]
        assert responses[:120] == [200] * 120
        assert responses[-1] == 429
    finally:
        limiter.reset()


def test_ollama_model_pull_and_delete_send_correct_requests(client, auth_headers, monkeypatch):
    from app.routers import admin
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            pass

    class FakeClient:
        def __init__(self, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        async def post(self, url, json):
            calls.append(('POST', url, json))
            return FakeResponse()
        async def request(self, method, url, json):
            calls.append((method, url, json))
            return FakeResponse()

    monkeypatch.setattr(admin.httpx, 'AsyncClient', FakeClient)
    assert client.post('/v1/admin/models/pull', headers=auth_headers, json={'model': 'qwen2.5:3b'}).status_code == 200
    assert client.delete('/v1/admin/models/qwen2.5:3b', headers=auth_headers).status_code == 200
    assert calls[0][2] == {'model': 'qwen2.5:3b', 'stream': False}
    assert calls[1][0] == 'DELETE' and calls[1][2] == {'model': 'qwen2.5:3b'}


def test_zero_quota_stays_zero_across_window_reset(client, auth_headers):
    from datetime import datetime, timedelta, timezone
    from app.database import SessionLocal
    from app.models import ApiKey

    created = client.post('/v1/api-keys', headers=auth_headers,
                          json={'name': 'zero-quota', 'daily_limit': 0, 'monthly_limit': 1}).json()
    with SessionLocal() as db:
        key = db.get(ApiKey, created['id'])
        key.last_reset_daily = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()
    headers = {'Authorization': 'Bearer ' + created['raw_key']}
    body = {'messages': [{'role': 'user', 'content': 'hi'}], 'stream': True}
    assert client.post('/v1/chat/completions', headers=headers, json=body).status_code == 429


def test_local_only_never_falls_back_to_external_even_for_streams(client, auth_headers, monkeypatch):
    from app.services import router

    monkeypatch.setattr(router.settings, 'router_default', 'local')
    monkeypatch.setattr(router.settings, 'router_fallback', True)
    monkeypatch.setattr(router.settings, 'enable_local', True)
    monkeypatch.setattr(router.settings, 'enable_external', True)
    calls = []

    class LocalFails:
        def __init__(self, **kwargs):
            self.model = 'local'
        async def chat(self, *args, **kwargs):
            raise router.ProviderError('local unavailable')
        async def chat_stream(self, *args, **kwargs):
            raise router.ProviderError('local unavailable')
            yield ''

    class ExternalMustNotRun:
        def __init__(self, provider):
            calls.append(provider.name)

    monkeypatch.setattr(router, 'OllamaAdapter', LocalFails)
    monkeypatch.setattr(router, 'OpenAICompatibleAdapter', ExternalMustNotRun)
    r = client.post('/v1/admin/providers', headers=auth_headers, json={
        'name': 'privacy-provider', 'base_url': 'https://example.com/v1', 'models': ['remote'],
    })
    assert r.status_code == 201
    body = {'messages': [{'role': 'user', 'content': 'private'}]}
    assert client.post('/v1/chat/completions', headers=auth_headers, json=body).status_code == 502
    streamed = client.post('/v1/chat/completions', headers=auth_headers, json={**body, 'stream': True})
    assert streamed.status_code == 200 and 'provider_error' in streamed.text
    assert calls == []


def test_disabled_backends_are_not_in_route_order(monkeypatch):
    from app.services import router
    monkeypatch.setattr(router.settings, 'router_default', 'hybrid')
    monkeypatch.setattr(router.settings, 'enable_local', True)
    monkeypatch.setattr(router.settings, 'enable_external', False)
    assert router._route_order([{'role': 'user', 'content': 'analyze this'}]) == ['local']
    monkeypatch.setattr(router.settings, 'enable_local', False)
    assert router._route_order([]) == []
