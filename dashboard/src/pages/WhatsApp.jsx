import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function WhatsApp() {
  const [settings, setSettings] = useState({})
  const [links, setLinks] = useState([])
  const [to, setTo] = useState('')
  const [msg, setMsg] = useState('')
  useEffect(() => { load() }, [])
  async function load() {
    try {
      setSettings(await api('/v1/admin/settings'))
      setLinks(await api('/v1/admin/whatsapp/links'))
    } catch (e) { setMsg(e.message) }
  }
  async function save(key, value) {
    try { await api('/v1/admin/settings', { method: 'PUT', body: JSON.stringify({ key, value }) }); setMsg('Saved ' + key); load() }
    catch (e) { setMsg(e.message) }
  }
  async function testSend() {
    try {
      const r = await api('/v1/admin/whatsapp/test', { method: 'POST', body: JSON.stringify({ to }) })
      setMsg(r.ok ? 'Test message sent' : `Failed: ${JSON.stringify(r.error || r.response).slice(0, 200)}`)
    } catch (e) { setMsg(e.message) }
  }
  async function unlink(id) {
    try { await api(`/v1/admin/whatsapp/links/${id}`, { method: 'DELETE' }); load() } catch (e) { setMsg(e.message) }
  }
  return (
    <div>
      <h2>WhatsApp (Cloud API)</h2>
      {msg && <div className="card">{msg}</div>}
      <div className="card">
        <h3>Webhook</h3>
        <p className="label">Verification: <code>GET /v1/whatsapp/webhook</code> · Incoming: <code>POST /v1/whatsapp/webhook</code>. Official Cloud API only — no unofficial automation.</p>
        <input defaultValue={settings.whatsapp_verify_token || ''} placeholder="Verify token (leave masked to keep current)" onBlur={e => save('whatsapp_verify_token', e.target.value)} />
        <input defaultValue={settings.whatsapp_phone_number_id || ''} placeholder="Phone number ID" onBlur={e => save('whatsapp_phone_number_id', e.target.value)} />
        <input defaultValue={settings.whatsapp_access_token || ''} placeholder="Access token (leave masked to keep current)" onBlur={e => save('whatsapp_access_token', e.target.value)} />
      </div>
      <div className="card">
        <h3>Test delivery</h3>
        <input value={to} onChange={e => setTo(e.target.value)} placeholder="Recipient number, e.g. 628123456789" />
        <button className="btn secondary" onClick={testSend}>Send test message</button>
        <p className="label">Messaging policy: users must reply OPT IN before KATSU can message them. Unlinked users receive an opt-in prompt.</p>
      </div>
      <div className="card">
        <h3>Linked &amp; opted-in numbers</h3>
        <table><thead><tr><th>WhatsApp ID</th><th>KATSU user</th><th>Opted in</th><th></th></tr></thead>
          <tbody>{links.map(l => <tr key={l.id}><td>{l.whatsapp_id}</td><td>{l.user_id || '— (unlinked)'}</td><td>{l.opted_in ? 'yes' : 'no'}</td>
            <td><button className="btn danger" onClick={() => unlink(l.id)}>Unlink</button></td></tr>)}</tbody></table>
        {!links.length && <p className="label">No WhatsApp numbers yet.</p>}
      </div>
    </div>
  )
}
