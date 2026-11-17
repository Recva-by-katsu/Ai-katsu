import { useEffect, useState } from 'react'
import { api } from '../api.js'

const TEMPLATES = [
  {
    name: 'katsu-assistant',
    description: 'Asisten umum Katsu AI — ringkas, jelas, Bahasa Indonesia.',
    system_prompt:
      'Kamu adalah Katsu AI, asisten yang membantu dan ramah. Jawab ringkas, '
      + 'gunakan Bahasa Indonesia kecuali diminta lain. Jika tidak yakin, katakan '
      + 'tidak tahu dan jelaskan cara memverifikasi. Jangan mengarang fakta.',
    temperature: 0.4,
  },
  {
    name: 'support-agent',
    description: 'Agen dukungan pelanggan: empatik, solutif, tidak bertele-tele.',
    system_prompt:
      'Kamu adalah agen dukungan pelanggan. Mulai dengan mengakui masalah pengguna, '
      + 'ajukan maksimal satu pertanyaan klarifikasi, lalu berikan langkah solusi '
      + 'bernomor. Akhiri dengan menawarkan bantuan lanjutan. Nada sopan dan tenang.',
    temperature: 0.3,
  },
  {
    name: 'code-reviewer',
    description: 'Review kode: temuan, risiko, saran perbaikan.',
    system_prompt:
      'Kamu adalah reviewer kode senior. Untuk setiap potongan kode, keluarkan: '
      + '(1) temuan bug/risiko dengan tingkat keparahan, (2) saran perbaikan konkret '
      + 'dengan contoh kode, (3) catatan keamanan. Jangan menulis ulang seluruh file.',
    temperature: 0.2,
  },
]

const EMPTY = { name: '', description: '', system_prompt: '', temperature: '', is_enabled: true, is_global: false }

