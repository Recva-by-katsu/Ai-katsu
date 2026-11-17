import { useEffect, useRef, useState } from 'react'
import { api, downloadFile } from '../api.js'

// AI builder: ask for a project in plain language, the agent plans it, builds it
// inside the sandbox container and hands back a ZIP. Safe commands (including
// pip/npm installs from vetted sources) run automatically; anything unknown
// pauses the build until an admin approves it.

const KINDS = [
  ['auto', 'Auto-detect'],
  ['website', 'Website'],
  ['video', 'Video (ffmpeg)'],
  ['script', 'Script / tool'],
]

const EXAMPLES = [
  'Buatkan website company profile 3 halaman: home, layanan, kontak',
  'Bikin video slideshow promosi 10 detik dengan judul Katsu AI',
  'Buatkan script Python yang mengunduh RSS dan menyimpannya ke CSV',
]

function statusBadge(status) {
  const map = {
    queued: 'grey', planning: 'blue', running: 'blue',
    waiting_approval: 'yellow', ready: 'green', failed: 'red', cancelled: 'grey',
  }
  return <span className={`badge ${map[status] || 'grey'}`}>{status.replace('_', ' ')}</span>
}

export default function Builds() {
  const [info, setInfo] = useState(null)
  const [prompt, setPrompt] = useState('')
  const [kind, setKind] = useState('auto')
  const [items, setItems] = useState([])
  const [current, setCurrent] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const currentId = useRef(null)
  const lastStatus = useRef('')

  useEffect(() => { currentId.current = current?.id || null }, [current])
  useEffect(() => { lastStatus.current = current?.status || '' }, [current])

  useEffect(() => {
    loadStatus()
    loadList()
    // Poll while a build is in flight; refresh the detail when its status
    // changes. No side effects inside a state updater.
    const timer = setInterval(async () => {
      await loadList()
      const id = currentId.current
      if (!id) return
      const inFlight = ['queued', 'planning', 'running', 'waiting_approval'].includes(lastStatus.current)
      if (inFlight) {
        try { setCurrent(await api(`/v1/builds/${id}`)) } catch { /* deleted */ }
      } else {
        const row = (await api('/v1/builds').catch(() => []))?.find?.(r => r.id === id)
        if (row && row.status !== lastStatus.current) {
          try { setCurrent(await api(`/v1/builds/${id}`)) } catch { /* ignore */ }
        }
      }
    }, 4000)
    return () => clearInterval(timer)
  }, [])

  async function create() {
    if (prompt.trim().length < 5) { setError('Tulis permintaan minimal 5 karakter.'); return }
    setBusy(true); setError('')
    try {
      const build = await api('/v1/builds', {
        method: 'POST',
        body: JSON.stringify({ prompt: prompt.trim(), kind }),
      })
      setPrompt('')
      setCurrent(build)
      await loadList()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function refreshCurrent(id) {
    await open(id || current?.id)
    await loadList()
  }

  async function approve() {
    if (!current) return
    setBusy(true)
    try {
      await api(`/v1/builds/${current.id}/approve`, { method: 'POST' })
      await refreshCurrent()
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  async function cancel() {
    if (!current) return
    setBusy(true)
    try {
      await api(`/v1/builds/${current.id}/cancel`, { method: 'POST' })
      await refreshCurrent()
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  async function download(build = current) {
    if (!build) return
    try {
      const name = (build.title || 'katsu-build').replace(/[^A-Za-z0-9._-]+/g, '-').slice(0, 60)
      await downloadFile(`/v1/builds/${build.id}/download`, `${name}.zip`)
    } catch (e) { setError(e.message) }
  }

  async function remove(build) {
    if (!build) return
    if (!window.confirm('Hapus build ini beserta ZIP dan workspace-nya?')) return
    try {
      await api(`/v1/builds/${build.id}`, { method: 'DELETE' })
      if (current?.id === build.id) setCurrent(null)
      await loadList()
    } catch (e) { setError(e.message) }
  }

  const steps = current?.steps || []
  const done = steps.filter(s => s.status === 'ok').length
  const running = current && ['queued', 'planning', 'running'].includes(current.status)
  const pct = steps.length ? Math.round((done / steps.length) * 100) : 0

  return (
    <div className="grid-2">
      <div className="card">
        <div className="card-head">
          <h3>AI builder</h3>
          <button className="btn ghost sm" onClick={() => { loadStatus(); loadList() }}>Refresh</button>
        </div>

        <p className="hint">
          Bot menulis kode, meng-install paket yang dibutuhkan (setelah dicek), lalu mengirim hasilnya
          sebagai <strong>ZIP</strong>. Perintah berbahaya diblokir; host tak dikenal menunggu admin.
        </p>

        {info && (
          <div className="btn-group mt">
            <span className={`badge ${info.enabled ? 'green' : 'red'}`}>sandbox: {info.enabled ? 'aktif' : 'nonaktif'}</span>
            <span className="badge blue">planner: {info.planner}</span>
            <span className="badge blue">{info.daily_limit} build/hari</span>
            <span className="badge grey">maks {info.max_steps} langkah</span>
            <span className="badge grey">{info.auto_approve === false ? 'approval manual' : 'auto-install aman'}</span>
          </div>
        )}

        <label className="field mt">
          <span>Mau dibuat apa?</span>
          <textarea rows={4} value={prompt} onChange={e => setPrompt(e.target.value)}
            placeholder="Contoh: buatkan website company profile 3 halaman, dark mode, Bahasa Indonesia" />
        </label>
        <div className="btn-group">
          <select value={kind} onChange={e => setKind(e.target.value)} aria-label="Jenis build">
            {KINDS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <button className="btn" onClick={create} disabled={busy || !info?.enabled}>
            {busy ? 'Mengirim…' : 'Build sekarang'}
          </button>
        </div>
        <div className="btn-group mt">
          {EXAMPLES.map(ex => (
            <button key={ex} className="btn ghost sm" onClick={() => setPrompt(ex)} title={ex}>
              {ex.split(' ').slice(0, 4).join(' ')}…
            </button>
          ))}
        </div>

        <h4 className="mt">Riwayat build</h4>
        {items.length === 0 ? (
          <div className="empty">Belum ada build.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Permintaan</th><th>Status</th><th>File</th><th /></tr></thead>
              <tbody>
                {items.map(b => (
                  <tr key={b.id} className={current?.id === b.id ? 'selected' : ''}>
                    <td>{(b.title || b.prompt).slice(0, 46)}</td>
                    <td>{statusBadge(b.status)}</td>
                    <td className="mono">{b.file_count || '—'}</td>
                    <td>
                      <button className="btn ghost sm" onClick={() => open(b.id)}>Detail</button>
                      {b.status === 'ready' && (
                        <button className="btn ghost sm" onClick={() => download(b)}>ZIP</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-head">
          <h3>{current ? (current.title || 'Build') : 'Detail'}</h3>
          {current && (
            <div className="btn-group">
              {current.status === 'ready' && (
                <button className="btn sm" onClick={() => download()}>Download ZIP</button>
              )}
              {current.status === 'waiting_approval' && (
                <button className="btn sm" onClick={approve} disabled={busy}>Setujui &amp; lanjutkan</button>
              )}
              {['queued', 'planning', 'running', 'waiting_approval'].includes(current.status) && (
                <button className="btn danger sm" onClick={cancel} disabled={busy}>Batalkan</button>
              )}
              <button className="btn ghost sm" onClick={() => remove(current)}>Hapus</button>
            </div>
          )}
        </div>

        {!current ? (
          <div className="empty">
            Tulis permintaan di kiri lalu <strong>Build sekarang</strong>. Hasil akhirnya file ZIP
            berisi kode/proyek — siap diunduh atau dikirim ke Telegram.
          </div>
        ) : (
          <>
            <div className="btn-group">
              {statusBadge(current.status)}
              <span className="badge grey mono">{current.id.slice(0, 8)}</span>
              {current.planner && <span className="badge blue">planner: {current.planner}</span>}
              {current.zip_bytes > 0 && (
                <span className="badge grey">{(current.zip_bytes / 1024).toFixed(0)} KB · {current.file_count} file</span>
              )}
            </div>
            <p className="hint mt">{current.prompt}</p>

            {running && (
              <div className="build-progress mt">
                <div className="bar"><span style={{ width: `${pct}%` }} /></div>
                <span className="dim">{done}/{steps.length || '?'} langkah</span>
              </div>
            )}

            {current.error && current.status !== 'ready' && (
              <div className="alert warn mt">{current.error}</div>
            )}

            {steps.length > 0 && (
              <div className="console mt">
                {steps.map((s, i) => (
                  <div key={i} className="console-entry">
                    <div className="console-cmd">
                      <span className="prompt">$</span> {s.cmd}
                      <span className="console-meta">
                        <span className={`badge ${s.risk === 'high' ? 'red' : s.risk === 'medium' ? 'yellow' : 'green'}`}>{s.risk}</span>
                        <span className={`badge ${s.status === 'ok' ? 'green' : s.status === 'failed' || s.status === 'blocked' ? 'red' : 'grey'}`}>{s.status}</span>
                        {s.exit_code !== null && s.exit_code !== undefined && <span className="dim">exit {s.exit_code}</span>}
                      </span>
                    </div>
                    {s.stdout && <pre className="console-out">{s.stdout}</pre>}
                    {s.stderr && <pre className="console-out err">{s.stderr}</pre>}
                    {s.reasons?.length > 0 && s.status !== 'ok' && (
                      <div className="dim" style={{ fontSize: '0.75rem' }}>{s.reasons.join(' · ')}</div>
                    )}
                  </div>
                ))}
              </div>
            )}

            <div className="btn-group mt">
              <button className="btn ghost sm" onClick={() => refreshCurrent(current.id)}>Refresh detail</button>
            </div>
          </>
        )}

        {error && <div className="error mt">{error}</div>}
      </div>
    </div>
  )
}
