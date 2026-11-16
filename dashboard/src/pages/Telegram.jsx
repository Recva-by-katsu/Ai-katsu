import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Telegram() {
  const [settings, setSettings] = useState({})
  const [links, setLinks] = useState([])
  const [chatId, setChatId] = useState('')
  const [webhookUrl, setWebhookUrl] = useState('')
  const [msg, setMsg] = useState('')
  useEffect(() => { load() }, [])
  async function load() {
    try {
      setSettings(await api('/v1/admin/settings'))
      setLinks(await api('/v1/admin/telegram/links'))
    } catch (e) { setMsg(e.message) }
  }
  async function save(key, value) {
    try { await api('/v1/admin/settings', { method: 'PUT', body: JSON.stringify({ key, value }) }); setMsg('Saved ' + key); load() }
    catch (e) { setMsg(e.message) }
  }
  async function testSend() {
    try {
      const r = await api('/v1/admin/telegram/test', { method: 'POST', body: JSON.stringify({ chat_id: chatId }) })
      setMsg(r.ok ? 'Test message sent' : `Failed: ${r.error || r.response}`)
    } catch (e) { setMsg(e.message) }
  }
  async function setHook() {
    try {
      const r = await api('/v1/admin/telegram/set-webhook', { method: 'POST', body: JSON.stringify({ url: webhookUrl }) })
      setMsg(r.ok ? 'Webhook registered' : `Failed: ${r.error || r.response}`)
    } catch (e) { setMsg(e.message) }
  }
  async function unlink(id) {
    try { await api(`/v1/admin/telegram/links/${id}`, { method: 'DELETE' }); load() } catch (e) { setMsg(e.message) }
  }
  return (
    <div>
      <h2>Telegram</h2>
      {msg && <div className="card">{msg}</div>}
      <div className="card">
        <h3>Webhook</h3>
        <p className="label">Incoming updates: <code>POST /v1/telegram/webhook</code>. Create the bot with @BotFather, then register the webhook below.</p>
        <input value={webhookUrl} onChange={e => setWebhookUrl(e.target.value)} placeholder="https://ai-api.example.com/v1/telegram/webhook" />
        <button className="btn" onClick={setHook}>Register webhook</button>
        <div style={{ marginTop: 12 }}>
          <input defaultValue={settings.telegram_bot_token || ''} placeholder="Bot token (leave masked to keep current)" onBlur={e => save('telegram_bot_token', e.target.value)} />
          <input defaultValue={settings.telegram_webhook_secret || ''} placeholder="Webhook secret (leave masked to keep current)" onBlur={e => save('telegram_webhook_secret', e.target.value)} />
        </div>
      </div>
      <div className="card">
        <h3>Test delivery</h3>
        <input value={chatId} onChange={e => setChatId(e.target.value)} placeholder="Telegram chat id" />
        <button className="btn secondary" onClick={testSend}>Send test message</button>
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
