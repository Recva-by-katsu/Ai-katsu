import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api.js'

function fmt(n) {
  const v = Number(n || 0)
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}k`
  return v.toString()
}

function Badge({ ok, text }) {
  return <span className={`badge ${ok ? 'green' : 'red'}`}>{text}</span>
}

export default function Overview() {
  const [health, setHealth] = useState(null)
  const [usage, setUsage] = useState(null)
  const [models, setModels] = useState([])
  const [skills, setSkills] = useState([])
  const [keys, setKeys] = useState([])
  const [error, setError] = useState('')

  useEffect(() => {
    let alive = true
    Promise.all([
      api('/health'),
      api('/v1/usage').catch(() => ({})),
      api('/v1/models').catch(() => ({ data: [] })),
      api('/v1/skills').catch(() => []),
      api('/v1/api-keys').catch(() => []),
    ]).then(([h, u, m, s, k]) => {
      if (!alive) return
      setHealth(h); setUsage(u); setModels(m?.data || []); setSkills(s); setKeys(k)
    }).catch(e => alive && setError(e.message))
    return () => { alive = false }
  }, [])

  if (error) return <div className="error">{error}</div>

  if (!health) {
    return (
      <div className="grid">
        {[0, 1, 2, 3].map(i => (
          <div className="tile" key={i}>
            <div className="skeleton" style={{ width: '50%', marginBottom: 10 }} />
            <div className="skeleton" style={{ width: '70%', height: 22 }} />
          </div>
        ))}
      </div>
    )
  }

  const localModels = models.filter(m => m.owned_by === 'ollama' && m.id !== 'auto')
  const activeKeys = keys.filter(k => k.is_active).length
  const recent = usage?.recent || []

  return (
    <div>
      <div className="grid">
        <div className="tile accent">
          <div className="label">API status</div>
          <div className="stat">{health.status === 'ok' ? 'Healthy' : 'Degraded'}</div>
          <div><Badge ok={health.status === 'ok'} text={health.status} /> <span className="tag">v{health.version}</span></div>
        </div>
        <div className="tile">
          <div className="label">Requests</div>
          <div className="stat">{fmt(usage?.total_requests)}</div>
          <div className="tag">{fmt(usage?.total_tokens)} tokens</div>
        </div>
        <div className="tile">
          <div className="label">Estimated cost</div>
          <div className="stat">${Number(usage?.total_cost || 0).toFixed(2)}</div>
          <div className="tag">external providers only</div>
        </div>
        <div className="tile">
          <div className="label">Local model</div>
          <div className="stat stat-sm">{localModels[0]?.id || 'none'}</div>
          <div><Badge ok={health.ollama === 'ok'} text={health.ollama === 'ok' ? 'ollama ready' : 'ollama down'} /></div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-head"><h3>System health</h3><span className="tag">uptime {Math.floor((health.uptime_seconds || 0) / 60)} min</span></div>
          <table><tbody>
            <tr><td>API</td><td><Badge ok={health.status === 'ok'} text={health.status} /></td><td className="tag">/health</td></tr>
            <tr><td>PostgreSQL</td><td><Badge ok={health.database === 'ok'} text={health.database} /></td><td className="tag">pgvector</td></tr>
            <tr><td>Ollama</td><td><Badge ok={health.ollama === 'ok'} text={health.ollama} /></td><td className="tag">{localModels.length} model(s)</td></tr>
            <tr><td>Disk free</td><td>{health.disk_free_gb} GB</td><td className="tag">of {health.disk_total_gb} GB</td></tr>
            <tr><td>API keys</td><td>{activeKeys} active</td><td className="tag">{keys.length} total</td></tr>
            <tr><td>Skills</td><td>{skills.length}</td><td className="tag">named system prompts</td></tr>
          </tbody></table>
        </div>

        <div className="card">
          <div className="card-head"><h3>Quick actions</h3></div>
          <div className="btn-group" style={{ marginBottom: 14 }}>
            <Link className="btn" to="/skills">Create a skill</Link>
            <Link className="btn secondary" to="/providers">Add a provider</Link>
            <a className="btn secondary" href="/v1/docs/openapi.json" download>Download OpenAPI JSON</a>
            <a className="btn secondary" href="/v1/docs/api.md" download>Download API guide</a>
            <Link className="btn secondary" to="/api-keys">New API key</Link>
          </div>
          <p className="label">Call the API</p>
          <pre className="mb0">{`curl ${window.location.origin.replace(/:\d+$/, '')}/v1/chat/completions \\
  -H "Authorization: Bearer sk-katsu-..." \\
  -H "Content-Type: application/json" \\
  -d '{"model":"auto","skill":"default","messages":[{"role":"user","content":"Halo"}]}'`}</pre>
          <p className="hint mt">Without TLS (private network) use the API domain over HTTP only for testing.</p>
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h3>Recent requests</h3><Link to="/usage" className="tag">All usage →</Link></div>
        {recent.length === 0 ? (
          <div className="empty">No requests yet. Try the curl above, or use the Playground.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Model</th><th>Provider</th><th>Tokens</th><th>Cost</th></tr></thead>
              <tbody>
                {recent.slice(0, 8).map((r, i) => (
                  <tr key={i}>
                    <td className="nowrap tag">{(r.created_at || '').slice(0, 19).replace('T', ' ')}</td>
                    <td><code>{r.model}</code></td>
                    <td>{r.provider}</td>
                    <td>{fmt(r.total_tokens)}</td>
                    <td>${Number(r.estimated_cost || 0).toFixed(4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
