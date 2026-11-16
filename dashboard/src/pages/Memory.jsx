import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Memory() {
  const [items, setItems] = useState([])
  const [content, setContent] = useState('')
  const [kind, setKind] = useState('fact')
  const [q, setQ] = useState('')
  const [msg, setMsg] = useState('')
  async function load(query = '') { setItems(await api(`/v1/memory${query ? `?q=${encodeURIComponent(query)}` : ''}`)) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function add(e) {
    e.preventDefault()
    try { await api('/v1/memory', { method: 'POST', body: JSON.stringify({ kind, content }) }); setContent(''); load(q) } catch (err) { setMsg(err.message) }
  }
  async function remove(id) { try { await api(`/v1/memory/${id}`, { method: 'DELETE' }); load(q) } catch (e) { setMsg(e.message) } }
  return (
    <div>
      <h2>Memory</h2>
      {msg && <div className="error">{msg}</div>}
      <div className="card">
        <form onSubmit={add}>
          <select value={kind} onChange={e => setKind(e.target.value)}><option value="fact">Fact</option><option value="preference">Preference</option><option value="project">Project</option><option value="summary">Summary</option></select>
          <textarea value={content} onChange={e => setContent(e.target.value)} placeholder="Memory content…" required />
          <button className="btn">Save memory</button>
        </form>
      </div>
      <div className="card">
        <input value={q} onChange={e => setQ(e.target.value)} placeholder="Search memory…" />
        <button className="btn secondary" onClick={() => load(q)}>Search</button>
        <table><thead><tr><th>Kind</th><th>Content</th><th>Expires</th><th></th></tr></thead>
        <tbody>{items.map(m => <tr key={m.id}><td>{m.kind}</td><td>{m.content}</td><td>{m.expires_at || '—'}</td><td><button className="btn danger" onClick={() => remove(m.id)}>Delete</button></td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
