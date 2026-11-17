"""AI builder: turn a request into a real project on disk, delivered as a ZIP.

A user writes "buatkan website company profile 3 halaman". The builder:

1. **plans** — asks the local model for a short command list; if no model is
   available it falls back to a deterministic template (website / video / script)
   so the feature still works on a box with no model pulled.
2. **vets + runs** every command inside the sandbox container
   (`services/sandbox.py`). Safe commands (and package installs from allow-listed
   hosts such as PyPI/npm/GitHub) run immediately — that is the operator's
   "kalau aman langsung install aja" rule. Commands that reach an unknown host,
   or pipe a remote script into a shell, **pause the build** until an admin
   approves them. Blocked commands (docker/mount/ssh/sudo/...) never run.
3. **delivers** — the workspace is archived and stored as a ZIP the user can
   download from the dashboard, the API, or receive directly in Telegram.

This module is the orchestrator; it never executes anything itself.
"""
from __future__ import annotations

import asyncio
import base64
import html
import json
import re
import shlex
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..config import get_settings
from ..database import SessionLocal
from ..deps import audit
from ..models import Build, User
from . import sandbox as sb
from .providers import OllamaAdapter

settings = get_settings()

# Serialise builds: the sandbox already limits concurrency, and a 4 vCPU box
# must keep answering chat while a project is being built.
_BUILD_SEM = asyncio.Semaphore(1)
# Strong references so background tasks are not garbage-collected mid-flight.
_TASKS: set[asyncio.Task] = set()

PIPE_TO_SHELL = re.compile(r"(curl|wget)[^|;&]*\|\s*(ba|z|da)?sh\b")
MAX_CMD_CHARS = sb.MAX_CMD_CHARS
MAX_LOG_CHARS = 4000
KINDS = ("auto", "website", "video", "script")
VIDEO_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


# ---------------------------------------------------------------------------
# Policy: what may run without a human
# ---------------------------------------------------------------------------
@dataclass
class Decision:
    action: str            # run | review | block
    level: str = "low"
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"action": self.action, "level": self.level, "reasons": self.reasons}


def decide(cmd: str) -> Decision:
    """Auto-run safe commands, block escapes, queue anything unknown."""
    verdict = sb.assess_command(cmd)
    if verdict.blocked:
        return Decision("block", "blocked", verdict.reasons)

    if PIPE_TO_SHELL.search(cmd or ""):
        return Decision("review", "high", ["script remote dipipe ke shell — butuh persetujuan admin"])

    unknown = sb.untrusted_hosts(cmd)
    if unknown:
        return Decision(
            "review",
            "high",
            [f"host di luar daftar aman: {', '.join(unknown)} — menunggu persetujuan admin"],
        )

    if not settings.sandbox_auto_approve:
        return Decision("review", verdict.level, ["auto-approve dimatikan (SANDBOX_AUTO_APPROVE=false)"])

    return Decision("run", verdict.level, verdict.reasons)


# ---------------------------------------------------------------------------
# Helpers used by the templates
# ---------------------------------------------------------------------------
def _b64_write(path: str, content: str) -> str:
    """Write a file without any shell-quoting risk (content travels as base64)."""
    payload = base64.b64encode(content.encode("utf-8")).decode("ascii")
    safe_path = re.sub(r"[^A-Za-z0-9._/-]", "", path)
    parent = safe_path.rsplit("/", 1)[0] if "/" in safe_path else ""
    mkdir = f"mkdir -p {shlex.quote(parent)} && " if parent else ""
    return f"{mkdir}printf '%s' '{payload}' | base64 -d > {shlex.quote(safe_path)}"


def _ff_text(text: str) -> str:
    """Escape a string for ffmpeg's drawtext filter."""
    out = text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "")
    out = out.replace("%", "\\%").replace("[", "(").replace("]", ")")
    out = out.replace("\n", " ").replace(",", "\\,")
    return out.strip()


