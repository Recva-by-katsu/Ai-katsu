# Hasil pengujian — 2026-12-05

Lingkungan: workspace development Arena, Python 3.11.2, SQLite, Node/npm lokal.
Bukan VPS pengguna. Dependency dipasang dalam `.venv` dan `dashboard/node_modules`
yang di-ignore; data smoke/migration tidak masuk Git. Tidak ada paid provisioning.

## Hasil yang benar-benar dijalankan

| Pemeriksaan | Perintah / metode | Hasil |
|---|---|---|
| Baseline sebelum implementasi | `.venv/bin/pytest backend/tests -q` | **106 passed, 7 skipped** |
| Test video baru final | `.venv/bin/pytest backend/tests/test_video.py -q` | **43 passed** |
| Seluruh regression suite final | `.venv/bin/pytest backend/tests -q` | **149 passed, 7 skipped**, 1 deprecation warning Starlette/AnyIO existing |
| Lint sesuai CI existing | `.venv/bin/ruff check backend/app --select E9,F63,F7,F82,F401 --output-format=concise` | PASS |
| Python compilation | `.venv/bin/python -m compileall -q backend/app` | PASS |
| Frontend dependency install | `npm ci --no-audit --no-fund` di dashboard | PASS |
| Frontend production build | `npm run build` di dashboard | PASS, 48 modules |
| Migration fresh SQLite | Alembic upgrade head pada DB temporary | PASS melalui seluruh chain |
| Migration round-trip | downgrade ke `f1a3c5d7e902`, upgrade head | PASS |
| Metadata/migration drift | `alembic check` | `No new upgrade operations detected` |
| HTTP runtime nyata KATSU | Uvicorn bind `0.0.0.0:8000`, DB development terpisah, editor/inference disabled | Startup dan shutdown normal |
| HTTP runtime smoke | `/healthz`, `/docs`, `/openapi.json` | HTTP 200 |
| Auth runtime smoke | capabilities tanpa bearer / dengan API key temporary | HTTP 401 / 200 |
| Template runtime lifecycle | create/delete template portrait, landscape, square lewat TCP HTTP | HTTP 201/204, ratio turunan sesuai |
| Whitespace patch | `git diff --check` | PASS |

Runtime API dihentikan setelah smoke test. API key smoke dibuat/dipakai hanya di
proses/DB development yang di-ignore; tidak ditampilkan atau dimasukkan source.
Editor default disabled: smoke runtime KATSU bukan integration test Abekyo.

### Cakupan 43 test video baru

- Derivasi dimensi → 9:16, 16:9, 1:1, 4:3 dan orientation; serialisasi kontrak.
- Native compiler portrait/landscape/square, caption style/timeline, ordered clips.
- Rasio lain disimpan pada template tetapi export ditolak jika upstream tidak mendukung.
- Fallback rasio sumber saat reference frame tidak tersedia.
- Mismatch rasio dan explicit crop approval; FPS non-30 dan approval conversion.
- Source audio muted disclosure/approval, video image effects ditolak alih-alih diabaikan.
- Trim-in nonzero ditolak, source bounds, caption bounds, invalid/NaN/infinite timestamps.
- Template create/read/replace/rename/category/duplicate/delete; project snapshot
  bertahan saat template diubah/dihapus.
- Reference asset frame hydration dan konflik metadata.
- Auth JWT/API key, cross-tenant template/project/asset access ditolak.
- Upload proxy ke endpoint yang benar, metadata contract dan upload-size bound.
- Validation sebelum render; validation error tidak memulai render.
- NDJSON fragmented across chunks; progress kecil diteruskan segera tanpa menunggu
  buffer 4 KB/selesainya render (regression test khusus).
- Completion/status persistence, result download transport, explicit approval gate.
- Repeated/overlapping project render claim ditolak; hanya satu upstream render
  request. Ini bukan pengujian distributed worker fencing/queue.
- Truncated/malformed stream, unsafe output paths, unknown events, explicit failure
  dan timeout sanitisation. Unknown outcome tidak di-retry otomatis.
