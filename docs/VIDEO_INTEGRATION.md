# Video Studio — increment fondasi integrasi

Laporan 2026-12-05. Seluruh source code berada di KATSU AI. Abekyo tetap layanan
**eksternal**, tidak diubah / di-vendor / dibuatkan PR.

> **Status: subset Prioritas 1–2, bukan sistem master prompt yang sudah selesai.**
> Template/plan/compiler/API sudah diimplementasikan dan diuji lokal. HTTP editor
> diuji dengan MockTransport. Belum ada render MP4 nyata, analisis AI video,
> trend discovery, worker VPS, auto-scaling atau deployment produksi yang diverifikasi.

Audit existing, bukti source upstream dan roadmap: [VIDEO_AUDIT.md](VIDEO_AUDIT.md).

## 1. Apa yang dapat digunakan sekarang

- Template CRUD penuh melalui API (create/read/list/replace/rename/category/
  duplicate/delete); konfigurasi terpisah dari file referensi.
- Upload bounded KATSU → Abekyo, magic-byte validation dilakukan upstream.
  KATSU menerima metadata **manual**, diberi label `caller_declared_not_probed`.
  Ini belum ffprobe, Reference Analyzer atau computer vision.
- Editing plan tervalidasi: timestamps, durasi, urutan, confidence/reason/hook,
  caption, template dan explicit compatibility approvals.
- Compiler plan → JSON native Abekyo (bukan format editor pengganti), tersimpan
  persisten beserta snapshot template dan plan. Project immutable: revisi melalui
  plan yang diedit lalu `POST /projects` menghasilkan snapshot baru.
- Rasio diturunkan dari width/height referensi; jika reference_frame kosong,
  fallback ke rasio sumber pertama. Tidak pernah default otomatis ke 9:16.
  **Deteksi dimensi dari bytes video belum diimplementasikan.**
- Output Abekyo yang didukung: 720p/1080p, 16:9/9:16/1:1, fixed 30 FPS.
  FrameSpec menyimpan rasio lain/FPS asli, tetapi compiler menolak export yang
  upstream tidak mendukung, bukan diam-diam mengubah rasio.
- Template subtitle (font/color/size/position), caption timeline, transisi,
  image motion effects untuk still image, optional BGM asset. Hook/closing/
  observations/safe area/focus/overlay disimpan sebagai metadata advisory;
  **tidak dianggap otomatis diterapkan**. Motion effect pada video ditolak
  karena upstream tidak mengaplikasikannya.
- Dry-run pada endpoint validasi asli upstream, render NDJSON, progress tersimpan,
  download hasil melalui proxy authenticated. Tidak ada endpoint Abekyo fiktif.
- Dashboard existing → **Video Studio**: template JSON editor, upload, plan editor,
  inspection/warnings, validate, approve render, request cancellation, download.
  Tidak ada timeline visual/preview player baru; JSON inspection bukan video preview.
- Ownership per-user (termasuk admin tidak mendapat bypass media lintas tenant),
  audit mutasi, origin pinning, strict request models, response error sanitisation,
  stream bounds, existing bearer auth/rate limiter. Provider/API secret tidak
  dikirim ke browser atau project.
- Tiga tabel baru dan migration Alembic; tabel video termasuk logical JSON export.

## 2. API KATSU yang tersedia

Prefix mengikuti `API_PREFIX` (default `/v1`). Semua endpoint di bawah membutuhkan
JWT/API key existing melalui `Authorization: Bearer …`. Bot VPS 2 dapat memakai
API ini atas nama user yang sesuai; tidak ada perubahan source bot.

| Method | Path default | Fungsi |
|---|---|---|
| GET | `/v1/video/capabilities` | Kemampuan dan batasan jujur, status enabled |
| POST / GET | `/v1/video/templates` | Create / list template |
| GET / PUT / DELETE | `/v1/video/templates/{id}` | Read / full replace (termasuk rename/category) / delete |
| POST | `/v1/video/templates/{id}/duplicate` | Duplicate independen |
| POST / GET | `/v1/video/assets` | Multipart upload / list own assets |
| POST / GET | `/v1/video/projects` | Compile/create immutable project / list |
| GET | `/v1/video/projects/{id}` | Plan snapshot, warnings, progress/status |
| GET | `/v1/video/projects/{id}/native` | JSON native Abekyo sebagai attachment |
| POST | `/v1/video/projects/{id}/validate` | Dry-run melalui editor |
| POST | `/v1/video/projects/{id}/render?approved=true` | Explicit approval + request-scoped NDJSON |
| GET | `/v1/video/projects/{id}/download` | Authenticated MP4 download proxy |

