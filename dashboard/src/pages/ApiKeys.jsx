import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function ApiKeys() {
  const [keys, setKeys] = useState([])
  const [name, setName] = useState('default')
  const [created, setCreated] = useState(null)
  const [msg, setMsg] = useState('')
  async function load() { setKeys(await api('/v1/api-keys')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function create(e) {
    e.preventDefault()
    try { const k = await api('/v1/api-keys', { method: 'POST', body: JSON.stringify({ name }) }); setCreated(k); load() }
    catch (err) { setMsg(err.message) }
  }
  async function revoke(id) { try { await api(`/v1/api-keys/${id}/revoke`, { method: 'POST' }); load() } catch (e) { setMsg(e.message) } }
  async function rotate(id) { try { const k = await api(`/v1/api-keys/${id}/rotate`, { method: 'POST' }); setCreated(k); load() } catch (e) { setMsg(e.message) } }
  return (
    <div>
      <h2>API Keys</h2>
      {msg && <div className="error">{msg}</div>}
      {created && <div className="card"><div className="label">New key — copy now, shown once:</div><code style={{ wordBreak: 'break-all' }}>{created.raw_key}</code></div>}
      <div className="card">
        <form onSubmit={create}><input value={name} onChange={e => setName(e.target.value)} placeholder="Key name" /><button className="btn">Create key</button></form>
      </div>
      <div className="card">
        <table><thead><tr><th>Name</th><th>Prefix</th><th>Active</th><th>Daily</th><th>Monthly</th><th></th></tr></thead>
        <tbody>{keys.map(k => <tr key={k.id}><td>{k.name}</td><td><code>{k.key_prefix}…</code></td><td>{k.is_active ? 'Yes' : 'No'}</td><td>{k.daily_used}/{k.daily_limit}</td><td>{k.monthly_used}/{k.monthly_limit}</td><td><button className="btn secondary" onClick={() => rotate(k.id)}>Rotate</button> <button className="btn danger" onClick={() => revoke(k.id)}>Revoke</button></td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
