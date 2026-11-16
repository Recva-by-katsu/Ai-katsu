import { useEffect, useState } from 'react'
import { api, apiUpload } from '../api.js'

export default function Knowledge() {
  const [docs, setDocs] = useState([])
  const [file, setFile] = useState(null)
  const [collection, setCollection] = useState('default')
  const [query, setQuery] = useState('')
  const [results, setResults] = useState([])
  const [msg, setMsg] = useState('')
  async function load() { setDocs(await api('/v1/knowledge')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function upload(e) {
    e.preventDefault()
    if (!file) return
    const fd = new FormData(); fd.append('file', file); fd.append('collection', collection)
    try { await apiUpload('/v1/knowledge/upload', fd); setFile(null); load() } catch (err) { setMsg(err.message) }
  }
  async function search(e) {
    e.preventDefault()
    try { setResults(await api(`/v1/knowledge/search?q=${encodeURIComponent(query)}`)) } catch (err) { setMsg(err.message) }
  }
  async function remove(id) { try { await api(`/v1/knowledge/${id}`, { method: 'DELETE' }); load() } catch (e) { setMsg(e.message) } }
  return (
    <div>
      <h2>Knowledge Base (RAG)</h2>
      {msg && <div className="error">{msg}</div>}
      <div className="card">
        <h3>Upload document</h3>
        <form onSubmit={upload}>
          <input type="file" accept=".pdf,.txt,.docx,.md,.html" onChange={e => setFile(e.target.files[0])} />
          <input value={collection} onChange={e => setCollection(e.target.value)} placeholder="Collection" />
          <button className="btn">Upload & index</button>
        </form>
        <p className="label">PDF, TXT, DOCX, Markdown, HTML. Max 25MB.</p>
      </div>
      <div className="card">
        <h3>Search</h3>
        <form onSubmit={search}><input value={query} onChange={e => setQuery(e.target.value)} placeholder="Ask the knowledge base…" /><button className="btn">Search</button></form>
        {results.map((r, i) => <div key={i} className="card" style={{ marginTop: 8 }}><div className="label">[{i + 1}] {r.title} · score {r.score}</div><p>{r.content}</p><div className="label">{r.source_url}</div></div>)}
      </div>
      <div className="card">
        <table><thead><tr><th>Title</th><th>Collection</th><th>Trust</th><th>Chunks</th><th></th></tr></thead>
        <tbody>{docs.map(d => <tr key={d.id}><td>{d.title}</td><td>{d.collection}</td><td>{d.trust_level}</td><td>{d.chunks}</td><td><button className="btn danger" onClick={() => remove(d.id)}>Delete</button></td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
