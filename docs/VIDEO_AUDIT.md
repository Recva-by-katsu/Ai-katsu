# Audit KATSU AI dan Abekyo — 2026-12-05

## Ruang lingkup dan bukti

- Workspace diverifikasi: `/home/user/Ai-katsu`, origin
  `Recva-by-katsu/Ai-katsu`, branch `arena/eb937e52-ai-katsu`, base
  `ec5ba31fa7041c182e395cd66c321f1f19cc6b9d`. Working tree bersih sebelum pekerjaan.
- Audit KATSU dilakukan pada source backend, models/migrations, router/service,
  runner sandbox, worker riset, dashboard, dependencies, CI, Compose, Caddy,
  backup dan dokumentasi. Ini audit arsitektur/kesiapan, bukan penetration test.
- Abekyo diperiksa **read-only** melalui GitHub API pada commit
  [`d4428949cacb5d119c39c264ce811f1bcf61cb10`](https://github.com/abekyo/abekyo-editor/tree/d4428949cacb5d119c39c264ce811f1bcf61cb10).
  Source yang dibaca disimpan sementara di `/tmp`, tidak di-vendor, tidak diubah,
  tidak di-commit dan tidak dibuatkan PR.
- Baseline KATSU: `pytest backend/tests -q` → **106 passed, 7 skipped**.
  WORKING di bawah berarti jalur lokal teruji, **bukan bukti deployment VPS**.
- Koneksi layanan inference, Redis, PostgreSQL, editor produksi, provider VPS,
  Telegram VPS 2 dan browser Android pengguna tidak tersedia untuk verifikasi live.

## KATSU sebelum perubahan

| Bagian | Status | Bukti / batasan |
|---|---|---|
| FastAPI + SQLAlchemy + Alembic | WORKING (SQLite lokal) | `app/main.py`, `database.py`, migrasi dan test API; PostgreSQL production UNKNOWN |
| JWT, API key, expiry, roles, quota chat | WORKING (test lokal) | `deps.py`, `security.py`, `routers/auth.py`, test API |
| Ollama / OpenAI-compatible router dan vision gambar | PARTIAL | adapter, routing, fallback, SSE tersedia; backend model live tidak diuji; bukan pemahaman video |
| RAG, memory, skills | WORKING (test lokal) | router/service dan test; hash embeddings bukan model semantik video |
| Web learning terjadwal | PARTIAL | `services/research.py`, `workers/research_worker.py`; RSS/HTML → dokumen RAG, bukan database tren gaming |
| React/Vite dashboard | WORKING (build) | dashboard existing diperluas, bukan frontend baru; belum browser E2E |
| Builder dan sandbox HTTP | PARTIAL | policy approval, command logs, ZIP, timeout; test HTTP/mock lulus; Docker E2E dilewati |
| Isolasi sandbox per-job | PARTIAL / tidak memadai untuk kode hostile | container non-root terpisah dari backend tetapi workspace dalam satu container/satu UID; bukan satu container per job; batas Compose per-container, bukan per-job |
| Telegram | MISSING (runtime integrasi) | hanya tabel legacy `telegram_links`; bot eksternal tidak diubah; API key KATSU existing dapat dipakai bot |
| Template video, editing plan, project native Abekyo | MISSING | builder video membuat artefak lewat FFmpeg, bukan project Abekyo |
| Analisis referensi/sumber, transkripsi, deteksi clip kontekstual | MISSING | tidak boleh menyebut scene/audio heuristic sebagai pemahaman konteks |
| Trend scoring, observations time series, expiration | MISSING | web research existing tidak menyediakan ini |
| Multi-VPS registration, heartbeat, durable queue, scheduler | MISSING | Redis tersedia sebagai substrate, belum ada distributed job protocol |
| UpCloud discovery/bootstrap/provisioning, autoscaling | MISSING | tidak ada provider adapter; tidak ada VPS dibuat |
| Shared media/object storage | MISSING | volume lokal dan ZIP sandbox bukan shared disk lintas VPS |
| HTTPS, backup, resource ceilings | PARTIAL | Caddy/Compose/scripts tersedia; deployment dan restore nyata belum diuji |

### Risiko existing yang perlu dikerjakan terpisah

1. `services/research.fetch_url` memvalidasi URL awal tetapi mengikuti redirects;
   setiap hop dan DNS rebinding perlu dikunci sebelum sumber publik arbitrer dipakai.
2. Secret encryption provider existing merupakan stream HMAC custom tanpa AEAD;
   kode sendiri menyarankan Fernet/AES-GCM production. Migrasi key harus direncanakan,
   bukan mengganti ciphertext existing secara diam-diam.
3. JWT dashboard existing di localStorage; XSS adalah risiko. Tidak diubah dalam
   increment ini agar auth existing tetap kompatibel.
4. `client_ip` mempercayai forwarded headers berdasarkan asumsi backend hanya diakses
   melalui proxy. Jangan publish port backend langsung di production.
5. Sandbox shared container tidak cukup untuk mengeksekusi job hostile multi-tenant;
   deny-list bukan security boundary. Jangan mengklaim isolasi workspace sudah penuh.
6. Logical JSON backup existing melewatkan beberapa tabel fitur lama (skills/builds/
   sandbox). Increment ini menambahkan **tiga tabel video baru** ke export; full
   database backup tetap diperlukan untuk seluruh data dan volume media editor
   perlu backup terpisah.

## Abekyo: hasil source audit (bukan hanya README)

Semua path di bawah relatif terhadap commit yang dipatok di atas.

| Komponen | Temuan terverifikasi dari source |
|---|---|
| `package.json` | Next.js 16, React 19, Zustand, Remotion 4; Vitest; tidak memakai database project server |
| `public/schema/project.schema.json`, `lib/project/validate.ts` | wire contract JSON: ordered `clips`, `subtitles`, BGM, resolution, aspectRatio; validasi dan duration limits |
| `app/api/upload/route.ts`, `detect.ts` | multipart `file`, deteksi magic bytes; max 100 MB; file ditulis ke `public/uploads/{kind}`; tidak ada ownership/tenant auth |
| `app/api/project/validate/route.ts` | POST dry-run, path-scoped errors; tidak membuat project persistent |
| `app/api/render/route.ts` | POST JSON → NDJSON progress/done/error; bundler, selectComposition, renderMedia H.264 MP4; tidak membutuhkan browser pengguna |
| `src/Root.tsx`, `src/timeline.ts` | output fixed 30 FPS; 720p/1080p; `16:9`, `9:16`, `1:1`; bukan rasio/resolusi arbitrer |
| `src/types.ts`, `ProductVideo.tsx` | ordered scene clips, subtitles, narration, BGM, transisi; narration playback 1.2× |
| `src/ImageEffects.tsx` | video memakai OffthreadVideo **muted**; **tidak ada trim-in video**; motion effects dilewati untuk video; `objectFit: cover` dan scale/position, bukan focus tracking |
| `components/VideoEditor.tsx` | inputProps preview memiliki asumsi `aspectRatio: '16:9'`; tidak aman menganggap preview portrait/square konsisten |
| `lib/store.ts`, `app/video-edit/page.tsx` | Zustand in-memory, halaman editor redirect bila clips kosong; `handleSaveDraft` hanya `setSubtitles`; tidak ditemukan import native project JSON / project CRUD API persistent |
| `scripts/mcp-server.mjs` (tree/docs) | helper MCP didokumentasikan upstream; implementasi KATSU memakai HTTP API yang source-nya diperiksa, tidak memerlukan MCP |
| `proxy.ts` | security headers / cross-site mutation guard, bukan authentication |
| `lib/utils/retention.ts` (tree/docs) | retention uploads/output opt-in didokumentasikan; worker tidak otomatis berbagi file antarserver |

### Batasan integrasi yang tidak boleh disembunyikan

- **Project renderable tidak sama dengan project yang bisa dibuka ulang otomatis
  melalui UI.** Native JSON bisa disimpan/export di KATSU, tetapi upstream belum
  menyediakan entry point import/persistence yang diverifikasi. Rekomendasi terpisah:
  upstream menambahkan import/export JSON dan menghilangkan asumsi preview 16:9.
- Timestamp start video nonzero akan diabaikan bila sekadar diberi field baru.
  KATSU menolak ini; tahap berikutnya perlu preprocessing segmen yang mempertahankan
  mapping original timestamps dan asset manifest, bukan field project fiktif.
- Audio video sumber dibisukan upstream. Ekstraksi audio lalu memakai narration
  channel begitu saja akan mengubah tempo menjadi 1.2×. Increment ini **tidak**
  berpura-pura mempertahankan audio sumber.
- **Temuan origin penting:** render route mengubah path upload menjadi URL absolut
  memakai `getRenderOrigin()`. `ImageEffects.resolveAssetSrc` serta path gambar/audio
  di `ProductVideo.tsx` menerima absolute media host `localhost`/`127.0.0.1` saja.
  Mengikuti saran README upstream untuk origin publik non-loopback dapat menghasilkan
  visual kosong / BGM hilang. Untuk source yang diaudit, gunakan render origin
  loopback di mesin editor, walaupun KATSU mengakses API melalui alamat private.
  Smoke render nyata tetap wajib sebelum production. Perbaikannya di upstream
  adalah menyelaraskan resolver media dengan allowlist renderer; **tidak dilakukan
  di repository eksternal dalam pekerjaan ini**.
- Upstream tidak memiliki durable render ID, poll status, idempotency key atau
  cancellation acknowledgement API. Disconnect meneruskan cancel ke `renderMedia`,
  tetapi bundling/selectComposition tidak langsung dibatalkan.
- Endpoints/file upstream tidak terautentikasi. Private network/firewall atau gateway
  wajib; API key opsional KATSU hanya dikirim ke gateway milik operator.
- License package upstream menyebut MIT, tetapi lisensi/persyaratan Remotion dan
  dependencies harus ditinjau operator untuk penggunaan komersialnya.

## Rencana implementasi berdasarkan audit

### Increment ini: Prioritas 1 dan subset Prioritas 2

Adapter HTTP nyata, template CRUD, upload proxy terbatas, plan validation, compiler
native project konservatif, persistence snapshot, render NDJSON dan download proxy,
dashboard existing diperluas, migration dan tests. Status lengkap dan deployment:
[VIDEO_INTEGRATION.md](VIDEO_INTEGRATION.md).

### Tahap selanjutnya — belum diimplementasikan

1. **Lengkapi Prioritas 2:** live integration fixture Abekyo pinned; preprocessing
   video trim dan audio yang benar; probe metadata otomatis; storage manifest dan
   object storage; renderer adapter dengan verified compatibility; solusi reopening
   yang disetujui (perubahan upstream terpisah bila perlu); subject-aware reframing.
2. **Prioritas 3:** interface ReferenceAnalyzer, SourceAnalyzer, ClipDetector,
   TemplateGenerator, EditingPlanner, ResultEvaluator. Gunakan router/model existing,
   frame sampling + ASR + audio/event evidence sesuai capability, chunk panjang,
   schema-validated output dengan provenance. Jangan memasukkan prompt web tak
   tepercaya sebagai system instructions. Bila model hanya teks, tidak boleh
   menerima file video seolah model dapat memahaminya.
3. **Prioritas 4 — AI Trend Researcher:** adapter sumber legal/API resmi; reuse
   extract/sanitise yang sudah diperbaiki redirect guard; data observasi bertanggal,
   creator discovery, snapshot engagement, freshness/expiry. Growth dihitung dari
   beberapa observasi, bukan views tunggal; novelty/relevance/applicability/
   compatibility/saturation memiliki evidence dan explanation; template memakai
   VideoTemplateIn yang sama. Belum ada tren live atau janji viral.
4. **Prioritas 5 — VPS 3:** service orchestrator terpisah (bukan instalasi ulang
   model VPS 1), persistent queue, outbound worker pull, hashed/scoped machine
   tokens, resource/capability self-tests, leases + fencing token untuk output
   commit, retry hanya untuk job idempotent. Per-job non-root container, no Docker
   socket/host mounts/secrets dalam payload, quota CPU/RAM/disk/pids/timeout,
   read-only root, explicit egress policy, immutable artifact manifest + object
   storage. Host worker launcher bukan container job yang diberi kontrol Docker.
5. **Provider:** interface discovery/inventory/quote/bootstrap/provision/delete;
   implementasi MockProvider dahulu. UpCloud adapter kemudian menggunakan API resmi,
   secret env di orchestrator, scope ke server worker yang disetujui operator;
   VPS 1/2/3 tidak otomatis disentuh hanya karena ditemukan. Inventory provider
   bukan health check: READY perlu signed registration + resource report + self-test.
6. **Prioritas 6:** autoscaling default OFF, fresh quote dan budget/max-worker
   reservation atomik, approval eksplisit terikat quote, audit provisioning,
   mock-only test. Tidak ada billable provisioning tanpa izin; data-bearing
   server tidak dihapus otomatis. Job tetap QUEUED bila kapasitas/izin kurang.
7. **Prioritas 7:** halaman tren/VPS/sandbox/scaling hanya ditambahkan setelah
   backend nyata, integration/e2e tests untuk worker offline, duplicate completion,
   resource exhaustion, cleanup, backup/restore, browser Android dan deployment TLS.

Tidak ada mock provider, UpCloud credential, worker installation maupun paid
provisioning yang dijalankan pada increment ini. Ini bukan laporan implementasi
seluruh master prompt; ini fondasi pertama dengan batas kemampuan yang eksplisit.