List endpoints menerima `offset` (>=0) dan `limit` (1–100, default 50).
OpenAPI `/openapi.json` dan `/docs` memuat schema request penuh, termasuk
VideoTemplateIn dan EditingPlanIn. Metadata upload dikirim sebagai JSON string
pada field multipart `metadata`; metadata schema didokumentasikan di bawah.

Tidak ada DELETE media/project otomatis. Delete template tidak menghapus file
referensi atau snapshot project. Tidak ada render poll/cancel endpoint fiktif:
status KATSU adalah catatan stream, bukan polling status upstream.

### Endpoint upstream yang benar-benar dipakai

- `POST /api/upload`, field multipart `file` → `{url,type,filename,size}`.
- `POST /api/project/validate`, body native project → `{ok,warnings,summary}`.
- `POST /api/render`, body native project → `application/x-ndjson`.
- `GET /uploads/output/<filename>.mp4` untuk mengambil output yang diterima
  melalui event `done`. Path diperiksa ketat, redirects tidak diikuti.

Semua URL layanan berasal dari environment operator, bukan request user.
Resource terikat pada origin editor saat upload/compile. Mengubah origin memerlukan
transfer ulang media; local disks antar-VPS tidak dianggap shared storage.

## 3. Kontrak template

Contoh body `POST /v1/video/templates` (portrait, bukan hard-coded output default):

```json
{
  "schema_version": 1,
  "name": "Reference portrait",
  "category": "MLBB",
  "reference_frame": {"width": 1080, "height": 1920, "fps": 60},
  "resolution": "1080p",
  "safe_area": {"x": 0.05, "y": 0.08, "width": 0.9, "height": 0.82},
  "subject_focus": null,
  "overlay_area": null,
  "subtitle": {
    "font_family": "sans-serif",
    "font_size_percent": 5,
    "color": "#ffffff",
    "x_percent": 50,
    "y_percent": 85
  },
  "image_effect": "none",
  "transition": "fade",
  "transition_seconds": 0.3,
  "hook": "Open with the chosen reaction",
  "closing": "",
  "observations": "Manual notes, not claimed to be AI analysis"
}
```

`reference_asset_id` opsional dapat menunjuk video upload milik user. Bila ada,
reference_frame diambil dari metadata asset itu; conflicting manual frame ditolak.
Jangan menganggap metadata manual sudah tervalidasi terhadap bytes media.

Response `{id,config,reference_summary,created_at,updated_at}`. `reference_summary`
memuat `aspect_ratio`, `orientation`, width/height/fps turunan. `config` dapat
dikirim kembali utuh ke PUT; computed summary bukan bagian input config.

`safe_area`, `subject_focus`, `overlay_area`: normalized rectangles, setiap
koordinat 0–1 dan harus muat dalam frame. Subtitle position memakai percent.
Font harus tersedia pada host renderer; instalasi font tidak dilakukan oleh API.

## 4. Upload dan kontrak editing plan

Metadata multipart untuk setiap asset:

```json
{
  "frame": {"width": 1920, "height": 1080, "fps": 30},
  "duration_seconds": 10
}
```

Audio juga menerima bentuk metadata ini; frame audio tidak dipakai untuk output.
Itu batas kontrak awal, bukan klaim audio mempunyai frame video.

Contoh client Python berikut memakai ID **dari response API**, bukan ID karangan:

