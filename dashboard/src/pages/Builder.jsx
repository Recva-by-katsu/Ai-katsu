import { useEffect, useMemo, useState } from 'react'
import { api, downloadFile } from '../api.js'

// Builder / sandbox: the AI builds a project inside an isolated container, we
// watch the command log, then download the result as a ZIP. Every command is
// vetted by the backend before it runs (see backend/app/services/sandbox.py).

const PRESETS = [
  { label: 'Static site', cmd: "mkdir -p site && printf '<!doctype html>\\n<title>Katsu</title>\\n<h1>Hello</h1>' > site/index.html && ls site" },
  { label: 'Python env', cmd: 'python3 -m venv .venv && .venv/bin/pip install --quiet requests && .venv/bin/python -c "import requests; print(requests.__version__)"' },
  { label: 'npm project', cmd: 'npm init -y >/dev/null && npm install --silent --no-audit --no-fund lodash && node -e "console.log(require(\'lodash\').VERSION)"' },
  { label: 'Render video', cmd: 'ffmpeg -y -f lavfi -i testsrc=size=640x360:rate=25 -t 3 -pix_fmt yuv420p demo.mp4 && ls -lh demo.mp4' },
]

function riskBadge(level) {
  const cls = level === 'high' ? 'red' : level === 'medium' ? 'yellow' : 'green'
  return <span className={`badge ${cls}`}>{level}</span>
}

function statusBadge(status) {
  const cls = status === 'approved' ? 'green' : status === 'pending' ? 'yellow' : 'grey'
  return <span className={`badge ${cls}`}>{status}</span>
}