def _short(prompt: str, limit: int = 70) -> str:
    one_line = " ".join((prompt or "").split())
    return one_line[:limit] or "Katsu build"


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------
def _website_plan(prompt: str) -> dict:
    title = _short(prompt, 60)
    headline = html.escape(_short(prompt, 90))
    body = (
        "<!doctype html>\n<html lang=\"id\">\n<head>\n"
        "  <meta charset=\"utf-8\">\n"
        "  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"  <title>{headline}</title>\n"
        "  <link rel=\"stylesheet\" href=\"assets/style.css\">\n</head>\n<body>\n"
        "  <header class=\"nav\">\n"
        f"    <strong>{headline}</strong>\n"
        "    <nav><a href=\"#layanan\">Layanan</a><a href=\"#tentang\">Tentang</a>"
        "<a href=\"#kontak\">Kontak</a></nav>\n"
        "  </header>\n"
        "  <main>\n"
        f"    <section class=\"hero\"><h1>{headline}</h1>\n"
        "      <p>Dibangun otomatis oleh Katsu AI Builder di dalam sandbox VPS.</p>\n"
        "      <a class=\"cta\" href=\"#kontak\">Hubungi kami</a></section>\n"
        "    <section id=\"layanan\"><h2>Layanan</h2>\n"
        "      <div class=\"cards\">\n"
        "        <article><h3>Konsultasi</h3><p>Diskusi kebutuhan dan ruang lingkup.</p></article>\n"
        "        <article><h3>Implementasi</h3><p>Pengerjaan, uji, dan serah terima.</p></article>\n"
        "        <article><h3>Perawatan</h3><p>Pemantauan dan perbaikan berkala.</p></article>\n"
        "      </div></section>\n"
        "    <section id=\"tentang\"><h2>Tentang</h2>\n"
        f"      <p>{headline}</p></section>\n"
        "    <section id=\"kontak\"><h2>Kontak</h2>\n"
        "      <p>Email: hello@example.com</p></section>\n"
        "  </main>\n"
        "  <footer><p>&copy; " + str(datetime.now(timezone.utc).year) + " — dibuat oleh Katsu AI.</p></footer>\n"
        "</body>\n</html>\n"
    )
    css = (
        ":root{--bg:#0b0f14;--fg:#e8eef5;--dim:#93a4b8;--accent:#4da3ff}\n"
        "*{box-sizing:border-box}\n"
        "body{margin:0;background:var(--bg);color:var(--fg);"
        "font-family:system-ui,-apple-system,'Segoe UI',sans-serif;line-height:1.6}\n"
        ".nav{display:flex;justify-content:space-between;align-items:center;"
        "padding:18px 6vw;border-bottom:1px solid #1e2a36;position:sticky;top:0;"
        "background:rgba(11,15,20,.9);backdrop-filter:blur(8px)}\n"
        ".nav nav a{color:var(--dim);text-decoration:none;margin-left:18px}\n"
        ".nav nav a:hover{color:var(--fg)}\n"
        "main{max-width:960px;margin:0 auto;padding:0 6vw}\n"
        ".hero{padding:14vh 0 8vh}\n"
        ".hero h1{font-size:clamp(2rem,5vw,3.4rem);margin:0 0 12px}\n"
        ".hero p{color:var(--dim);max-width:52ch}\n"
        ".cta{display:inline-block;margin-top:22px;padding:12px 22px;border-radius:10px;"
        "background:var(--accent);color:#04121f;font-weight:600;text-decoration:none}\n"
        "section{padding:6vh 0;border-top:1px solid #16212c}\n"
        "h2{font-size:1.6rem}\n"
        ".cards{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(220px,1fr))}\n"
        ".cards article{background:#111a23;border:1px solid #1e2a36;border-radius:14px;padding:18px}\n"
        "footer{padding:4vh 6vw;color:var(--dim);border-top:1px solid #16212c;font-size:.9rem}\n"
    )
    readme = (
        f"# {title}\n\nDibuat otomatis oleh Katsu AI Builder dari permintaan:\n\n"
        f"> {prompt.strip()}\n\n"
        "Buka `site/index.html` di browser, atau sajikan dengan:\n\n"
        "```bash\ncd site && python3 -m http.server 8080\n```\n"
    )
    return {
        "title": title,
        "planner": "template",
        "kind": "website",
        "commands": [
            "mkdir -p site/assets",
            _b64_write("site/index.html", body),
            _b64_write("site/assets/style.css", css),
            _b64_write("README.md", readme),
            "ls -R site",
        ],
    }


