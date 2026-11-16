import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Learning() {
  const [sources, setSources] = useState([])
  const [runs, setRuns] = useState([])
  const [url, setUrl] = useState('')
  const [msg, setMsg] = useState('')
  async function load() { setSources(await api('/v1/admin/research/sources')); setRuns(await api('/v1/admin/research/runs')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function add(e) {
    e.preventDefault()
    try { await api('/v1/admin/research/sources', { method: 'POST', body: JSON.stringify({ url, kind: 'website' }) }); setUrl(''); load() } catch (err) { setMsg(err.message) }
  }
  async function runNow() {
    setMsg('Running research…')
    try { const r = await api('/v1/admin/research/run', { method: 'POST' }); setMsg(`Run ${r.status}: +${r.documents_added} docs from ${r.sources_checked} sources`); load() } catch (e) { setMsg(e.message) }
  }
  async function remove(id) { try { await api(`/v1/admin/research/sources/${id}`, { method: 'DELETE' }); load() } catch (e) { setMsg(e.message) } }
  return (
    <div>
      <h2>Web Learning</h2>
      {msg && <div>{msg}</div>}
      <div className="card">
        <h3>Add trusted source</h3>
        <form onSubmit={add}><input value={url} onChange={e => setUrl(e.target.value)} placeholder="https://docs.example.com/…" /><button className="btn">Add source</button></form>
        <button className="btn secondary" onClick={runNow} style={{ marginTop: 8 }}>Run research now</button>
        <p className="label">SSRF-protected. Private IPs blocked. New knowledge requires approval when enabled.</p>
      </div>
      <div className="card">
        <h3>Sources</h3>
        <table><thead><tr><th>URL</th><th>Enabled</th><th>Last fetched</th><th></th></tr></thead>
        <tbody>{sources.map(s => <tr key={s.id}><td>{s.url}</td><td>{s.is_enabled ? 'Yes' : 'No'}</td><td>{s.last_fetched_at || '—'}</td><td><button className="btn danger" onClick={() => remove(s.id)}>Remove</button></td></tr>)}</tbody></table>
      </div>
      <div className="card">
        <h3>Runs</h3>
        <table><thead><tr><th>Status</th><th>Checked</th><th>Added</th><th>Started</th></tr></thead>
        <tbody>{runs.map(r => <tr key={r.id}><td>{r.status}</td><td>{r.sources_checked}</td><td>{r.documents_added}</td><td>{r.started_at}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
