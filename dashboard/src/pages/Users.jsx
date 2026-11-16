import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function Users() {
  const [users, setUsers] = useState([])
  const [form, setForm] = useState({ email: '', password: '', role: 'user' })
  const [msg, setMsg] = useState('')
  async function load() { setUsers(await api('/v1/admin/users')) }
  useEffect(() => { load().catch(e => setMsg(e.message)) }, [])
  async function create(e) {
    e.preventDefault()
    try { await api('/v1/admin/users', { method: 'POST', body: JSON.stringify(form) }); setForm({ email: '', password: '', role: 'user' }); load() }
    catch (err) { setMsg(err.message) }
  }
  async function toggle(u) {
    try { await api(`/v1/admin/users/${u.id}`, { method: 'PATCH', body: JSON.stringify({ is_active: !u.is_active }) }); load() }
    catch (err) { setMsg(err.message) }
  }
  return (
    <div>
      <h2>Users</h2>
      {msg && <div className="error">{msg}</div>}
      <div className="card">
        <h3>Create user</h3>
        <form onSubmit={create}>
          <input placeholder="Email" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} required />
          <input type="password" placeholder="Password (min 8 chars)" value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} required />
          <select value={form.role} onChange={e => setForm({ ...form, role: e.target.value })}>
            <option value="user">User</option><option value="admin">Admin</option><option value="super_admin">Super Admin</option>
          </select>
          <button className="btn">Create</button>
        </form>
      </div>
      <div className="card">
        <table><thead><tr><th>Email</th><th>Role</th><th>Active</th><th></th></tr></thead>
        <tbody>{users.map(u => <tr key={u.id}><td>{u.email}</td><td>{u.role}</td><td>{u.is_active ? 'Yes' : 'No'}</td><td><button className="btn secondary" onClick={() => toggle(u)}>{u.is_active ? 'Disable' : 'Enable'}</button></td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
