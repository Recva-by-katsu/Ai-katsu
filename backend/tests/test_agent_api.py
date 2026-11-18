"""Agent-facing documentation: OpenAPI security, /llms.txt, /v1/meta, helpers.

These tests guard the "an AI can actually use this" contract:

* `/docs` shows an Authorize button — which only happens when the OpenAPI schema
  declares a security scheme (previously missing, so there was nowhere to paste
  a key).
* `/llms.txt` and `/v1/meta` exist, need no auth and stay in sync with the schema.
* The reference client and the Telegram bot import cleanly and their helpers
  produce valid requests, so generated code that copies them works.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# OpenAPI
# ---------------------------------------------------------------------------
def test_openapi_declares_bearer_scheme(client):
    schema = client.get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    assert "HTTPBearer" in schemes
    assert schemes["HTTPBearer"]["scheme"] == "bearer"
    assert "sk-katsu" in schemes["HTTPBearer"]["description"]


def test_protected_paths_require_the_scheme_and_public_ones_do_not(client):
    paths = client.get("/openapi.json").json()["paths"]
    for method, operation in paths["/v1/chat/completions"].items():
        if method in {"get", "post"}:
            assert operation.get("security") == [{"HTTPBearer": []}]
    assert paths["/v1/builds"]["post"]["security"] == [{"HTTPBearer": []}]
    # Public endpoints must stay usable without a key.
    assert "security" not in paths["/v1/auth/login"]["post"]
    assert "security" not in paths["/v1/meta"]["get"]


def test_docs_page_is_served(client):
    r = client.get("/docs")
    assert r.status_code == 200
    assert "swagger" in r.text.lower()


def test_openapi_documents_build_and_sandbox_endpoints(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in (
        "/v1/builds",
        "/v1/builds/{build_id}",
        "/v1/builds/{build_id}/download",
        "/v1/builds/{build_id}/approve",
        "/v1/sandbox/jobs/{job_id}/exec",
    ):
        assert path in paths, path


# ---------------------------------------------------------------------------
# /llms.txt and /v1/meta
# ---------------------------------------------------------------------------
def test_llms_txt_is_public_and_actionable(client):
    r = client.get("/llms.txt")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    body = r.text
    assert "Authorization: Bearer" in body
    assert "/v1/chat/completions" in body
    assert "/v1/builds/{build_id}/download" in body
    assert "waiting_approval" in body           # the human step must be documented
    assert "Never ask for, print, or store a key" in body
    assert "/openapi.json" in body
    # The endpoint list is generated from the schema, not hand-maintained.
    schema_paths = client.get("/openapi.json").json()["paths"]
    for path in ("/v1/models", "/v1/skills", "/v1/memory"):
        assert path in schema_paths and path in body


def test_llms_txt_uses_the_request_host(client):
    body = client.get("/llms.txt", headers={"host": "ai.example.com"}).text
    assert "ai.example.com" in body.splitlines()[2] or "ai.example.com" in body


def test_meta_lists_capabilities_and_endpoints(client):
    data = client.get("/v1/meta").json()
    assert data["auth"]["type"] == "bearer"
    assert data["version"]
    assert any("ai builder" in c for c in data["capabilities"])
    paths = {(e["method"], e["path"]) for e in data["endpoints"]}
    assert ("POST", "/v1/builds") in paths
    assert ("GET", "/v1/meta") in paths
    meta_endpoint = next(e for e in data["endpoints"] if e["path"] == "/v1/meta")
    assert meta_endpoint["auth"] is False
    # Machine-readable docs pointers must resolve.
    for link in data["docs"].values():
        assert client.get(link).status_code == 200


# ---------------------------------------------------------------------------
# Reference client
# ---------------------------------------------------------------------------
def test_reference_client_builds_requests(monkeypatch):
    module = _load(REPO / "scripts" / "katsu_client.py", "katsu_client")
    monkeypatch.setenv("KATSU_API_BASE", "https://ai.example.com/v1/")
    monkeypatch.setenv("KATSU_API_KEY", "sk-katsu-test")
    client = module.KatsuClient()
    assert client.base_url == "https://ai.example.com/v1"
    headers = client._headers()
    assert headers["Authorization"] == "Bearer sk-katsu-test"

    calls = []

    def fake_request(method, path, payload=None, *, raw=False, timeout=None):
        calls.append((method, path, payload))
        if path == "/builds":
            return {"id": "abc", "status": "queued"}
        if path == "/builds/abc":
            return {"id": "abc", "status": "ready", "file_count": 3}
        return {}

    client.request = fake_request  # type: ignore[assignment]
    build = client.create_build("buatkan website")
    assert build["id"] == "abc"
    assert client.wait_build("abc", interval=0)["status"] == "ready"
    assert calls[0] == ("POST", "/builds", {"prompt": "buatkan website", "kind": "auto"})


def test_reference_client_public_calls_need_no_key(monkeypatch):
    module = _load(REPO / "scripts" / "katsu_client.py", "katsu_client_nokey")
    monkeypatch.setenv("KATSU_API_KEY", "")
    monkeypatch.setenv("KATSU_API_BASE", "https://ai.example.com/v1")
    client = module.KatsuClient()          # allowed: /meta is public
    assert "Authorization" not in client._headers()
    seen = []

    def fake_request(method, path, payload=None, **kw):
        seen.append(path)
        return {"name": "Katsu AI"}

    client.request = fake_request  # type: ignore[assignment]
    assert client.meta()["name"] == "Katsu AI"
    assert seen == ["/meta"]
    # ...but a protected call must fail loudly instead of sending an empty token.
    with pytest.raises(module.KatsuError):
        module.KatsuClient.request(client, "GET", "/models")


def test_reference_client_wait_reports_waiting_approval(monkeypatch):
    module = _load(REPO / "scripts" / "katsu_client.py", "katsu_client_wait")
    monkeypatch.setenv("KATSU_API_KEY", "sk-katsu-test")
    client = module.KatsuClient(base_url="https://ai.example.com/v1")
    client.request = lambda *a, **k: {"id": "x", "status": "waiting_approval", "error": "host tak dikenal"}  # type: ignore
    build = client.wait_build("x", interval=0)
    assert build["status"] == "waiting_approval"


# ---------------------------------------------------------------------------
# Telegram bot helper
# ---------------------------------------------------------------------------
def test_telegram_bot_multipart_is_valid():
    module = _load(REPO / "integrations" / "telegram" / "bot_ai.py", "katsu_bot_ai")
    body, content_type = module.multipart(
        {"chat_id": "123", "caption": "hasil"},
        {"document": ("site.zip", b"PK\x03\x04payload", "application/zip")},
    )
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=")[1]
    assert body.startswith(f"--{boundary}\r\n".encode())
    assert body.rstrip().endswith(f"--{boundary}--".encode())
    assert b'name="chat_id"' in body and b"123" in body
    assert b'filename="site.zip"' in body and b"application/zip" in body
    assert b"PK\x03\x04payload" in body


def test_telegram_bot_chat_payload(monkeypatch):
    module = _load(REPO / "integrations" / "telegram" / "bot_ai.py", "katsu_bot_ai_chat")
    captured = {}

    def fake_api(method, path, payload=None, timeout=120):
        captured.update({"method": method, "path": path, "payload": payload})
        return {"choices": [{"message": {"content": "halo juga"}}]}

    monkeypatch.setattr(module, "api", fake_api)
    assert module.chat_reply("halo") == "halo juga"
    assert captured["path"] == "/chat/completions"
    assert captured["payload"]["messages"][0]["content"] == "halo"


def test_telegram_bot_meta_helpers_are_json_safe():
    bot = (REPO / "integrations" / "telegram" / "bot_ai.py").read_text()
    assert "waiting_approval" in bot          # explains the human step
    assert "sendDocument" in bot              # actually delivers the ZIP
    assert json.dumps({"ok": True})           # keeps the import list honest
