"""Client for the isolated sandbox runner + command vetting.

The AI is allowed to *build* things (websites, scripts, videos, zips) inside a
throw-away container. Two rules keep that safe:

1. Every command is vetted **before** it runs (:func:`assess_command`). Anything
   that reaches outside the job workspace, escalates privileges or pipes a
   remote script straight into a shell is blocked or flagged for the operator.
2. The runner itself enforces the same idea: token-only API, one directory per
   job, no host mounts, output cap, timeout and a concurrency limit.

External sources (GitHub, PyPI, npm) are allowed because the operator asked for
"install whatever is needed" -- but only after vetting, and the caller sees the
reason string so the decision is auditable.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

import httpx

from ..config import get_settings

settings = get_settings()

MAX_CMD_CHARS = 4000
MAX_STORED_OUTPUT = 20000


class SandboxError(RuntimeError):
    """Raised when the runner is unreachable or returns an error."""


# ---------------------------------------------------------------------------
# Vetting
# ---------------------------------------------------------------------------
# Blocked outright: privilege escalation, container/host escape, or writes that
# would break the runner itself. None of these are needed to build a project.
BLOCKED_PATTERNS: list[tuple[str, str]] = [
    (r"\bdocker\b", "docker CLI tidak tersedia di sandbox (dilarang)"),
    (r"\bpodman\b", "podman dilarang di sandbox"),
    (r"\bsystemctl\b|\bservice\s+\w+\s+(start|stop|restart)\b", "tidak boleh mengatur service host"),
    (r"\bmount\b|\bumount\b", "mount filesystem dilarang"),
    (r"/proc/|/sys/|/dev/(?!null|zero|stdout|stderr|stdin)", "akses /proc, /sys, /dev dilarang"),
    (r"\bnsenter\b|\bunshare\b", "namespace escape dilarang"),
    (r"\binsmod\b|\bmodprobe\b", "kernel module dilarang"),
    (r"\biptables\b|\bnft\b", "manipulasi firewall dilarang"),
    (r"\bssh\b|\bscp\b|\bsftp\b", "koneksi SSH keluar dilarang"),
    (r"\bsudo\b|\bsu\s+-", "eskalasi privilege dilarang"),
    (r"chmod\s+(-R\s+)?777\s+/", "chmod 777 pada root dilarang"),
    (r"rm\s+-rf?\s+(/|/\*|/etc|/usr|/var|/home|~)\s*($|[;&|])", "penghapusan direktori sistem dilarang"),
    (r">\s*/etc/|tee\s+/etc/", "menulis ke /etc dilarang"),
    (r"\buseradd\b|\badduser\b|\bpasswd\b", "manajemen user host dilarang"),
    (r"\bcrontab\b", "crontab host dilarang"),
]

# High risk: allowed only after the operator approves the job (and shown in the
# review panel). Installing/build tools land here when they fetch remote code.
HIGH_RISK_PATTERNS: list[tuple[str, str]] = [
    (r"(curl|wget)[^|;&]*\|\s*(ba|z|da)?sh\b", "script remote dipipe langsung ke shell"),
    (r"\bpip3?\s+install\b|\buv\s+pip\s+install\b", "instal paket Python dari jaringan"),
    (r"\bnpm\s+(i|install|ci)\b|\byarn\s+add\b|\bpnpm\s+add\b", "instal paket npm dari jaringan"),
    (r"\bapt(-get)?\s+install\b|\bapk\s+add\b", "instal paket sistem"),
    (r"\bgit\s+clone\b", "mengambil source code dari repository eksternal"),
    (r"\bcurl\b|\bwget\b", "mengunduh file dari jaringan"),
    (r"\bgo\s+install\b|\bcargo\s+install\b", "build/instal tool dari source"),
    (r"\bffmpeg\b.*\b(rtmp|http)://", "ffmpeg streaming ke alamat eksternal"),
]

MEDIUM_HINTS: list[tuple[str, str]] = [
    (r"\bffmpeg\b|\bffprobe\b", "render/encode media"),
    (r"\bnpx\b|\bvite\b|\bnext\b|\bwebpack\b", "build tool frontend"),
    (r"\bzip\b|\btar\b|\bgunzip\b", "arsip file"),
]

HOST_RE = re.compile(r"https?://([A-Za-z0-9.\-]+)")
# user@host:path — the host part must contain a letter, otherwise values such as
# ffmpeg's "fontcolor=white@0.75:fontsize=30" would look like a remote host.
SCP_RE = re.compile(r"[\w.\-]+@([A-Za-z0-9.\-]*[A-Za-z][A-Za-z0-9.\-]*):")


@dataclass
class Verdict:
    level: str = "low"  # low | medium | high | blocked
    reasons: list[str] = field(default_factory=list)
    appends: list[str] = field(default_factory=list)  # accepted because level == low/medium
    blocked: bool = False
    hosts: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "level": self.level,
            "blocked": self.blocked,
            "reasons": self.reasons,
            "allowed": not self.blocked,
        }


def _hosts_in(cmd: str) -> list[str]:
    hosts = [m.group(1) for m in HOST_RE.finditer(cmd)]
    hosts += [m.group(1) for m in SCP_RE.finditer(cmd)]
    return sorted({h.lower() for h in hosts})


def untrusted_hosts(cmd: str) -> list[str]:
    """Hosts in a command that are not on the allow-list (used by the builder)."""
    return [h for h in _hosts_in(cmd or "") if not _allowed_host(h)]


def _allowed_host(host: str) -> bool:
    allow = [h.lower() for h in settings.sandbox_allow_hosts]
    return any(host == a or host.endswith("." + a) for a in allow)


def assess_command(cmd: str) -> Verdict:
    """Classify one shell command before it is sent to the runner."""
    verdict = Verdict()
    text = (cmd or "").strip()
    if not text:
        verdict.level, verdict.blocked = "blocked", True
        verdict.reasons.append("perintah kosong")
        return verdict
    if len(text) > MAX_CMD_CHARS:
        verdict.level, verdict.blocked = "blocked", True
        verdict.reasons.append(f"perintah terlalu panjang (maks {MAX_CMD_CHARS} karakter)")
        return verdict

    low = text.lower()

    # Blocked: no override, not even with an approved job.
    for pattern, reason in BLOCKED_PATTERNS:
        if re.search(pattern, low):
            verdict.level, verdict.blocked = "blocked", True
            verdict.reasons.append(reason)
            return verdict

    # High risk: needs an approved job.
    for pattern, reason in HIGH_RISK_PATTERNS:
        if re.search(pattern, low):
            verdict.reasons.append(reason)
            verdict.level = "high"

    for pattern, reason in MEDIUM_HINTS:
        if re.search(pattern, low) and verdict.level == "low":
            verdict.reasons.append(reason)
            verdict.level = "medium"

    hosts = _hosts_in(text)
    verdict.hosts = hosts
    unknown = [h for h in hosts if not _allowed_host(h)]
    if unknown:
        verdict.reasons.append(
            "host di luar daftar yang di-vet: " + ", ".join(unknown)
        )
        verdict.level = "high"

    try:
        verdict.appends = shlex.split(text)[:40]
    except ValueError:
        # Unbalanced quotes: not fatal, but it makes the command hard to review.
        verdict.reasons.append("kutip tidak seimbang, perintah sulit diverifikasi")
        verdict.level = "high"

    if not verdict.reasons:
        verdict.reasons.append("tidak ada pola berisiko")
    return verdict


# ---------------------------------------------------------------------------
# Runner client
# ---------------------------------------------------------------------------
def enabled() -> bool:
    return bool(settings.sandbox_enabled and settings.sandbox_token)


def _headers() -> dict:
    return {"X-Sandbox-Token": settings.sandbox_token}


def _url(path: str) -> str:
    return settings.sandbox_url.rstrip("/") + path


async def health() -> dict:
    """Tool inventory from the runner (used by /v1/sandbox/status)."""
    if not enabled():
        return {"enabled": False, "runner": "disabled", "tools": []}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(_url("/health"), headers=_headers())
        if r.status_code != 200:
            return {"enabled": True, "runner": f"http {r.status_code}", "tools": []}
        data = r.json()
        data.update({"enabled": True, "runner": "ok"})
        return data
    except Exception as exc:  # noqa: BLE001 - status endpoint must not 500
        return {"enabled": True, "runner": "unreachable", "tools": [], "error": str(exc)[:200]}


async def exec_command(job_id: str, cmd: str, timeout: int) -> dict:
    if not enabled():
        raise SandboxError("sandbox belum aktif (SANDBOX_TOKEN kosong atau SANDBOX_ENABLED=false)")
    payload = {"cmd": cmd, "timeout": timeout}
    try:
        async with httpx.AsyncClient(timeout=timeout + 30) as client:
            r = await client.post(_url(f"/jobs/{job_id}/exec"), json=payload, headers=_headers())
    except httpx.TimeoutException as exc:
        raise SandboxError("sandbox timeout, proses dihentikan") from exc
    except httpx.HTTPError as exc:
        raise SandboxError(f"sandbox tidak bisa dihubungi: {exc}") from exc
    if r.status_code == 409:
        raise SandboxError("sandbox sibuk (batas percobaan paralel tercapai), coba lagi")
    if r.status_code >= 400:
        detail = ""
        try:
            detail = r.json().get("detail", "")
        except Exception:  # noqa: BLE001
            detail = r.text[:200]
        raise SandboxError(f"sandbox menolak perintah: {detail or r.status_code}")
    return r.json()


async def list_files(job_id: str) -> dict:
    if not enabled():
        raise SandboxError("sandbox belum aktif")
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(_url(f"/jobs/{job_id}/files"), headers=_headers())
    if r.status_code == 404:
        return {"files": [], "total_bytes": 0}
    if r.status_code >= 400:
        raise SandboxError(f"gagal membaca daftar file ({r.status_code})")
    return r.json()


async def archive(job_id: str) -> bytes:
    if not enabled():
        raise SandboxError("sandbox belum aktif")
    async with httpx.AsyncClient(timeout=180) as client:
        r = await client.get(_url(f"/jobs/{job_id}/archive"), headers=_headers())
    if r.status_code == 404:
        raise SandboxError("workspace masih kosong, belum ada file untuk di-ZIP")
    if r.status_code >= 400:
        raise SandboxError(f"gagal membuat ZIP ({r.status_code})")
    return r.content


async def delete_job(job_id: str) -> bool:
    if not enabled():
        return False
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.delete(_url(f"/jobs/{job_id}"), headers=_headers())
    return r.status_code == 204


async def write_file(job_id: str, filename: str, content: bytes) -> dict:
    if not enabled():
        raise SandboxError("sandbox belum aktif")
    async with httpx.AsyncClient(timeout=120) as client:
        r = await client.post(
            _url(f"/jobs/{job_id}/files"),
            files={"file": (filename, content)},
            headers=_headers(),
        )
    if r.status_code >= 400:
        raise SandboxError(f"gagal menulis file ke sandbox ({r.status_code})")
    return r.json()


def clip(text: str) -> tuple[str, bool]:
    """Trim stored output so one command can't bloat the database."""
    text = text or ""
    if len(text) <= MAX_STORED_OUTPUT:
        return text, False
    return text[:MAX_STORED_OUTPUT], True
