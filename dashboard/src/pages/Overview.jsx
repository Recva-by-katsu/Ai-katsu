import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Overview() {
  const [health, setHealth] = useState(null)
  const [usage, setUsage] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    Promise.all([api('/health'), api('/v1/usage')]).then(([h, u]) => { setHealth(h); setUsage(u) }).catch(e => setError(e.message))
  }, [])
  if (error) return <div className="error">{error}</div>
  if (!health) return <div>Loading…</div>
  return (
    <div>
      <h2>Overview</h2>
      <div className="grid">
        <div className="card"><div className="label">API Status</div><div className="stat">{health.status}</div><span className={`badge ${health.status === 'ok' ? 'green' : 'yellow'}`}>{health.status}</span></div>
        <div className="card"><div className="label">Database</div><div className="stat">{health.database}</div></div>
        <div className="card"><div className="label">Local AI (Ollama)</div><div className="stat">{health.ollama}</div></div>
        <div className="card"><div className="label">Disk free</div><div className="stat">{health.disk_free_gb} GB</div><div className="label">of {health.disk_total_gb} GB</div></div>
        <div className="card"><div className="label">Requests</div><div className="stat">{usage?.total_requests ?? 0}</div></div>
        <div className="card"><div className="label">Tokens</div><div className="stat">{usage?.total_tokens ?? 0}</div></div>
        <div className="card"><div className="label">Est. cost</div><div className="stat">${usage?.total_cost ?? 0}</div></div>
        <div className="card"><div className="label">Uptime</div><div className="stat">{health.uptime_seconds}s</div></div>
      </div>
      <div className="card">
        <h3>Quick start</h3>
        <p>API base: <code>/v1</code> · Chat: <code>POST /v1/chat/completions</code> · Models: <code>GET /v1/models</code></p>
        <p className="label">Create an API key under API Keys, then call the API with <code>Authorization: Bearer sk-katsu-…</code></p>
      </div>
    </div>
  )
}