def _video_plan(prompt: str) -> dict:
    title = _short(prompt, 55)
    slides = [
        ("Katsu AI", title, "0x1b2b44"),
        ("Dibuat di VPS", "render ffmpeg · sandbox terisolasi", "0x14304a"),
        ("Selesai", "video ini dikirim sebagai ZIP", "0x1f3d2f"),
    ]
    commands = [
        f"test -f {VIDEO_FONT} && echo font-ok || (echo 'font DejaVu tidak ada' >&2; exit 3)",
        "mkdir -p frames",
    ]
    for i, (head, sub, colour) in enumerate(slides, start=1):
        head_e, sub_e = _ff_text(head), _ff_text(sub)
        draw = (
            f"drawtext=fontfile={VIDEO_FONT}:text='{head_e}':fontcolor=white:fontsize=64:"
            "x=(w-text_w)/2:y=(h-text_h)/2-60,"
            f"drawtext=fontfile={VIDEO_FONT}:text='{sub_e}':fontcolor=white@0.75:fontsize=30:"
            "x=(w-text_w)/2:y=(h-text_h)/2+40"
        )
        commands.append(
            f"ffmpeg -y -loglevel error -f lavfi -i color=c={colour}:s=1280x720 "
            f"-frames:v 1 -vf \"{draw}\" frames/slide{i}.png"
        )
    playlist = "".join(f"file 'slide{i}.png'\nduration 3\n" for i in (1, 2, 3)) + "file 'slide3.png'\n"
    commands += [
        _b64_write("frames/list.txt", playlist),
        "ffmpeg -y -loglevel error -f concat -safe 0 -i frames/list.txt "
        "-vf \"fps=25,format=yuv420p\" -movflags +faststart katsu-video.mp4",
        "ls -lh katsu-video.mp4 frames",
    ]
    return {
        "title": f"Video — {title}",
        "planner": "template",
        "kind": "video",
        "commands": commands,
    }


def _script_plan(prompt: str) -> dict:
    title = _short(prompt, 55)
    main_py = (
        "#!/usr/bin/env python3\n"
        '"""Starter script generated by Katsu AI Builder."""\n\n'
        f"GOAL = {prompt.strip()!r}\n\n\n"
        "def main() -> None:\n"
        '    print("Tujuan:", GOAL)\n'
        '    print("TODO: implementasi ada di sini.")\n\n\n'
        'if __name__ == "__main__":\n'
        "    main()\n"
    )
    return {
        "title": title,
        "planner": "template",
        "kind": "script",
        "commands": [
            _b64_write("main.py", main_py),
            _b64_write("README.md", f"# {title}\n\nJalankan: `python3 main.py`\n"),
            "python3 main.py",
        ],
    }


TEMPLATES = {"website": _website_plan, "video": _video_plan, "script": _script_plan, "auto": _website_plan}


def template_plan(prompt: str, kind: str) -> dict:
    return TEMPLATES.get(kind, _website_plan)(prompt)


def _guess_kind(prompt: str) -> str:
    text = (prompt or "").lower()
    if any(w in text for w in ("video", "ffmpeg", "mp4", "film", "slideshow")):
        return "video"
    if any(w in text for w in ("website", "situs", "landing", "web", "html", "portfolio", "company profile")):
        return "website"
    return "script"