export default function Builder() {
  const [status, setStatus] = useState(null)
  const [statusError, setStatusError] = useState('')
  const [jobs, setJobs] = useState([])
  const [title, setTitle] = useState('')
  const [goal, setGoal] = useState('')
  const [current, setCurrent] = useState(null)
  const [cmd, setCmd] = useState('')
  const [files, setFiles] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function loadStatus() {
    try {
      setStatus(await api('/v1/sandbox/status'))
      setStatusError('')
    } catch (e) {
      setStatusError(e.message)
    }
  }

  async function loadJobs() {
    try {
      setJobs(await api('/v1/sandbox/jobs'))
    } catch (e) {
      setError(e.message)
    }
  }

  useEffect(() => { loadStatus(); loadJobs() }, [])

  async function openJob(id) {
    try {
      setCurrent(await api(`/v1/sandbox/jobs/${id}`))
      setError('')
      loadFiles(id)
    } catch (e) {
      setError(e.message)
    }
  }

  async function loadFiles(id) {
    const jobId = id || current?.id
    if (!jobId) return
    try {
      const data = await api(`/v1/sandbox/jobs/${jobId}/files`)
      setFiles(data.files || [])
    } catch {
      setFiles([])
    }
  }

  async function createJob() {
    setBusy(true); setError('')
    try {
      const job = await api('/v1/sandbox/jobs', {
        method: 'POST',
        body: JSON.stringify({ title: title.trim() || 'Untitled build', goal: goal.trim() }),
      })
      setTitle(''); setGoal('')
      setCurrent({ ...job, commands: [] })
      setFiles([])
      await loadJobs()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function approve() {
    if (!current) return
    setBusy(true); setError('')
    try {
      const job = await api(`/v1/sandbox/jobs/${current.id}/approve`, { method: 'POST' })
      setCurrent({ ...current, ...job })
      await loadJobs()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function run(command) {
    const text = (command ?? cmd).trim()
    if (!current || !text) return
    setBusy(true); setError('')
    try {
      const res = await api(`/v1/sandbox/jobs/${current.id}/exec`, {
        method: 'POST',
        body: JSON.stringify({ cmd: text }),
      })
      setCurrent(prev => ({
        ...prev,
        commands: [...(prev.commands || []), {
          id: res.id, cmd: text, risk: res.risk, exit_code: res.exit_code,
          stdout: res.stdout, stderr: res.stderr, duration_ms: res.duration_ms,
          created_at: new Date().toISOString(),
        }],
      }))
      setCmd('')
      loadFiles(current.id)
      if (res.exit_code !== 0) setError(`Command exited with code ${res.exit_code}`)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function removeJob() {
    if (!current) return
    if (!window.confirm(`Delete workspace "${current.title || current.id}"? Files inside are lost.`)) return
    setBusy(true)
    try {
      await api(`/v1/sandbox/jobs/${current.id}`, { method: 'DELETE' })
      setCurrent(null); setFiles([])
      await loadJobs()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function downloadZip() {
    if (!current) return
    try {
      const name = (current.title || current.id).replace(/[^A-Za-z0-9._-]+/g, '-').slice(0, 60)
      await downloadFile(`/v1/sandbox/jobs/${current.id}/archive`, `${name}.zip`)
    } catch (e) {
      setError(e.message)
    }
  }

  const tools = useMemo(() => {
    const t = status?.tools || {}
    if (Array.isArray(t)) return t
    return Object.entries(t).map(([name, version]) => ({ name, version }))
  }, [status])

  const runnerOk = status?.runner === 'ok'
  const needsApproval = status?.require_approval !== false
  const approved = current?.status === 'approved'

  return (
    <div className="grid-2">
      <div className="card">
        <div className="card-head">
          <h3>Builder &amp; sandbox</h3>
          <button className="btn ghost sm" onClick={() => { loadStatus(); loadJobs() }} disabled={busy}>Refresh</button>
        </div>

        <p className="hint">
          The AI runs commands inside an isolated container (no host files, no database) and hands the
          result back as a ZIP. Every command is vetted first; risky ones need an approved job.
        </p>

        {status ? (
          <div className="btn-group mt">
            <span className={`badge ${runnerOk ? 'green' : 'red'}`}>runner: {status.runner}</span>
            <span className={`badge ${needsApproval ? 'yellow' : 'grey'}`}>
              approval: {needsApproval ? 'required' : 'off'}
            </span>
            <span className="badge blue">timeout: {status.max_timeout}s</span>
            <span className="badge blue">{status.max_commands_per_day}/day</span>
          </div>
        ) : (
          <div className="error mt">{statusError || 'Checking sandbox…'}</div>
        )}

        {status && !status.enabled && (
          <div className="error mt">
            Sandbox disabled. Set <code>SANDBOX_TOKEN</code> in <code>.env</code> and restart the backend.
          </div>
        )}

        {tools.length > 0 && (
          <div className="tool-grid mt">
            {tools.map(t => (
              <div key={t.name} className="tool-chip">
                <strong>{t.name}</strong>
                <span className={String(t.version) === 'unavailable' ? 'warn' : ''}>
                  {t.version || t.ok ? String(t.version || 'ok') : '—'}
                </span>
              </div>
            ))}
          </div>
        )}

        <h4 className="mt">New job</h4>
        <label className="field">
          <span>Title</span>
          <input value={title} onChange={e => setTitle(e.target.value)} placeholder="Company profile website" />
        </label>
        <label className="field">
          <span>What should be built? (context for the AI)</span>
          <textarea rows={3} value={goal} onChange={e => setGoal(e.target.value)}
            placeholder="Static site 3 halaman: home, layanan, kontak. Bahasa Indonesia." />
        </label>
        <button className="btn mt" onClick={createJob} disabled={busy || !status?.enabled}>Create workspace</button>

        <h4 className="mt">Jobs</h4>
        {jobs.length === 0 ? (
          <div className="empty">No workspaces yet.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>Title</th><th>Status</th><th>Cmds</th><th /></tr>
              </thead>
              <tbody>
                {jobs.map(j => (
                  <tr key={j.id} className={current?.id === j.id ? 'selected' : ''}>
                    <td>{j.title || j.id.slice(0, 8)}</td>
                    <td>{statusBadge(j.status)}</td>
                    <td className="mono">{j.command_count ?? 0}</td>
                    <td><button className="btn ghost sm" onClick={() => openJob(j.id)}>Open</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-head">
          <h3>{current ? (current.title || 'Workspace') : 'Command log'}</h3>
          {current && (
            <div className="btn-group">
              {needsApproval && !approved && (
                <button className="btn sm" onClick={approve} disabled={busy}>Approve</button>
              )}
              <button className="btn secondary sm" onClick={downloadZip} disabled={busy || !files.length}>
                Download ZIP
              </button>
              <button className="btn danger sm" onClick={removeJob} disabled={busy}>Delete</button>
            </div>
          )}
        </div>

        {!current ? (
          <div className="empty">
            Open a job to run commands, or create one on the left. The downloaded ZIP is the finished project.
          </div>
        ) : (
          <>
            <div className="btn-group">
              {statusBadge(current.status)}
              <span className="badge grey mono">{current.id.slice(0, 8)}</span>
              <span className="badge blue">{files.length} file(s)</span>
            </div>
            {current.goal && <p className="hint mt">{current.goal}</p>}

            <div className="console mt">
              {(current.commands || []).length === 0 && <div className="dim">$ waiting for the first command…</div>}
              {(current.commands || []).map(c => (
                <div key={c.id} className="console-entry">
                  <div className="console-cmd">
                    <span className="prompt">$</span> {c.cmd}
                    <span className="console-meta">
                      {riskBadge(c.risk)}
                      <span className={c.exit_code === 0 ? 'badge green' : 'badge red'}>exit {c.exit_code}</span>
                      <span className="dim">{c.duration_ms} ms</span>
                    </span>
                  </div>
                  {c.stdout && <pre className="console-out">{c.stdout}</pre>}
                  {c.stderr && <pre className="console-out err">{c.stderr}</pre>}
                </div>
              ))}
            </div>

            <label className="field mt">
              <span>Command</span>
              <textarea rows={2} className="mono" value={cmd} onChange={e => setCmd(e.target.value)}
                placeholder="mkdir -p site && printf '<h1>Hi</h1>' > site/index.html"
                onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) run() }} />
            </label>
            <div className="btn-group">
              <button className="btn" onClick={() => run()} disabled={busy || !cmd.trim()}>
                {busy ? 'Running…' : 'Run'}
              </button>
              <button className="btn ghost sm" onClick={() => loadFiles()} disabled={busy}>Refresh files</button>
            </div>
            <div className="btn-group mt">
              {PRESETS.map(p => (
                <button key={p.label} className="btn ghost sm" onClick={() => setCmd(p.cmd)} disabled={busy}>
                  {p.label}
                </button>
              ))}
            </div>

            {files.length > 0 && (
              <div className="table-wrap mt">
                <table>
                  <thead><tr><th>File</th><th>Size</th></tr></thead>
                  <tbody>
                    {files.map(f => (
                      <tr key={f.path}>
                        <td className="mono">{f.path}</td>
                        <td className="mono">{f.bytes} B</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}

        {error && <div className="error mt">{error}</div>}
      </div>
    </div>
  )
}
