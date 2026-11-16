import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Models() {
  const [data, setData] = useState(null)
  const [model, setModel] = useState('qwen2.5:1.5b')
  const [msg, setMsg] = useState('')
  async function load() { setData(await api('/v1/admin/models')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function pull() {
    setMsg('Pulling model… (may take minutes)')
    try { await api('/v1/admin/models/pull', { method: 'POST', body: JSON.stringify({ model }) }); setMsg('Pulled ' + model); load() }
    catch (e) { setMsg(e.message) }
  }
  async function remove(m) {
    try { await api(`/v1/admin/models/${encodeURIComponent(m)}`, { method: 'DELETE' }); load() }
    catch (e) { setMsg(e.message) }
  }
  if (!data) return <div>Loading…</div>
  return (
    <div>
      <h2>Models (Local AI)</h2>
      {msg && <div>{msg}</div>}
      <div className="card"><div className="label">Ollama</div><span className={`badge ${data.healthy ? 'green' : 'red'}`}>{data.healthy ? 'healthy' : 'unavailable'}</span> <span className="label">Default: {data.default_model}</span></div>
      <div className="card">
        <h3>Installed</h3>
        {data.installed.length === 0 ? <p className="label">No models installed. Pull one below.</p> : data.installed.map(m => <div key={m} style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}><span>{m}</span><button className="btn danger" onClick={() => remove(m)}>Remove</button></div>)}
      </div>
      <div className="card">
        <h3>Install model</h3>
        <input value={model} onChange={e => setModel(e.target.value)} placeholder="e.g. qwen2.5:1.5b" />
        <button className="btn" onClick={pull}>Download & install</button>
        <p className="label">Recommended (CPU-friendly, Q4): {data.recommended.join(', ')}</p>
      </div>
    </div>
  )
}
