import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Settings() {
  const [settings, setSettings] = useState({})
  const [key, setKey] = useState('')
  const [value, setValue] = useState('')
  const [msg, setMsg] = useState('')
  async function load() { setSettings(await api('/v1/admin/settings')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function save(e) {
    e.preventDefault()
    try { await api('/v1/admin/settings', { method: 'PUT', body: JSON.stringify({ key, value }) }); setKey(''); setValue(''); load() } catch (err) { setMsg(err.message) }
  }
  return (
    <div>
      <h2>System Settings</h2>
      {msg && <div className="error">{msg}</div>}
      <div className="card">
        <form onSubmit={save}>
          <input value={key} onChange={e => setKey(e.target.value)} placeholder="Key (e.g. research_interval_hours)" />
          <input value={value} onChange={e => setValue(e.target.value)} placeholder="Value" />
          <button className="btn">Save</button>
        </form>
      </div>
      <div className="card">
        <table><thead><tr><th>Key</th><th>Value</th></tr></thead>
        <tbody>{Object.entries(settings).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
