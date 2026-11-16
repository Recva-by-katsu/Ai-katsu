import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Providers() {
  const [providers, setProviders] = useState([])
  const [form, setForm] = useState({ name: '', base_url: 'https://api.openai.com/v1', api_key: '', models: '', priority: 100 })
  const [msg, setMsg] = useState('')
  async function load() { setProviders(await api('/v1/admin/providers')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function create(e) {
    e.preventDefault()
    try {
      await api('/v1/admin/providers', { method: 'POST', body: JSON.stringify({ ...form, models: form.models.split(',').map(s => s.trim()).filter(Boolean), priority: Number(form.priority) }) })
      setForm({ name: '', base_url: 'https://api.openai.com/v1', api_key: '', models: '', priority: 100 }); load()
    } catch (err) { setMsg(err.message) }
  }
  async function test(id) {
    try { const r = await api(`/v1/admin/providers/${id}/test`, { method: 'POST' }); setMsg(r.ok ? `OK — models: ${(r.models || []).join(', ')}` : 'Provider unreachable') }
    catch (e) { setMsg(e.message) }
  }
  async function toggle(p) {
    try { await api(`/v1/admin/providers/${p.id}`, { method: 'PATCH', body: JSON.stringify({ is_enabled: !p.is_enabled }) }); load() } catch (e) { setMsg(e.message) }
  }
  async function remove(id) { try { await api(`/v1/admin/providers/${id}`, { method: 'DELETE' }); load() } catch (e) { setMsg(e.message) } }
  return (
    <div>
      <h2>Providers (External AI)</h2>
      {msg && <div>{msg}</div>}
      <div className="card">
        <h3>Add provider (OpenAI-compatible)</h3>
        <form onSubmit={create}>
          <input placeholder="Name" value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} required />
          <input placeholder="Base URL" value={form.base_url} onChange={e => setForm({ ...form, base_url: e.target.value })} required />
          <input placeholder="API key (stored encrypted)" value={form.api_key} onChange={e => setForm({ ...form, api_key: e.target.value })} />
          <input placeholder="Models (comma separated)" value={form.models} onChange={e => setForm({ ...form, models: e.target.value })} />
          <input type="number" value={form.priority} onChange={e => setForm({ ...form, priority: e.target.value })} />
          <button className="btn">Add provider</button>
        </form>
      </div>
      <div className="card">
        <table><thead><tr><th>Name</th><th>Base URL</th><th>Priority</th><th>Enabled</th><th></th></tr></thead>
        <tbody>{providers.map(p => <tr key={p.id}><td>{p.name}</td><td>{p.base_url}</td><td>{p.priority}</td><td>{p.is_enabled ? 'Yes' : 'No'}</td><td><button className="btn secondary" onClick={() => test(p.id)}>Test</button> <button className="btn secondary" onClick={() => toggle(p)}>{p.is_enabled ? 'Disable' : 'Enable'}</button> <button className="btn danger" onClick={() => remove(p.id)}>Delete</button></td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