- Stream generator ditutup → status UNKNOWN, bukan klaim CANCELLED yang tidak
  dikonfirmasi upstream. Ini simulasi lifecycle server, bukan koneksi Android E2E.
- Origin editor berubah → resource reuse ditolak; stale RUNNING dipulihkan ke UNKNOWN.
- Tabel video baru terdapat pada logical backup export.

**Semua upload/render/download Abekyo dalam automated tests memakai
`httpx.MockTransport`. Bytes MP4 dalam transport test adalah fixture palsu yang
sengaja diberi nama demikian, bukan video render sungguhan.**

## Pengujian dilewati / belum dapat diklaim

| Area | Status | Alasan |
|---|---|---|
| 7 test `test_build_e2e.py` existing | SKIPPED | membutuhkan live sandbox (`KATSU_SANDBOX_E2E=1`); video juga membutuhkan FFmpeg runner |
| Docker sandbox image, Node/Python/package install nyata dalam container, isolation/quota/cleanup hostile jobs | NOT RUN | Docker CLI/daemon tidak tersedia di workspace; runner live tidak dijalankan |
| PostgreSQL upgrade/transactions/recovery | NOT RUN | PostgreSQL service tidak tersedia; migration diuji SQLite saja |
| Live editor upload/validate/render MP4 untuk semua rasio | NOT RUN | tidak ada instance Abekyo terpasang/credential gateway; Chromium/renderer tidak tersedia |
| Original source audio sync / subtitles visual / transition appearance | NOT VERIFIED | memerlukan render video nyata dan pemeriksaan output; source audio pipeline belum dibuat |
| Project reopening/editing di UI Abekyo | EXTERNAL LIMITATION / NOT RUN | belum ditemukan import/persistence entry point yang diverifikasi; export JSON saja tidak cukup |
| Automatic media metadata detection, multimodal clip analysis | NOT IMPLEMENTED | metadata/clip choices masih input caller; bukan ASR/CV/inference pipeline |
| Live inference/model timeout pipeline video | NOT IMPLEMENTED | adapter model existing tidak diubah; timeout editor diuji dengan mock, bukan disebut timeout analisis AI |
| Live public trend collection/scoring/expiry/template generation | NOT IMPLEMENTED | web learning existing bukan Trend Researcher; sumber TikTok/YouTube/Reddit juga di luar outbound host allowlist lingkungan |
| Worker registration/heartbeat/offline/retry/fencing | NOT IMPLEMENTED | belum ada service distributed orchestrator; tidak mengganti namanya dengan sandbox existing |
| UpCloud/mock provider/bootstrap/budget/approval/provisioning | NOT IMPLEMENTED | tahap berikutnya; tidak ada VPS sungguhan dibuat, tidak ada credential provider dipakai |
| Browser/Android dashboard interaction E2E | NOT RUN | production build lulus, tetapi tidak ada browser automation yang dijalankan |
| TLS staging, deployment VPS 1/2/3, backup+restore media nyata | NOT RUN | tidak ada akses VPS; prosedur staging didokumentasikan, bukan dieksekusi |

## Kesimpulan verifikasi

**Diimplementasikan dan diuji lokal:** persistence, ownership, template CRUD,
contract/compiler, API wiring, mock HTTP transport dan error lifecycle, SQLite
migration, dashboard production build, startup HTTP nyata KATSU.

**Diimplementasikan tetapi integrasi live belum diuji:** Abekyo upload/render/
download adapter dan interaksi dashboard end-to-end.

**Rancangan / belum diimplementasikan:** AI video analyzers/Clip Detector/Trend
Researcher, shared object storage, durable render manager, multi-VPS worker queue,
per-job sandbox isolation, UpCloud provider/bootstrap, paid autoscaling.

**Terhambat keterbatasan upstream:** native project reopening UI; output FPS/ratio
arbitrer; source video trim-in/audio playback contract; non-loopback media origin.
Audit memuat rekomendasi perubahan upstream terpisah tanpa menyentuh repositorynya.
