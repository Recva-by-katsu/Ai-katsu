import { useState } from 'react'
import { api, downloadFile } from '../api.js'

export default function Backup() {
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  async function run() {
    setBusy(true); setMsg('Running backup…')
    try {
      const r = await api('/v1/admin/backup', { method: 'POST' })
      setMsg(r.ok ? 'Backup complete' : (r.output || 'Backup requires the host script'))
    } catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }
  async function exportJson() {
    setBusy(true); setMsg('Preparing JSON export…')
    try { await downloadFile('/v1/admin/backup/export', `katsu-export-${Date.now()}.json`); setMsg('Export downloaded') }
    catch (e) { setMsg(e.message) } finally { setBusy(false) }
  }
  return (
    <div>
      <h2>Backup</h2>
      {msg && <div className="card">{msg}</div>}
      <div className="card">
        <h3>Full server backup</h3>
        <p className="label">
          Includes the PostgreSQL dump, uploaded documents/datasets, memory, knowledge metadata and configuration.
          Full backups run on the VPS host because they need Docker and host paths.
        </p>
        <pre>sudo bash backup.sh</pre>
        <button className="btn" onClick={run} disabled={busy}>Run backup script</button>
      </div>
      <div className="card">
        <h3>Portable JSON export</h3>
        <p className="label">
          Logical dump of every table (users, API keys, memory, documents, usage, settings). Contains sensitive
          material such as key hashes and encrypted provider credentials — store it securely.
        </p>
        <button className="btn secondary" onClick={exportJson} disabled={busy}>Download JSON export</button>
      </div>
      <div className="card">
        <h3>Restore &amp; schedule</h3>
        <p className="label">Restore on the host (asks for confirmation, keeps a safety backup):</p>
        <pre>sudo bash restore.sh</pre>
        <p className="label">The installer can schedule daily backups at 03:15 with retention. Manual cron entry:</p>
        <pre>15 3 * * * root /opt/katsu-ai/backup.sh --quiet</pre>
        <p className="label">Pull models again after a restore — model binaries are not part of backups.</p>
      </div>
    </div>
  )
}
