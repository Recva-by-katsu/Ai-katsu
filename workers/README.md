# Workers

Background workers run in the `research-worker` container
(`backend/app/workers/research_worker.py`) so they can share the backend's
models and services without duplicating inference logic.

* Loop interval: `RESEARCH_INTERVAL_HOURS` (1–24, set by the installer).
* Each run: discover → fetch (SSRF-guarded) → extract → dedupe → summarize →
  embed → store in the knowledge base (approval-gated by default).
* Runs are limited to `research_max_pages_per_run` pages with a single worker and
  explicit sleeps so interactive API requests keep CPU priority.
* Disable entirely with `RESEARCH_ENABLED=false` or by stopping the container:
  `docker compose stop research-worker`.

Future workers (e.g. dataset validation queues) belong in this container image,
not in additional always-on services, to protect the 4 vCPU / 8 GB budget.
