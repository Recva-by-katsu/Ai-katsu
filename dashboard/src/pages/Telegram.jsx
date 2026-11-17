import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Telegram() {
  const [settings, setSettings] = useState({})
  const [status, setStatus] = useState(null)
  const [links, setLinks] = useState([])
  const [chatId, setChatId] = useState('')
  const [webhookUrl, setWebhookUrl] = useState('')
  const [token, setToken] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState('')

  useEffect(() => { load() }, [])

  async function load() {
    try {
      const s = await api('/v1/admin/settings')
      setSettings(s)
      setLinks(await api('/v1/admin/telegram/links'))
      const st = await api('/v1/admin/telegram/status')
      setStatus(st)
      setWebhookUrl(prev => prev || st.expected_webhook_url || '')
    } catch (e) { setMsg(e.message) }
  }

  async function refreshStatus() {
    try { setStatus(await api('/v1/admin/telegram/status')) } catch (e) { setMsg(e.message) }
  }

  async function saveToken() {
    if (!token.trim()) { setMsg('Paste the token from @BotFather first.'); return }
    setBusy('token')
    try {
      await api('/v1/admin/settings', {
        method: 'PUT',
        body: JSON.stringify({ key: 'telegram_bot_token', value: token.trim() }),
      })
      setToken('')
      setMsg('Bot token saved (stored masked in the database).')
      await load()
    } catch (e) { setMsg(e.message) } finally { setBusy('') }
  }

  async function setupAll() {
    setBusy('setup')
    setMsg('')
    try {
      if (token.trim()) {
        await api('/v1/admin/settings', {
          method: 'PUT', body: JSON.stringify({ key: 'telegram_bot_token', value: token.trim() }),
        })
        setToken('')
      }
      const url = webhookUrl || status?.expected_webhook_url
      const r = await api('/v1/admin/telegram/set-webhook', {
        method: 'POST', body: JSON.stringify({ url }),
      })
      if (!r.ok) throw new Error(r.error || r.response || 'Webhook registration failed')
      setMsg('Setup complete: token saved and webhook registered. Send /start to the bot.')
      await load()
    } catch (e) { setMsg(`Setup failed: ${e.message}`) } finally { setBusy('') }
  }

  async function setHook() {
    setBusy('hook')
    try {
      const r = await api('/v1/admin/telegram/set-webhook', {
        method: 'POST', body: JSON.stringify({ url: webhookUrl }),
      })
      setMsg(r.ok ? 'Webhook registered — message the bot now.' : `Failed: ${r.error || r.response}`)
      await refreshStatus()
    } catch (e) { setMsg(e.message) } finally { setBusy('') }
  }

  async function testSend() {
    setBusy('test')
    try {
      const r = await api('/v1/admin/telegram/test', {
        method: 'POST', body: JSON.stringify({ chat_id: chatId }),
      })
      setMsg(r.ok ? 'Test message sent — check Telegram.' : `Failed: ${r.error || r.response}`)
    } catch (e) { setMsg(e.message) } finally { setBusy('') }
  }

  async function unlink(id) {
    try { await api(`/v1/admin/telegram/links/${id}`, { method: 'DELETE' }); load() } catch (e) { setMsg(e.message) }
  }

  const hook = status?.webhook || {}
  return (
    <div>
      <h2>Telegram</h2>
      {msg && <div className="card">{msg}</div>}

      <div className="card">
        <div className="card-head">
          <h3>Setup</h3>
          <button className="btn" onClick={setupAll} disabled={busy === 'setup' || (!status?.token_configured && !token.trim())}>
            {busy === 'setup' ? 'Setting up…' : 'Set up everything (1 click)'}
          </button>
        </div>
        <p className="label">
          Saves the token, registers the webhook and verifies it — no SSH needed. Steps 1–3 below
          stay available if you prefer to go one by one.
        </p>
      </div>

      <div className="card">
        <h3>Status</h3>
        {!status ? <p className="label">Checking…</p> : (
          <table><tbody>
            <tr><td>Bot token</td><td>{status.token_configured ? '✔ saved' : '✖ not set'}</td></tr>
            <tr><td>Bot account</td><td>{status.bot ? `@${status.bot.username} (${status.bot.first_name})` : '—'}</td></tr>
            <tr><td>Webhook URL</td><td>{hook.url ? <code>{hook.url}</code> : '✖ none registered'}</td></tr>
            <tr><td>Pending updates</td><td>{hook.pending_update_count ?? '—'}</td></tr>
            <tr><td>Last error</td><td>{hook.last_error_message ? `${hook.last_error_message} (${hook.last_error_date})` : 'none'}</td></tr>
            {status.error && <tr><td>Note</td><td>{status.error}</td></tr>}
          </tbody></table>
        )}
        <button className="btn secondary" onClick={() => { setMsg(''); load() }}>Refresh</button>
      </div>

      <div className="card">
        <h3>1. Bot token</h3>
        <p className="label">From @BotFather. Stored in the database (masked on read) — never echoed back.</p>
        <input
          value={token}
          onChange={e => setToken(e.target.value)}
          placeholder={status?.token_configured ? 'A token is already saved — paste a new one to replace' : '123456789:AA…'}
          autoComplete="off"
        />
        <button className="btn" onClick={saveToken} disabled={busy === 'token'}>
          {busy === 'token' ? 'Saving…' : 'Save token'}
        </button>
        {settings.telegram_bot_token ? <p className="label">Current value: {settings.telegram_bot_token}</p> : null}
      </div>

      <div className="card">
        <h3>2. Webhook</h3>
        <p className="label">
          Telegram does not have an "online" state: this bot only receives messages when a webhook is
          registered and reachable over HTTPS. Incoming updates: <code>POST /v1/telegram/webhook</code>
        </p>
        <input value={webhookUrl} onChange={e => setWebhookUrl(e.target.value)} placeholder="https://<API_DOMAIN>/v1/telegram/webhook" />
        <button className="btn" onClick={setHook} disabled={busy === 'hook' || !status?.token_configured}>
          {busy === 'hook' ? 'Registering…' : 'Register webhook'}
        </button>
      </div>

      <div className="card">
        <h3>3. Test delivery</h3>
        <input value={chatId} onChange={e => setChatId(e.target.value)} placeholder="Telegram chat id (send /start to the bot to see it)" />
        <button className="btn secondary" onClick={testSend} disabled={busy === 'test' || !status?.token_configured}>
          {busy === 'test' ? 'Sending…' : 'Send test message'}
        </button>
        <p className="label">Users link themselves in chat with <code>/link &lt;user id&gt;</code>; <code>/start</code> shows their chat id.</p>
      </div>

      <div className="card">
        <h3>Linked accounts</h3>
        <table><thead><tr><th>Telegram user</th><th>KATSU user</th><th>Linked</th><th></th></tr></thead>
          <tbody>{links.map(l => <tr key={l.id}><td>{l.telegram_user_id}</td><td>{l.user_id}</td><td>{l.created_at?.slice(0, 19)}</td>
            <td><button className="btn danger" onClick={() => unlink(l.id)}>Unlink</button></td></tr>)}</tbody></table>
        {!links.length && <p className="label">No linked accounts yet.</p>}
      </div>
    </div>
  )
}
