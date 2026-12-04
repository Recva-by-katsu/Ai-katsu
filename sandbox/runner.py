"""Katsu AI sandbox runner.

Executes shell commands inside ``/workspace/<job_id>`` and can hand the whole
workspace back as a ZIP. This process has no access to the host filesystem, the
Docker socket, the database or the application secrets — only the shared
``SANDBOX_TOKEN`` used by the backend.

Endpoints (all require ``X-Sandbox-Token`` except ``/health``):

    GET    /health                  tool inventory + version
    POST   /jobs/{job}/exec         run a command, returns exit code + output
    POST   /jobs/{job}/files        upload a file into the workspace
    GET    /jobs/{job}/files        list workspace files
    GET    /jobs/{job}/archive      download the workspace as a ZIP
    DELETE /jobs/{job}              wipe the workspace

Guardrails: validated job ids, capped output, timeouts, a concurrent-exec
semaphore and a denied-pattern list (defence in depth — the backend also
classifies commands before calling us).
"""
from __future__ import annotations

import asyncio
import io
import os
import re
import shutil
import time
import zipfile
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

TOKEN = os.environ.get("SANDBOX_TOKEN", "")
WORKSPACE = Path(os.environ.get("SANDBOX_WORKSPACE", "/workspace")).resolve()
MAX_OUTPUT_BYTES = int(os.environ.get("SANDBOX_MAX_OUTPUT_BYTES", str(200_000)))
MAX_UPLOAD_BYTES = int(os.environ.get("SANDBOX_MAX_UPLOAD_MB", "25")) * 1024 * 1024
MAX_ARCHIVE_BYTES = int(os.environ.get("SANDBOX_MAX_ARCHIVE_MB", "500")) * 1024 * 1024
DEFAULT_TIMEOUT = int(os.environ.get("SANDBOX_DEFAULT_TIMEOUT", "120"))
MAX_TIMEOUT = int(os.environ.get("SANDBOX_MAX_TIMEOUT", "600"))
CONCURRENCY = int(os.environ.get("SANDBOX_CONCURRENCY", "2"))

JOB_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# Anything that would let a command escape the sandbox container's intent.
DENIED_PATTERNS = [
    r"\bdocker\b", r"\bpodman\b", r"\bsystemctl\b", r"\bservice\s+\w+\s+(start|stop)\b",
    r"\bmount\b", r"\bumount\b", r"/proc/", r"/sys/", r"/dev/(?!null|stdout|stderr|zero)\w",
    r"\bnsenter\b", r"\bunshare\b", r"\binsmod\b", r"\bmodprobe\b",
    r"\biptables\b", r"\bnft\b", r"\bssh\b", r"\bscp\b", r"\bsocat\b",
    r"\bchmod\s+(-R\s+)?777\s+/", r"\bchown\s+(-R\s+)?\w+\s+/",
]
DENY_RE = re.compile("|".join(DENIED_PATTERNS))

app = FastAPI(title="Katsu AI sandbox runner", version="1.0.0")
_semaphore = asyncio.Semaphore(max(1, CONCURRENCY))


def require_token(x_sandbox_token: str = Header(default="")) -> None:
    if not TOKEN:
        raise HTTPException(status_code=503, detail="SANDBOX_TOKEN is not configured")
    if x_sandbox_token != TOKEN:
        raise HTTPException(status_code=401, detail="Invalid sandbox token")


def job_dir(job: str, create: bool = True) -> Path:
    if not JOB_RE.match(job or ""):
        raise HTTPException(status_code=400, detail="Invalid job id")
    path = (WORKSPACE / job).resolve()
    if not str(path).startswith(str(WORKSPACE)):
        raise HTTPException(status_code=400, detail="Invalid job id")
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


class ExecRequest(BaseModel):
    cmd: str = Field(min_length=1, max_length=8000)
    timeout: int = Field(default=DEFAULT_TIMEOUT, ge=1, le=MAX_TIMEOUT)