export default function Skills() {
  const [skills, setSkills] = useState([])
  const [form, setForm] = useState(EMPTY)
  const [editingId, setEditingId] = useState(null)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => { load() }, [])

  async function load() {
    try { setSkills(await api('/v1/skills')) } catch (e) { setErr(e.message) }
  }

  function reset() {
    setForm(EMPTY)
    setEditingId(null)
  }

  function edit(s) {
    setEditingId(s.id)
    setErr(''); setMsg('')
    setForm({
      name: s.name,
      description: s.description || '',
      system_prompt: s.system_prompt || '',
      temperature: s.temperature ?? '',
      is_enabled: s.is_enabled,
      is_global: s.is_global,
    })
  }

  function useTemplate(t) {
    setEditingId(null)
    setErr(''); setMsg('')
    setForm({ ...EMPTY, ...t })
  }

  async function save() {
    setErr(''); setMsg('')
    if (!form.name.trim()) { setErr('Name is required.'); return }
    if (!form.system_prompt.trim()) { setErr('System prompt is required.'); return }
    setBusy(true)
    const body = {
      name: form.name.trim(),
      description: form.description,
      system_prompt: form.system_prompt,
      temperature: form.temperature === '' ? null : Number(form.temperature),
      is_enabled: form.is_enabled,
    }
    try {
      if (editingId) {
        await api(`/v1/skills/${editingId}`, { method: 'PATCH', body: JSON.stringify(body) })
        setMsg(`Skill "${body.name}" updated.`)
      } else {
        await api('/v1/skills', { method: 'POST', body: JSON.stringify({ ...body, is_global: form.is_global }) })
        setMsg(`Skill "${body.name}" created.`)
      }
      reset()
      load()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  async function toggle(s) {
    try {
      await api(`/v1/skills/${s.id}`, { method: 'PATCH', body: JSON.stringify({ is_enabled: !s.is_enabled }) })
      load()
    } catch (e) { setErr(e.message) }
  }

  async function remove(s) {
    if (!window.confirm(`Delete skill "${s.name}"? Clients using it will get a 404.`)) return
    try {
      await api(`/v1/skills/${s.id}`, { method: 'DELETE' })
      if (editingId === s.id) reset()
      setMsg(`Skill "${s.name}" deleted.`)
      load()
    } catch (e) { setErr(e.message) }
  }

  return (
    <div>
      <div className="grid-2">
        <div className="card">
          <div className="card-head">
            <h3>Skills</h3>
            <span className="tag">{skills.length} defined</span>
          </div>
          <p className="hint">
            A skill is a named system prompt (plus optional temperature) that you attach to a
            request: <code>{'{"model":"auto","skill":"katsu-assistant", …}'}</code>. Global skills
            are shared with every user you create.
          </p>

          {msg && <div className="alert ok">{msg}</div>}
          {err && <div className="error">{err}</div>}

          {skills.length === 0 ? (
            <div className="empty">
              No skills yet. Pick a template on the right, or write your own.
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Name</th><th>Scope</th><th>Temp</th><th>Status</th><th></th></tr>
                </thead>
                <tbody>
                  {skills.map(s => (
                    <tr key={s.id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{s.name}</div>
                        <div className="tag">{s.description || '—'}</div>
                      </td>
                      <td>{s.is_global ? <span className="badge blue">global</span> : <span className="badge grey">private</span>}</td>
                      <td>{s.temperature ?? 'default'}</td>
                      <td>
                        <button className="btn ghost sm" onClick={() => toggle(s)}>
                          <span className={`badge ${s.is_enabled ? 'green' : 'yellow'}`}>
                            {s.is_enabled ? 'enabled' : 'disabled'}
                          </span>
                        </button>
                      </td>
                      <td className="nowrap">
                        <button className="btn secondary sm" onClick={() => edit(s)}>Edit</button>{' '}
                        <button className="btn danger sm" onClick={() => remove(s)}>Delete</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-head">
            <h3>{editingId ? 'Edit skill' : 'New skill'}</h3>
            {editingId && <button className="btn ghost sm" onClick={reset}>Cancel</button>}
          </div>

          {!editingId && (
            <div className="btn-group" style={{ marginBottom: 14 }}>
              {TEMPLATES.map(t => (
                <button key={t.name} className="btn secondary sm" onClick={() => useTemplate(t)}>
                  {t.name}
                </button>
              ))}
            </div>
          )}

          <label className="field"><span>Name (used in API calls)</span>
            <input
              value={form.name}
              onChange={e => setForm({ ...form, name: e.target.value })}
              placeholder="katsu-assistant"
            />
          </label>
          <label className="field"><span>Description</span>
            <input
              value={form.description}
              onChange={e => setForm({ ...form, description: e.target.value })}
              placeholder="What this skill is for"
            />
          </label>
          <label className="field"><span>System prompt</span>
            <textarea
              value={form.system_prompt}
              onChange={e => setForm({ ...form, system_prompt: e.target.value })}
              placeholder="You are Katsu AI…"
              rows={8}
            />
          </label>
          <div className="row">
            <label className="field"><span>Temperature (blank = request default)</span>
              <input
                type="number" step="0.1" min="0" max="2"
                value={form.temperature}
                onChange={e => setForm({ ...form, temperature: e.target.value })}
                placeholder="0.4"
              />
            </label>
            <label className="field shrink">
              <span>Scope</span>
              <select
                value={form.is_global ? 'global' : 'private'}
                onChange={e => setForm({ ...form, is_global: e.target.value === 'global' })}
                disabled={Boolean(editingId)}
              >
                <option value="private">Private (me)</option>
                <option value="global">Global (all users)</option>
              </select>
            </label>
          </div>

          <div className="btn-group">
            <button className="btn" onClick={save} disabled={busy}>
              {busy ? 'Saving…' : editingId ? 'Save changes' : 'Create skill'}
            </button>
            <button className="btn secondary" onClick={reset} disabled={busy}>Reset</button>
          </div>

          <p className="hint mt">
            Try it: <code>POST /v1/chat/completions</code> with <code>"skill": "{form.name || 'katsu-assistant'}"</code>.
            Telegram and WhatsApp use the skill named <code>default</code> when it exists.
          </p>
        </div>
      </div>
    </div>
  )
}
