import { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

// Chat playground: text + image (vision) + skill + model, straight against the
// same OpenAI-compatible endpoint clients use.
export default function Playground() {
  const [models, setModels] = useState([])
  const [installed, setInstalled] = useState([])
  const [skills, setSkills] = useState([])
  const [model, setModel] = useState('auto')
  const [skill, setSkill] = useState('')
  const [image, setImage] = useState(null) // data URL
  const [prompt, setPrompt] = useState('')
  const [messages, setMessages] = useState([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [meta, setMeta] = useState(null)
  const fileRef = useRef(null)
  const endRef = useRef(null)

  useEffect(() => {
    api('/v1/models').then(d => setModels(d.data || [])).catch(() => {})
    api('/v1/skills').then(setSkills).catch(() => {})
    api('/v1/admin/models').then(d => setInstalled(d.installed || [])).catch(() => {})
  }, [])

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, busy])

  const visionModel = models.find(m => m.owned_by === 'ollama-vision')?.id || 'qwen2.5vl:3b'
  const visionReady = installed.some(m => m === visionModel || m?.startsWith?.(visionModel))

  function pickImage(file) {
    if (!file) return
    if (!file.type.startsWith('image/')) { setError('Only image files are supported.'); return }
    if (file.size > 10 * 1024 * 1024) { setError('Image is larger than 10 MB.'); return }
    const reader = new FileReader()
    reader.onload = () => { setImage({ name: file.name, dataUrl: reader.result }); setError('') }
    reader.readAsDataURL(file)
  }

  async function send() {
    const text = prompt.trim()
    if (!text && !image) { setError('Write a message or attach an image.'); return }
    setError(''); setBusy(true); setMeta(null)
    const parts = []
    parts.push({ type: 'text', text: text || 'Jelaskan isi gambar ini.' })
    if (image) parts.push({ type: 'image_url', image_url: { url: image.dataUrl } })

    const userMsg = { role: 'user', content: image ? parts : (text || '') }
    const history = [...messages, userMsg]
    setMessages(history)
    setPrompt('')
    const attached = image
    setImage(null)
    if (fileRef.current) fileRef.current.value = ''

    const started = performance.now()
    try {
      const body = {
        model: image ? (model === 'auto' ? 'auto' : model) : model,
        messages: history.map(m => ({ role: m.role, content: m.content })),
      }
      if (skill) body.skill = skill
      const res = await api('/v1/chat/completions', { method: 'POST', body: JSON.stringify(body) })
      const content = res.choices?.[0]?.message?.content ?? ''
      setMessages([...history, { role: 'assistant', content }])
      setMeta({
        model: res.model, provider: res.provider,
        tokens: res.usage?.total_tokens, ms: Math.round(performance.now() - started),
        usedImage: Boolean(attached),
      })
    } catch (e) {
      setError(e.message)
      setMessages(history)
    } finally {
      setBusy(false)
    }
  }

  function reset() { setMessages([]); setMeta(null); setError(''); setImage(null) }

  return (
    <div className="grid-2">
      <div className="card">
        <div className="card-head">
          <h3>Playground</h3>
          <button className="btn ghost sm" onClick={reset} disabled={busy || !messages.length}>Clear</button>
        </div>

        <div className="chat-log">
          {messages.length === 0 && (
            <div className="empty">
              Try a text prompt, or attach a photo (jpg/png) to test vision.
              {!visionReady && <> Vision needs <code>{visionModel}</code> installed.</>}
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`bubble ${m.role}`}>
              {Array.isArray(m.content) ? (
                <>
                  {m.content.filter(p => p.type === 'text').map((p, j) => <div key={j}>{p.text}</div>)}
                  {m.content.filter(p => p.type === 'image_url').map((p, j) => (
                    <img key={j} src={p.image_url.url} alt="attachment" className="chat-img" />
                  ))}
                </>
              ) : <div style={{ whiteSpace: 'pre-wrap' }}>{m.content}</div>}
            </div>
          ))}
          {busy && <div className="bubble assistant"><span className="tag">thinking…</span></div>}
          <div ref={endRef} />
        </div>

        {meta && (
          <p className="hint mt">
            {meta.model} · {meta.provider} · {meta.tokens} tokens · {(meta.ms / 1000).toFixed(1)}s
            {meta.usedImage && ' · image'}
          </p>
        )}

        {error && <div className="error">{error}</div>}
        {!visionReady && (
          <div className="alert warn">
            Vision model <code>{visionModel}</code> is not installed yet. Pull it once:
            <pre className="mb0" style={{ marginTop: 8 }}>docker compose exec ollama ollama pull {visionModel}</pre>
          </div>
        )}

        <div className="row" style={{ marginBottom: 10 }}>
          <label className="field shrink" style={{ minWidth: 150 }}>
            <span>Model</span>
            <select value={model} onChange={e => setModel(e.target.value)}>
              <option value="auto">auto (router)</option>
              {models.map(m => <option key={m.id} value={m.id}>{m.id}</option>)}
            </select>
          </label>
          <label className="field shrink" style={{ minWidth: 170 }}>
            <span>Skill</span>
            <select value={skill} onChange={e => setSkill(e.target.value)}>
              <option value="">— none —</option>
              {skills.map(s => <option key={s.id} value={s.name}>{s.name}</option>)}
            </select>
          </label>
          <label className="field shrink">
            <span>Image</span>
            <input
              ref={fileRef} type="file" accept="image/*"
              onChange={e => pickImage(e.target.files?.[0])}
              style={{ paddingTop: 7 }}
            />
          </label>
        </div>

        {image && (
          <div className="inline" style={{ marginBottom: 10 }}>
            <img src={image.dataUrl} alt={image.name} className="chat-thumb" />
            <span className="tag">{image.name}</span>
            <button className="btn ghost sm" onClick={() => { setImage(null); if (fileRef.current) fileRef.current.value = '' }}>Remove</button>
          </div>
        )}

        <textarea
          value={prompt}
          onChange={e => setPrompt(e.target.value)}
          placeholder="Tanya apa saja, atau lampirkan gambar lalu tanyakan isinya…"
          rows={3}
          onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send() }}
        />
        <div className="btn-group">
          <button className="btn" onClick={send} disabled={busy}>{busy ? 'Sending…' : 'Send'}</button>
          <span className="tag" style={{ alignSelf: 'center' }}>Ctrl/⌘ + Enter</span>
        </div>
      </div>

      <div className="card">
        <h3>How it works</h3>
        <p className="hint">
          This page calls the same endpoint your applications use, so whatever works here works from
          your code, Telegram or WhatsApp.
        </p>
        <p className="label">Equivalent request</p>
        <pre className="mb0">{`curl -s https://<API_DOMAIN>/v1/chat/completions \\
  -H "Authorization: Bearer $KATSU_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "auto",
    "skill": "${skill || 'katsu-assistant'}",
    "messages": [{
      "role": "user",
      "content": [
        {"type": "text", "text": "apa isi gambar ini?"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,..."}}
      ]
    }]
  }'`}</pre>

        <p className="label mt">Model status</p>
        <table><tbody>
          <tr>
            <td>Text model</td>
            <td>{installed.length ? installed.join(', ') : <span className="tag">none installed</span>}</td>
          </tr>
          <tr>
            <td>Vision model</td>
            <td>
              <code>{visionModel}</code>{' '}
              <span className={`badge ${visionReady ? 'green' : 'yellow'}`}>
                {visionReady ? 'installed' : 'not installed'}
              </span>
            </td>
          </tr>
        </tbody></table>

        <p className="label mt">Image rules</p>
        <ul className="hint" style={{ paddingLeft: 18, margin: 0 }}>
          <li>Attach base64 <code>data:</code> URLs only — remote URLs are refused (SSRF safety).</li>
          <li>Max 10 MB per image (<code>VISION_MAX_IMAGE_MB</code>).</li>
          <li>When <code>model</code> is <code>auto</code> and the request contains an image, the router
            switches to <code>{visionModel}</code> automatically.</li>
        </ul>
      </div>
    </div>
  )
}
