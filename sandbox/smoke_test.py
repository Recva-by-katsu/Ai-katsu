#!/usr/bin/env python3
"""End-to-end smoke test for the sandbox runner.

Runs against a live runner (a local uvicorn process or the Docker image) and
asserts the contract the backend relies on:

    python3 sandbox/smoke_test.py http://127.0.0.1:8100 devtoken

Exit code 0 = every check passed. Used by CI after building the image, and handy
when debugging a VPS deployment:

    docker compose exec sandbox curl -fsS localhost:8100/health
"""
from __future__ import annotations

import io
import sys
import time
import uuid
import zipfile

import httpx

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8100"
TOKEN = sys.argv[2] if len(sys.argv) > 2 else ""
HEADERS = {"X-Sandbox-Token": TOKEN}

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}{(' — ' + detail) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


def main() -> int:
    job = "smoke-" + uuid.uuid4().hex[:8]
    with httpx.Client(base_url=BASE, timeout=60) as c:
        # Health must work without a token (used by Docker/compose healthcheck).
        r = c.get("/health")
        body = r.json() if r.status_code == 200 else {}
        check("health returns 200", r.status_code == 200, str(r.status_code))
        tools = body.get("tools", {})
        check("ffmpeg available", tools.get("ffmpeg") != "unavailable", str(tools.get("ffmpeg")))
        check("python available", tools.get("python") != "unavailable", str(tools.get("python")))
        check("node available", tools.get("node") != "unavailable", str(tools.get("node")))

        # Token gate.
        r = c.post(f"/jobs/{job}/exec", json={"cmd": "echo hi"})
        check("exec without token is 401", r.status_code == 401, str(r.status_code))

        # Empty workspace: nothing to archive.
        check("empty archive is 404", c.get(f"/jobs/{job}/archive", headers=HEADERS).status_code == 404)

        # Build a tiny site.
        r = c.post(
            f"/jobs/{job}/exec",
            headers=HEADERS,
            json={"cmd": "mkdir -p site && printf '<h1>Katsu</h1>' > site/index.html && echo built"},
        )
        payload = r.json() if r.status_code == 200 else {}
        check("exec builds a project", r.status_code == 200 and payload.get("exit_code") == 0, str(r.status_code))
        check("stdout captured", "built" in (payload.get("stdout") or ""), payload.get("stdout", ""))

        # Uploads land in the workspace.
        r = c.post(f"/jobs/{job}/files", headers=HEADERS, files={"file": ("README.md", b"# demo")})
        check("file upload accepted", r.status_code == 200, str(r.status_code))

        # Path traversal in the job id is refused.
        r = c.get("/jobs/..%2f..%2fetc/files", headers=HEADERS)
        check("traversal job id refused", r.status_code in (400, 404), str(r.status_code))

        # Host escape attempts are refused by the runner policy.
        for cmd in ["cat /proc/self/environ", "docker ps", "mount /dev/sda1 /mnt"]:
            r = c.post(f"/jobs/{job}/exec", headers=HEADERS, json={"cmd": cmd})
            check(f"blocked: {cmd}", r.status_code == 400, str(r.status_code))

        # Timeouts kill the process group.
        started = time.time()
        r = c.post(f"/jobs/{job}/exec", headers=HEADERS, json={"cmd": "sleep 30", "timeout": 2})
        elapsed = time.time() - started
        check("timeout enforced", r.status_code == 200 and elapsed < 15, f"{elapsed:.1f}s")

        # Listing + ZIP round trip.
        r = c.get(f"/jobs/{job}/files", headers=HEADERS)
        paths = {f["path"] for f in r.json().get("files", [])}
        check("files listed", {"site/index.html", "README.md"} <= paths, str(paths))

        r = c.get(f"/jobs/{job}/archive", headers=HEADERS)
        ok_zip = r.status_code == 200 and r.content[:2] == b"PK"
        check("archive is a zip", ok_zip, str(r.status_code))
        if ok_zip:
            with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                names = set(zf.namelist())
                content = zf.read("site/index.html").decode()
            check("zip contains project files", {"site/index.html", "README.md"} <= names, str(names))
            check("zip content intact", "Katsu" in content, content)

        # Cleanup.
        check("delete returns 204", c.delete(f"/jobs/{job}", headers=HEADERS).status_code == 204)
        check("archive after delete is 404", c.get(f"/jobs/{job}/archive", headers=HEADERS).status_code == 404)

    print()
    if failures:
        print(f"{len(failures)} check(s) failed: {', '.join(failures)}")
        return 1
    print("All sandbox checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