```python
import json
import os
from pathlib import Path
import httpx

base = os.environ["KATSU_BASE_URL"].rstrip("/")
headers = {"Authorization": "Bearer " + os.environ["KATSU_API_KEY"]}
with httpx.Client(base_url=base, headers=headers, timeout=120) as api:
    with Path("prepared-segment.mp4").open("rb") as media:
        r = api.post("/v1/video/assets", files={"file": ("prepared-segment.mp4", media)},
                     data={"metadata": json.dumps({
                         "frame": {"width": 1920, "height": 1080, "fps": 30},
                         "duration_seconds": 10})})
        r.raise_for_status()
        asset = r.json()
    r = api.post("/v1/video/templates", json={
        "name": "Landscape style", "category": "MLBB",
        "reference_frame": {"width": 1920, "height": 1080, "fps": 30}})
    r.raise_for_status()
    template = r.json()
    r = api.post("/v1/video/projects", json={
        "schema_version": 1, "title": "Reviewed segment",
        "template_id": template["id"],
        "clips": [{"asset_id": asset["id"], "start": 0, "end": 5,
                   "reason": "Selected by user after review", "confidence": 1,
                   "hook": ""}],
        "captions": [{"text": "Chosen moment", "start": 0, "end": 2}],
        "accept_30fps": False, "accept_cover_crop": False,
        "accept_silent_source": True})
    r.raise_for_status()
    project = r.json()
    r = api.get(f'/v1/video/projects/{project["id"]}/native')
    r.raise_for_status()
    Path("abekyo-project.json").write_bytes(r.content)
    # Review project['warnings'] before explicitly starting a render.
```

Compatibility approvals default **false**:

- `accept_30fps`: diperlukan hanya bila reference/source fallback FPS != 30.
  FPS referensi tetap disimpan, output renderer tetap 30.
- `accept_cover_crop`: diperlukan bila rasio asset berbeda dari output. Cover tidak
  meregangkan gambar tetapi bisa memotong wajah/HUD. Belum smart reframing;
  jika crop tidak aman, persiapkan asset dengan letterbox/padding di luar workflow
  ini agar rasio sama. Tidak ada janji subjek otomatis dipertahankan.
- `accept_silent_source`: wajib untuk clip video, karena renderer upstream muted.
  BGM terpisah opsional melalui `bgm_asset_id` / `bgm_volume`.

Start/end adalah detik pada asset upload. `start != 0` **ditolak**; upload segmen
pre-trim. Kandidat clip/reason/confidence saat ini input caller, bukan hasil AI.
Durasi dibulatkan ke frame grid 30 FPS mengikuti upstream; caption tidak boleh
melewati output. Default upstream ceilings 200 clips, 300 detik/clip, 1800 detik
project dan 2000 captions diikuti compiler; remote validation tetap dijalankan.

Native JSON mengandung `clips[].imageUrl` (nama field upstream juga untuk video),
`duration`, `index`, `imageEffect`, `transitionType`, `scale`, `position`, subtitles,
resolution/aspectRatio, optional BGM. Tidak ditambahkan field trim/project yang
upstream tidak mengerti. Metadata planning disimpan di KATSU, bukan dipaksakan
sebagai format editor lain.

## 5. Render lifecycle, cancellation dan duplicate prevention

`DRAFT → RUNNING → COMPLETED | FAILED | UNKNOWN` adalah status **project video**,
bukan status worker/job queue master prompt yang belum dibangun.

1. Review plan, native JSON, warnings dan dry-run.
2. POST render dengan `approved=true`. Server memvalidasi ke upstream lalu melakukan
   atomic compare-and-swap DRAFT → RUNNING. Dua caller tidak dapat mengklaim project
   yang sama. Project bukan DRAFT tidak dapat dirender ulang otomatis.
3. HTTP stream menyampaikan progress terfilter dan terminal `done`/`error`. Progress,
   status dan path output tersimpan di DB. Error teks arbitrary upstream tidak
   di-forward. Tidak ada log berisi API key.
4. `done` → COMPLETED dan download diaktifkan. `error` eksplisit → FAILED.
5. Timeout, koneksi putus, malformed/truncated stream atau disconnect caller →
   UNKNOWN: remote mungkin masih berjalan / sudah selesai. Menutup koneksi upstream
   meminta cancel, tetapi **bukan konfirmasi pembatalan**. Jangan auto-retry.