def _llm_messages(prompt: str, kind: str, max_steps: int) -> list[dict]:
    system = (
        "You are Katsu AI Builder, a planner that turns a request into shell commands run "
        "inside a Linux sandbox container (Debian, python3, node/npm, ffmpeg, git, zip).\n"
        "Rules:\n"
        "- Reply with ONE JSON object and nothing else: "
        '{"title": "...", "commands": ["...", "..."]}\n'
        f"- At most {max_steps} commands, each a single shell line under 2000 characters.\n"
        "- Work only inside the current directory (the job workspace). Never use sudo, "
        "docker, systemctl, mount, ssh or absolute system paths.\n"
        "- Write files with: printf '%s' '<base64>' | base64 -d > path  (base64 of UTF-8 text).\n"
        "- Installing packages is allowed (pip/npm) and will be vetted automatically.\n"
        f"- The project must be a working {kind if kind != 'auto' else 'small deliverable'} "
        "when the last command finishes. Keep it minimal and self-contained.\n"
        "- Reply in the language of the request for user-facing text."
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt.strip()},
    ]


def _parse_plan(text: str, max_steps: int) -> dict | None:
    if not text:
        return None
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    commands = data.get("commands")
    if not isinstance(commands, list):
        return None
    clean: list[str] = []
    for cmd in commands[:max_steps]:
        if isinstance(cmd, str) and cmd.strip() and len(cmd) <= MAX_CMD_CHARS:
            clean.append(cmd.strip())
    if not clean:
        return None
    return {
        "title": _short(str(data.get("title") or ""), 80) or "AI build",
        "planner": "llm",
        "commands": clean,
    }


async def build_plan(prompt: str, kind: str) -> dict:
    """LLM plan when possible, deterministic template as the safety net."""
    resolved = kind if kind in ("website", "video", "script") else _guess_kind(prompt)
    if settings.build_use_llm:
        try:
            adapter = OllamaAdapter()
            result = await adapter.chat(
                _llm_messages(prompt, resolved, settings.build_max_steps),
                temperature=0.2,
            )
            parsed = _parse_plan(result.get("content", ""), settings.build_max_steps)
            if parsed:
                parsed["kind"] = resolved
                return parsed
        except Exception:  # noqa: BLE001 - no model / timeout -> template
            pass
    plan = template_plan(prompt, resolved)
    plan["kind"] = resolved
    return plan


# ---------------------------------------------------------------------------
# Creation (shared by the REST API and Telegram)
# ---------------------------------------------------------------------------
def daily_count(db: Session, user_id: str) -> int:
    from sqlalchemy import func
    from datetime import timedelta

    since = _now() - timedelta(days=1)
    return (
        db.query(func.count(Build.id))
        .filter(Build.user_id == user_id, Build.created_at >= since)
        .scalar()
        or 0
    )


def can_create(db: Session, user: User) -> tuple[bool, str, int]:
    """Same rules for every entry point (dashboard, API, Telegram).

    Returns ``(allowed, reason, http_status)`` so callers don't have to guess
    the status code from the message text.
    """
    if not settings.build_enabled:
        return False, "Builder dinonaktifkan (BUILD_ENABLED=false).", 503
    if not sb.enabled():
        return False, "Sandbox belum aktif — isi SANDBOX_TOKEN di .env lalu restart backend.", 503
    if daily_count(db, user.id) >= settings.build_daily_limit:
        return False, f"Kuota build harian habis ({settings.build_daily_limit} build/24 jam).", 429
    return True, "", 200


def create(db: Session, user: User, prompt: str, kind: str = "auto") -> Build:
    build = Build(
        user_id=user.id,
        prompt=prompt.strip(),
        kind=kind if kind in KINDS else "auto",
        status="queued",
        plan={},
        steps=[],
        approved_steps=[],
    )
    db.add(build)
    db.commit()
    db.refresh(build)
    start(build.id)
    return build


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def zip_dir() -> Path:
    path = Path(settings.katsu_data_dir) / "builds"
    path.mkdir(parents=True, exist_ok=True)
    return path