@app.get("/health")
def health():
    def version(cmd: list[str]) -> str:
        try:
            import subprocess

            out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            return (out.stdout or out.stderr).splitlines()[0][:80]
        except Exception:  # noqa: BLE001
            return "unavailable"

    return {
        "status": "ok",
        "workspace": str(WORKSPACE),
        "tools": {
            "python": version(["python", "--version"]),
            "node": version(["node", "--version"]),
            "npm": version(["npm", "--version"]),
            "ffmpeg": version(["ffmpeg", "-version"]),
            "git": version(["git", "--version"]),
            "zip": version(["zip", "-v"]),
        },
    }


@app.post("/jobs/{job}/exec", dependencies=[Depends(require_token)])
async def exec_command(job: str, payload: ExecRequest):
    if DENY_RE.search(payload.cmd):
        raise HTTPException(
            status_code=400,
            detail="Command rejected by the sandbox policy (container escape or host access).",
        )
    cwd = job_dir(job)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(cwd),
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "CI": "1",
        "npm_config_update_notifier": "false",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    started = time.time()
    async with _semaphore:
        proc = await asyncio.create_subprocess_shell(
            payload.cmd,
            cwd=str(cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # Own process group: on timeout we kill the whole tree, otherwise
            # `npm install`-style children would keep running in the background.
            start_new_session=True,
        )
        async def capture(stream):
            data = bytearray()
            truncated = False
            while chunk := await stream.read(65536):
                remaining = max(0, MAX_OUTPUT_BYTES - len(data))
                data.extend(chunk[:remaining])
                truncated |= len(chunk) > remaining
            return bytes(data).decode("utf-8", errors="replace"), truncated

        readers = [asyncio.create_task(capture(proc.stdout)), asyncio.create_task(capture(proc.stderr))]
        completed = asyncio.gather(proc.wait(), *readers)
        try:
            _, (stdout, cut_out), (stderr, cut_err) = await asyncio.wait_for(
                asyncio.shield(completed), timeout=payload.timeout
            )
            timed_out = False
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, 9)
            except ProcessLookupError:
                pass
            _, (stdout, cut_out), (stderr, cut_err) = await completed
            timed_out = True

    return {
        "exit_code": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "truncated": cut_out or cut_err,
        "timed_out": timed_out,
        "duration_ms": int((time.time() - started) * 1000),
    }


@app.post("/jobs/{job}/files", dependencies=[Depends(require_token)])
async def upload_file(job: str, file: UploadFile = File(...)):
    cwd = job_dir(job)
    name = Path(file.filename or "upload.bin").name  # strip any path components
    if not name or name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid filename")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large for the sandbox")
    (cwd / name).write_bytes(data)
    return {"name": name, "bytes": len(data)}


@app.get("/jobs/{job}/files", dependencies=[Depends(require_token)])
def list_files(job: str):
    cwd = job_dir(job, create=False)
    items = []
    if not cwd.is_dir():
        return {"job": job, "count": 0, "files": []}
    for p in sorted(cwd.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        items.append({"path": str(p.relative_to(cwd)), "bytes": p.stat().st_size})
    return {"job": job, "count": len(items), "files": items[:500]}


@app.get("/jobs/{job}/archive", dependencies=[Depends(require_token)])
def archive(job: str):
    cwd = job_dir(job, create=False)
    files = []
    total = 0
    if cwd.is_dir():
        for p in sorted(cwd.rglob("*")):
            # Symlinks are skipped: a project should ship real files, and this
            # keeps the archive tied to the workspace directory.
            if p.is_symlink() or not p.is_file() or p.name == ".katsu-archive.zip":
                continue
            total += p.stat().st_size
            if total > MAX_ARCHIVE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Workspace exceeds {MAX_ARCHIVE_BYTES // (1024 * 1024)} MB — clean it up first",
                )
            files.append(p)
    if not files:
        raise HTTPException(status_code=404, detail="Workspace is empty — nothing to archive")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, p.relative_to(cwd))
    data = buf.getvalue()
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{job}.zip"'},
    )


@app.delete("/jobs/{job}", dependencies=[Depends(require_token)])
def delete_job(job: str):
    cwd = job_dir(job, create=False)
    shutil.rmtree(cwd, ignore_errors=True)
    return Response(status_code=204)