6. Jika proses API mati sebelum cleanup, read/list akan menandai RUNNING yang tidak
   mendapat update lebih dari `ABEKYO_RENDER_TIMEOUT + 60` detik sebagai UNKNOWN.
   Ini bukan recovery queue atau lease fencing lintas worker. Tidak ada restart
   replay otomatis. Stale state dapat terlihat sampai jangka waktu itu.
7. Revisi/retry harus ditinjau manusia lalu dibuat sebagai project baru. Pastikan
   render lama telah berhenti pada editor sebelum mencoba ulang, agar tidak ada
   duplikasi remote yang tidak bisa dibuktikan dari API upstream saat ini.

Render terikat pada koneksi request. Ponsel tidak merender, tetapi menutup halaman
memutus workflow stream. Durable rendering yang dapat terus berjalan setelah UI
tertutup adalah pekerjaan Prioritas 5, belum tersedia.

## 6. Environment dan deployment

Tambahan environment backend (lihat `.env.example`):

| Variable | Default | Makna |
|---|---|---|
| `ABEKYO_ENABLED` | `false` | Opt-in integrasi eksternal |
| `ABEKYO_BASE_URL` | `http://abekyo:3000` | Origin API private, tanpa path/query/userinfo; tidak ada service ini di Compose KATSU default |
| `ABEKYO_API_KEY` | kosong | Optional bearer untuk **gateway operator**; upstream tidak memiliki auth API key built-in |
| `ABEKYO_TIMEOUT` | `60` | Timeout idle/request upload/validate/read (detik) |
| `ABEKYO_RENDER_TIMEOUT` | `1800` | Batas wall-clock stream render (detik) |
| `MAX_UPLOAD_MB` | existing `25` | Cap KATSU; cap efektif min(nilai ini,100 MB) |

Tidak ada env KATSU_AI_BASE_URL baru: ini repository KATSU sendiri. Inference
menggunakan konfigurasi existing; belum ada inference pipeline video yang dipanggil.
`KATSU_BASE_URL`/`KATSU_API_KEY` pada contoh hanyalah konfigurasi client/bot eksternal.

### Langkah staging, bukan klaim deployment sudah dilakukan

1. Backup DB KATSU dan konfigurasi existing menggunakan prosedur operator.
2. Siapkan Abekyo terpisah pada host renderer yang disetujui. Patok commit yang
   diaudit, instal dependency/browser/font sesuai dokumentasi upstream. Biaya dan
   akses VPS tidak diasumsikan. Tidak ada source Abekyo diubah oleh KATSU.
3. Batasi editor dengan private network/firewall. API upload, render dan file
   output upstream tidak tenant-authenticated; jangan expose sebagai endpoint publik.
4. Untuk source upstream yang diaudit, atur render origin **loopback internal**
   (`NEXT_PUBLIC_BASE_URL=http://localhost:3000` jika editor di port 3000) pada
   host editor agar resolver media upstream tidak menolak absolute non-loopback URL.
   Ini berbeda dari `ABEKYO_BASE_URL`, yang merupakan alamat private dari KATSU
   ke editor. Jalankan smoke render nyata: validasi JSON saja tidak menjamin media
   ditampilkan benar. Jangan melemahkan firewall agar browser renderer bisa mengakses
   metadata cloud. Detail bug origin ada di audit.
5. Bila memakai bearer gateway, auth API KATSU→gateway dengan optional key. Pastikan
   media renderer pada loopback tidak memerlukan header bearer yang tidak disuplai
   Chromium. File tetap tidak dibuka publik. TLS diperlukan antarhost di luar tunnel
   private tepercaya. HTTPS publik KATSU tetap melalui Caddy existing.
6. Isi env backend KATSU, lalu migrasi DB **sebelum** menjalankan versi baru:

   ```sh
   docker compose build backend dashboard
   docker compose run --rm backend alembic upgrade head
   docker compose up -d backend dashboard
   ```

   Migrasi mengasumsikan DB existing sudah di-track Alembic sebagaimana instalasi
   KATSU. Jangan melakukan `stamp`, reset DB atau downgrade production tanpa audit
   state/backup. `init_db/create_all` existing bukan pengganti migration tracking.