def zip_path(build_id: str) -> Path:
    return zip_dir() / f"{build_id}.zip"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _save(db: Session, build: Build) -> None:
    # JSON columns are mutated in place; without flag_modified SQLAlchemy would
    # compare the list to itself and skip the UPDATE.
    for column in ("steps", "plan", "approved_steps"):
        flag_modified(build, column)
    build.updated_at = _now()
    db.add(build)
    db.commit()


def _set_status(build: Build, status: str, error: str = "") -> None:
    build.status = status
    build.error = error or ""
    if status in ("ready", "failed", "cancelled"):
        build.finished_at = _now()


def _new_step(cmd: str, decision: Decision) -> dict:
    return {
        "cmd": cmd,
        "risk": decision.level,
        "policy": decision.action,
        "reasons": decision.reasons,
        "status": "pending",
        "exit_code": None,
        "stdout": "",
        "stderr": "",
        "duration_ms": 0,
    }


async def _deliver(db: Session, build: Build) -> None:
    """Archive the workspace, store the ZIP and mark the build ready."""
    data = await sb.archive(build.id)
    limit = settings.build_max_zip_mb * 1024 * 1024
    if len(data) > limit:
        _set_status(build, "failed", f"hasil ZIP {len(data) // (1024 * 1024)} MB melebihi batas {settings.build_max_zip_mb} MB")
        _save(db, build)
        return
    target = zip_path(build.id)
    target.write_bytes(data)
    files = await sb.list_files(build.id)
    build.zip_name = f"{(build.title or 'katsu-build')[:60]}.zip"
    build.zip_bytes = len(data)
    build.file_count = int(files.get("count", 0) or 0)
    _set_status(build, "ready")
    _save(db, build)
    # The ZIP is the deliverable and it is stored on the data volume, so the
    # container workspace can go — otherwise the sandbox volume grows forever.
    try:
        await sb.delete_job(build.id)
    except Exception:  # noqa: BLE001 - cleanup is best effort
        pass


async def advance(build_id: str) -> None:
    """Run the plan until it finishes, fails, or needs an admin decision."""
    db = SessionLocal()
    try:
        build = db.get(Build, build_id)
        if not build or build.status in ("cancelled", "ready", "failed"):
            return

        if not build.plan or not build.plan.get("commands"):
            _set_status(build, "planning")
            _save(db, build)
            plan = await build_plan(build.prompt, build.kind)
            build.plan = plan
            build.title = build.title or plan.get("title", "")[:200]
            build.steps = [_new_step(c, decide(c)) for c in plan["commands"]]
            build.approved_steps = build.approved_steps or []
            _set_status(build, "running")
            _save(db, build)

        steps = list(build.steps or [])
        for index, step in enumerate(steps):
            try:
                db.refresh(build)
            except Exception:  # noqa: BLE001 - the user deleted the build mid-run
                return
            if build.status == "cancelled":
                return
            if step.get("status") not in ("pending", "review"):
                continue

            decision = decide(step["cmd"])
            if decision.action == "block":
                step.update(status="blocked", policy="block", reasons=decision.reasons)
                audit(db, build.user_id, "build.exec.blocked",
                      f"{build.id} {step['cmd'][:120]}")
                build.steps = steps
                _set_status(build, "failed", "perintah diblokir: " + "; ".join(decision.reasons))
                _save(db, build)
                await sb.delete_job(build.id)
                return

            if decision.action == "review" and index not in (build.approved_steps or []):
                step.update(status="review", policy="review", risk=decision.level, reasons=decision.reasons)
                build.steps = steps
                _set_status(build, "waiting_approval", "; ".join(decision.reasons))
                _save(db, build)
                return

            step.update(status="running", policy="run", risk=decision.level, reasons=decision.reasons)
            build.steps = steps
            _save(db, build)

            try:
                result = await sb.exec_command(build.id, step["cmd"], settings.build_step_timeout)
            except sb.SandboxError as exc:
                step.update(status="failed", stderr=str(exc)[:MAX_LOG_CHARS])
                build.steps = steps
                _set_status(build, "failed", str(exc)[:500])
                _save(db, build)
                return

            audit(db, build.user_id, "build.exec",
                  f"{build.id} [{step['risk']}] {step['cmd'][:120]} [{result.get('exit_code')}]")
            step.update(
                status="ok" if int(result.get("exit_code", 0) or 0) == 0 else "failed",
                exit_code=int(result.get("exit_code", 0) or 0),
                stdout=(result.get("stdout") or "")[:MAX_LOG_CHARS],
                stderr=(result.get("stderr") or "")[:MAX_LOG_CHARS],
                duration_ms=int(result.get("duration_ms", 0) or 0),
            )
            build.steps = steps
            if step["status"] == "failed":
                tail = (step["stderr"] or step["stdout"] or "").strip().splitlines()[-3:]
                _set_status(build, "failed", f"command gagal (exit {step['exit_code']}): " + " | ".join(tail)[:400])
                _save(db, build)
                return
            _save(db, build)

        try:
            await _deliver(db, build)
        except sb.SandboxError as exc:
            # e.g. the plan produced no files at all: nothing to archive.
            _set_status(build, "failed", f"tidak ada hasil untuk di-ZIP: {exc}")
            _save(db, build)
    finally:
        db.close()


