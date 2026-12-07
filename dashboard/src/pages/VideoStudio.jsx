import { useEffect, useRef, useState } from 'react'
import { api, apiStream, apiUpload, downloadFile } from '../api.js'

const baseTemplate = {
  schema_version: 1, name: 'My reference style', category: 'MLBB',
  reference_frame: { width: 1920, height: 1080, fps: 30 },
  resolution: '1080p', image_effect: 'none', transition: 'none',
  subtitle: { font_family: 'sans-serif', font_size_percent: 5, color: '#ffffff', x_percent: 50, y_percent: 85 },
}
const baseMetadata = { frame: { width: 1920, height: 1080, fps: 30 }, duration_seconds: 10 }
const pretty = value => JSON.stringify(value, null, 2)

export default function VideoStudio() {
  const [capabilities, setCapabilities] = useState(null)
  const [templates, setTemplates] = useState([])
  const [assets, setAssets] = useState([])
  const [projects, setProjects] = useState([])
  const [templateId, setTemplateId] = useState('')
  const [template, setTemplate] = useState(pretty(baseTemplate))
  const [metadata, setMetadata] = useState(pretty(baseMetadata))
  const [file, setFile] = useState(null)
  const [plan, setPlan] = useState('')
  const [selected, setSelected] = useState(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [rendering, setRendering] = useState(false)
  const [progress, setProgress] = useState(0)
  const abort = useRef(null)

  async function load() {
    const [c, t, a, p] = await Promise.all(['capabilities', 'templates', 'assets', 'projects'].map(path => api(`/v1/video/${path}`)))
    setCapabilities(c); setTemplates(t); setAssets(a); setProjects(p)
    return p
  }
  useEffect(() => {
    load().catch(e => setError(e.message))
    return () => abort.current?.abort()
  }, [])

  async function act(fn) {
    setBusy(true); setError(''); setMessage('')
    try { await fn() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  async function saveTemplate() {
    await api(`/v1/video/templates${templateId ? `/${templateId}` : ''}`, {
      method: templateId ? 'PUT' : 'POST', body: JSON.stringify(JSON.parse(template)),
    })
    await load(); setMessage('Template saved. Existing project snapshots are unchanged.')
  }
  function editTemplate(t) {
    setTemplateId(t.id); setTemplate(pretty(t.config)); setMessage(''); setError('')
  }
  function draft(a) {
    if (!templateId) { setError('Select a template first.'); return }
    if (a.kind === 'audio') { setError('Select a video or image for the visual timeline.'); return }
    setPlan(pretty({
      schema_version: 1, title: 'Reviewed clip', template_id: templateId,
      clips: [{ asset_id: a.id, start: 0, end: Math.min(a.metadata.duration_seconds, 30),
        reason: 'Manual selection — replace with your reason', confidence: 1, hook: '' }],
      captions: [], accept_30fps: false, accept_cover_crop: false, accept_silent_source: false,
    }))
    setMessage('Manual draft prepared, not AI detection. Review timestamps and explicit compatibility approvals.')
  }
  async function upload() {
    if (!file) throw new Error('Select a media file.')
    const form = new FormData()
    form.append('file', file); form.append('metadata', JSON.stringify(JSON.parse(metadata)))
    await apiUpload('/v1/video/assets', form)
    await load(); setMessage('Uploaded to the configured editor. Metadata is caller-declared, not automatically detected.')
  }
  async function createProject() {
    const p = await api('/v1/video/projects', { method: 'POST', body: JSON.stringify(JSON.parse(plan)) })
    setSelected(p); await load(); setMessage('Native project compiled. Review warnings before validation/render.')
  }
  async function render() {
    if (!selected || !window.confirm('Render this reviewed project? Source video audio is muted. Closing this page requests cancellation, but remote completion may be unknown.')) return
    const id = selected.id
    const controller = new AbortController()
    abort.current = controller
    setRendering(true); setProgress(0); setError(''); setMessage('')
    try {
      await apiStream(`/v1/video/projects/${id}/render?approved=true`, event => {
        if (event.type === 'progress') setProgress(event.progress)
        if (event.type === 'done') { setProgress(100); setMessage('Editor returned a completed render.') }
        if (event.type === 'error') setError(event.error)
      }, controller.signal)
    } catch (e) {
      setError(e.name === 'AbortError' ? 'Connection closed. Cancellation requested; remote outcome is not confirmed. Refresh status before any new attempt.' : e.message)
    } finally {
      abort.current = null; setRendering(false)
      try {
        await load()
        setSelected(await api(`/v1/video/projects/${id}`))
      } catch (e) { setError(e.message) }
    }
  }

  return <div>
    <div className="card">
      <div className="card-head"><h3>Video Studio · integration foundation</h3><span className="tag">{capabilities?.enabled ? 'Editor configured' : 'Editor disabled'}</span></div>
      <p className="hint">Manual template / editing-plan workflow connected to the backend. AI video analysis, trends and distributed workers are not available in this release. Rendering runs on the configured Abekyo server, not your phone.</p>
      <details><summary>Verified editor limitations</summary><ul>{capabilities?.limitations.map(text => <li key={text}>{text}</li>)}</ul></details>
      {error && <div className="error" role="alert">{error}</div>}
      {message && <div className="alert ok" role="status">{message}</div>}
      <button className="btn secondary sm" disabled={busy} onClick={() => act(async () => {
        await load()
        if (selected) setSelected(await api(`/v1/video/projects/${selected.id}`))
      })}>Refresh status</button>
    </div>
    <div className="grid-2">
      <div className="card">
        <h3>1 · Template manager</h3>
        <label className="field"><span>Saved templates</span><select value={templateId} onChange={e => {
          const t = templates.find(t => t.id === e.target.value)
          if (t) editTemplate(t)
          else { setTemplateId(''); setTemplate(pretty(baseTemplate)) }
        }}><option value="">New template</option>{templates.map(t => <option key={t.id} value={t.id}>{t.config.name} · {t.reference_summary?.aspect_ratio || 'source ratio'}</option>)}</select></label>
        <p className="hint">Set reference_frame from the reference video, not the game category. Set it to null only to fall back to source ratio. Config JSON is editable; observations do not imply applied effects.</p>
        <label className="field"><span>Template configuration / inspection</span><textarea rows={16} value={template} onChange={e => setTemplate(e.target.value)} spellCheck={false} /></label>
        <div className="btn-group">
          <button className="btn" disabled={busy} onClick={() => act(saveTemplate)}>{templateId ? 'Save changes' : 'Create template'}</button>
          <button className="btn secondary" disabled={busy || !templateId} onClick={() => act(async () => {
            const t = await api(`/v1/video/templates/${templateId}/duplicate`, { method: 'POST' })
            await load(); editTemplate(t)
          })}>Duplicate</button>
          <button className="btn danger" disabled={busy || !templateId} onClick={() => {
            if (window.confirm('Delete this template? Project snapshots remain intact.')) act(async () => {
              await api(`/v1/video/templates/${templateId}`, { method: 'DELETE' })
              setTemplateId(''); setTemplate(pretty(baseTemplate)); await load()
            })
          }}>Delete</button>
        </div>
      </div>
      <div className="card">
        <h3>2 · Upload reference / source segment / music</h3>
        <p className="hint">Upload content you have rights to use. Upstream checks magic bytes. Enter actual media metadata yourself for now; this is not reference analysis. Pre-trim source segments: upstream has no video trim-in. Files are stored on Abekyo, not on shared local disks.</p>
        <label className="field"><span>Media file</span><input type="file" accept="video/*,image/*,audio/*" onChange={e => setFile(e.target.files[0] || null)} /></label>
        <label className="field"><span>Declared metadata (audio: frame fields are unused)</span><textarea rows={9} value={metadata} onChange={e => setMetadata(e.target.value)} spellCheck={false} /></label>
        <button className="btn" disabled={busy || !capabilities?.enabled || !file} onClick={() => act(upload)}>Upload to editor</button>
        <div className="table-wrap"><table><thead><tr><th>Asset</th><th>Type</th><th>Action</th></tr></thead><tbody>{assets.map(a => <tr key={a.id}>
          <td><code>{a.id}</code><div className="hint">{a.metadata.frame.width} × {a.metadata.frame.height} · {a.metadata.duration_seconds}s</div></td><td>{a.kind}</td>
          <td><button className="btn secondary sm" disabled={busy || !templateId} onClick={() => draft(a)}>Draft plan</button></td>
        </tr>)}</tbody></table></div>
      </div>
    </div>
    <div className="grid-2">
      <div className="card">
        <h3>3 · Editing plan</h3>
        <p className="hint">Choose a template, then an asset → Draft plan. Edit ordered clips/captions here. Set compatibility approvals only after review. Non-zero trim-in and unsupported ratios are rejected, not ignored.</p>
        <label className="field"><span>Plan JSON</span><textarea rows={18} value={plan} onChange={e => setPlan(e.target.value)} spellCheck={false} /></label>
        <button className="btn" disabled={busy || !plan} onClick={() => act(createProject)}>Compile native project</button>
      </div>
      <div className="card">
        <h3>4 · Projects & server render</h3>
        <label className="field"><span>Project</span><select disabled={rendering} value={selected?.id || ''} onChange={e => setSelected(projects.find(p => p.id === e.target.value) || null)}>
          <option value="">Select project</option>{projects.map(p => <option key={p.id} value={p.id}>{p.title} · {p.status}</option>)}
        </select></label>
        {selected && <>
          <p><b>{selected.status}</b> · {rendering ? progress : selected.progress}%</p>
          <progress aria-label="Render progress" value={rendering ? progress : selected.progress} max="100" style={{ width: '100%' }} />
          {selected.error && <div className="error">{selected.error}</div>}
          <details open><summary>Review warnings</summary><ul>{selected.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></details>
          <details><summary>Review stored editing plan</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{pretty(selected.plan)}</pre></details>
          <div className="btn-group mt">
            <button className="btn secondary" disabled={busy} onClick={() => act(() => downloadFile(`/v1/video/projects/${selected.id}/native`, 'abekyo-project.json'))}>Native JSON</button>
            <button className="btn secondary" disabled={busy || rendering || !capabilities?.enabled} onClick={() => act(async () => {
              const result = await api(`/v1/video/projects/${selected.id}/validate`, { method: 'POST' })
              setMessage(`Editor validation: ${pretty(result)}`)
            })}>Validate on editor</button>
            <button className="btn" disabled={busy || rendering || selected.status !== 'DRAFT' || !capabilities?.enabled} onClick={render}>Approve & render</button>
            {rendering && <button className="btn danger" onClick={() => abort.current?.abort()}>Request cancellation</button>}
            <button className="btn secondary" disabled={busy || !selected.download_available} onClick={() => act(() => downloadFile(`/v1/video/projects/${selected.id}/download`, 'katsu-render.mp4'))}>Download MP4</button>
          </div>
        </>}
      </div>
    </div>
  </div>
}
