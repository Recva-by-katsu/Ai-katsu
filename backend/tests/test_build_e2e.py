"""End-to-end builder tests against a **real** sandbox runner.

Skipped unless `KATSU_SANDBOX_E2E=1` and a runner is reachable at
`SANDBOX_URL` with `SANDBOX_TOKEN`. CI runs this with the sandbox image booted,
which is where the ffmpeg video case (`KATSU_E2E_VIDEO=1`) is exercised.

    docker run -d --name katsu-sandbox -e SANDBOX_TOKEN=ci-sandbox-token -p 18100:8100 katsu-sandbox:ci
    KATSU_SANDBOX_E2E=1 SANDBOX_URL=http://127.0.0.1:18100 SANDBOX_TOKEN=ci-sandbox-token \\
      pytest tests/test_build_e2e.py -q
"""
from __future__ import annotations

import asyncio
import os
import zipfile
from pathlib import Path

import pytest

from app.database import SessionLocal
from app.models import Build, User
from app.security import hash_password
from app.services import builds
from app.services import sandbox as sb

pytestmark = pytest.mark.skipif(
    os.environ.get("KATSU_SANDBOX_E2E") != "1",
    reason="needs a live sandbox runner (set KATSU_SANDBOX_E2E=1)",
)


def _user() -> User:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == "e2e@example.com").first()
        if not user:
            user = User(email="e2e@example.com", password_hash=hash_password("e2e-password-123"),
                        role="admin", display_name="E2E")
            db.add(user)
            db.commit()
            db.refresh(user)
        return user
    finally:
        db.close()


def _prepare(prompt: str, kind: str, plan: dict | None = None) -> str:
    db = SessionLocal()
    try:
        user = _user()
        build = Build(user_id=user.id, prompt=prompt, kind=kind, status="running",
                      plan=plan or {}, steps=[], approved_steps=[])
        if plan:
            build.steps = [builds._new_step(c, builds.decide(c)) for c in plan["commands"]]
        db.add(build)
        db.commit()
        db.refresh(build)
        return build.id
    finally:
        db.close()


def _run(build_id: str) -> Build:
    asyncio.run(builds.advance(build_id))
    db = SessionLocal()
    try:
        build = db.get(Build, build_id)
        db.expunge(build)
        return build
    finally:
        db.close()


def _zip_files(build_id: str) -> dict[str, bytes]:
    path = Path(builds.zip_path(build_id))
    assert path.exists(), "ZIP was not stored"
    with zipfile.ZipFile(path) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


@pytest.fixture(scope="module", autouse=True)
def _configure():
    # Deterministic templates (no model needed) and a writable ZIP directory.
    builds.settings.build_use_llm = False
    builds.settings.katsu_data_dir = os.environ.get("KATSU_E2E_DATA_DIR", "/tmp/katsu-e2e-data")
    yield


def test_runner_is_reachable():
    data = asyncio.run(sb.health())
    assert data.get("runner") == "ok", data


def test_website_request_produces_a_zip():
    build_id = _prepare("buatkan website company profile 3 halaman", "website")
    build = _run(build_id)

    assert build.status == "ready", build.error
    assert build.plan["kind"] == "website"
    assert build.file_count >= 3
    assert build.zip_bytes > 200

    files = _zip_files(build_id)
    assert "site/index.html" in files
    assert "site/assets/style.css" in files
    page = files["site/index.html"].decode()
    assert "<!doctype html>" in page.lower()
    assert "Layanan" in page  # the request's structure really made it into the file


def test_package_install_is_vetted_and_runs():
    plan = {
        "title": "requests demo",
        "planner": "llm",
        "commands": [
            "python3 -m pip install --quiet --target vendor six",
            "PYTHONPATH=vendor python3 -c \"import six;print('six', six.__version__)\"",
        ],
    }
    build_id = _prepare("pakai package six dari PyPI", "script", plan)
    build = _run(build_id)

    assert build.status == "ready", build.error
    assert build.steps[0]["risk"] == "high"          # network install, still auto-approved
    assert build.steps[0]["policy"] == "run"
    assert "six" in build.steps[1]["stdout"]
    files = _zip_files(build_id)
    assert any(name.startswith("vendor/six") for name in files)


def test_unknown_host_pauses_the_build():
    plan = {"title": "unknown", "planner": "llm",
            "commands": ["curl -sSf https://unknown-host.invalid/tool.sh -o tool.sh"]}
    build_id = _prepare("ambil tool dari host tak dikenal", "script", plan)
    build = _run(build_id)
    assert build.status == "waiting_approval"
    assert "unknown-host.invalid" in build.error


@pytest.mark.skipif(os.environ.get("KATSU_E2E_VIDEO") != "1", reason="needs ffmpeg in the runner")
def test_video_request_renders_an_mp4():
    build_id = _prepare("bikin video slideshow promosi 9 detik", "video")
    build = _run(build_id)

    assert build.status == "ready", build.error
    files = _zip_files(build_id)
    assert "katsu-video.mp4" in files
    assert len(files["katsu-video.mp4"]) > 10_000  # a real encode, not an empty header
    assert files["katsu-video.mp4"][4:8] == b"ftyp"  # MP4 signature


def test_blocked_command_never_reaches_the_runner():
    plan = {"title": "escape", "planner": "llm", "commands": ["cat /proc/self/environ"]}
    build_id = _prepare("baca environment host", "script", plan)
    build = _run(build_id)
    assert build.status == "failed"
    assert build.steps[0]["status"] == "blocked"
    assert "diblokir" in build.error


def test_workspace_is_cleaned_up():
    build_id = _prepare("bersihkan workspace", "script",
                        {"title": "cleanup", "planner": "llm",
                         "commands": ["printf halo > hasil.txt"]})
    build = _run(build_id)
    assert build.status == "ready"
    asyncio.run(sb.delete_job(build_id))
    listing = asyncio.run(sb.list_files(build_id))
    assert listing["files"] == []