def start(build_id: str) -> None:
    """Schedule a build in the background (used by the API and Telegram)."""

    async def runner() -> None:
        async with _BUILD_SEM:
            await advance(build_id)

    coro = runner()
    try:
        task = asyncio.create_task(coro)
    except RuntimeError:
        # Called from a sync context (threadpool): close the coroutine instead of
        # leaking it, and mark the build so it never sits at "queued" forever.
        coro.close()
        _set_status_queued_message(build_id)
        return
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def _set_status_queued_message(build_id: str) -> None:
    db = SessionLocal()
    try:
        build = db.get(Build, build_id)
        if build and build.status == "queued":
            _set_status(build, "failed", "tidak ada event loop untuk menjalankan build")
            _save(db, build)
    finally:
        db.close()


async def run_now(build_id: str) -> None:
    async with _BUILD_SEM:
        await advance(build_id)


def approve(db: Session, build: Build) -> bool:
    """Clear the reviewed step(s) so the build can continue."""
    approved = list(build.approved_steps or [])
    changed = False
    for index, step in enumerate(build.steps or []):
        if step.get("status") == "review":
            approved.append(index)
            step["status"] = "pending"
            changed = True
    if changed:
        build.approved_steps = approved
        build.status = "running"
        _save(db, build)
    return changed


def cancel(db: Session, build: Build) -> None:
    _set_status(build, "cancelled")
    _save(db, build)


def recover_stale(db: Session) -> int:
    """Mark builds interrupted by a restart as failed instead of 'running' forever."""
    stale = [
        b for b in db.query(Build).filter(Build.status.in_(["queued", "planning", "running"])).all()
    ]
    for build in stale:
        _set_status(build, "failed", "terputus karena backend restart — jalankan ulang build")
    if stale:
        db.commit()
    return len(stale)


def serialize(build: Build, include_steps: bool = True) -> dict:
    data = {
        "id": build.id,
        "title": build.title or "",
        "prompt": build.prompt,
        "kind": build.kind,
        "status": build.status,
        "error": build.error or "",
        "planner": (build.plan or {}).get("planner", ""),
        "zip_name": build.zip_name or "",
        "zip_bytes": build.zip_bytes or 0,
        "file_count": build.file_count or 0,
        "created_at": build.created_at.isoformat() if build.created_at else None,
        "finished_at": build.finished_at.isoformat() if build.finished_at else None,
        "download_url": f"/v1/builds/{build.id}/download" if build.status == "ready" else "",
    }
    if include_steps:
        data["steps"] = build.steps or []
    return data