7. Buka dashboard Video Studio. Uji image kecil, lalu video pre-trim 2–5 detik untuk
   portrait/landscape/square. Periksa output sebenarnya, subtitle dan audio; uji
   download dan disconnect. Belum ada bukti live E2E untuk langkah ini.
8. Sinkronkan batas proxy/body upload (nginx existing 30 MB), timeout gateway,
   disk volume editor, quota operator dan backup media. API streaming tidak
   menambahkan storage quota per-user; jangan buka ke tenant tak dipercaya tanpa
   kebijakan kapasitas tambahan.

### Penyimpanan dan retention

DB menyimpan template, asset manifest remote, project/plan/snapshot/status. Media
berada pada disk editor. File upload KATSU dispool sementara dan ditutup setelah
forwarding; file sumber tidak dimodifikasi. Tidak ada object storage/shared disk
otomatis. Logical JSON backup menyertakan tabel video **tanpa bytes media**.
Backup DB dan volume Abekyo secara terpisah.

KATSU tidak menghapus source/project/render otomatis. Retention upstream
`UPLOAD_RETENTION_DAYS` harus diatur operator dengan persetujuan/kebijakan yang
jelas; expiry file dapat membuat project lama tidak dapat dirender dan output
lama tidak dapat diunduh. Orphan upload saat DB commit gagal memerlukan rekonsiliasi
manual; rollback remote/delete API belum tersedia. `download_available` menandakan
pernah menerima done, bukan jaminan file upstream belum kedaluwarsa.

## 7. Trend Researcher, Clip Detector, VPS dan UpCloud

**Belum diimplementasikan.** Web-learning/sandbox existing tidak diganti namanya
seolah sudah memenuhi fitur ini. Tidak ada endpoint kosong atau dashboard statis
untuk fitur yang belum tersedia. Blueprint adapter/pipeline yang direncanakan ada
di audit. Belum ada konfigurasi UpCloud yang operasional; memasang credential
sekarang tidak akan melakukan discovery/bootstrap/provisioning. Jangan masukkan
credential provider ke workspace sandbox. Tidak ada paid VPS dibuat.

## 8. Testing dan batas verifikasi

Perintah lokal (venv di repository root):

```sh
.venv/bin/pytest backend/tests -q
.venv/bin/ruff check backend/app --select E9,F63,F7,F82,F401
.venv/bin/python -m compileall -q backend/app
cd dashboard && npm ci --no-audit --no-fund && npm run build
```

Hasil final dicatat di [VIDEO_TEST_RESULTS.md](VIDEO_TEST_RESULTS.md). Bedakan
unit/API tests (SQLite), HTTP transport mock, dan live render/VPS. Mocks menguji
request/response contract serta error handling, bukan kualitas hasil video.

## 9. File yang dibuat/diubah

- `backend/app/video_schemas.py`: versioned strict template/plan/metadata contract.
- `backend/app/services/editor.py`: connector protocol dan Abekyo HTTP adapter.
- `backend/app/services/video.py`: conservative native project compiler.
- `backend/app/routers/video.py`: ownership/API/upload/render/download.
- `backend/app/models.py`: VideoTemplate, VideoAsset, VideoProject.
- `backend/alembic/versions/a2b4c6d8e001_video_integration.py`: schema migration.
- `backend/app/config.py`, `.env.example`: opt-in editor env.
- `backend/app/main.py`: router/typed connector error handler.
- `backend/app/routers/admin.py`: tabel video pada logical export.
- `backend/app/agent_docs.py`: capability/agent guide (no unsafe render retries).
- `backend/tests/test_video.py`: contract/compiler/API/transport regression tests.
- `dashboard/src/pages/VideoStudio.jsx`, `src/App.jsx`, `src/api.js`: backend-connected
  page pada frontend existing, auth NDJSON client.
- `README.md`, `API.md`, `docs/VIDEO_*.md`: audit, operations, report, tests.

Fitur existing tidak dihapus; model inference, Telegram, runner sandbox dan
provider VPS tidak diubah dalam increment ini.
