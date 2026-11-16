import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Usage() {
  const [usage, setUsage] = useState(null)
  useEffect(() => { api('/v1/usage').then(setUsage).catch(() => {}) }, [])
  if (!usage) return <div>Loading…</div>
  const max = Math.max(...usage.by_day.map(d => d.requests), 1)
  return (
    <div>
      <h2>Usage Analytics</h2>
      <div className="grid">
        <div className="card"><div className="label">Requests</div><div className="stat">{usage.total_requests}</div></div>
        <div className="card"><div className="label">Tokens</div><div className="stat">{usage.total_tokens}</div></div>
        <div className="card"><div className="label">Cost</div><div className="stat">${usage.total_cost}</div></div>
      </div>
      <div className="card">
        <h3>Requests by day</h3>
        {usage.by_day.length === 0 ? <p className="label">No usage yet.</p> : usage.by_day.map(d => (
          <div key={d.date} style={{ marginBottom: 8 }}><div className="label">{d.date} — {d.requests} req · {d.tokens} tokens · ${d.cost.toFixed(4)}</div><div className="bar"><div style={{ width: `${(d.requests / max) * 100}%` }} /></div></div>
        ))}
      </div>
      <div className="card">
        <h3>Recent</h3>
        <table><thead><tr><th>Model</th><th>Provider</th><th>Tokens</th><th>Cost</th><th>Time</th></tr></thead>
        <tbody>{usage.recent.map(r => <tr key={r.id}><td>{r.model}</td><td>{r.provider}</td><td>{r.total_tokens}</td><td>${r.estimated_cost.toFixed(4)}</td><td>{r.created_at}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
