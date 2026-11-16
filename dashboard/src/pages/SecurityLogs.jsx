import { useEffect, useState } from 'react'
import { api } from '../api.js'

export default function SecurityLogs() {
  const [logs, setLogs] = useState([])
  useEffect(() => { api('/v1/admin/logs?limit=100').then(setLogs).catch(() => {}) }, [])
  return (
    <div>
      <h2>Security Logs</h2>
      <div className="card">
        <table><thead><tr><th>Action</th><th>Detail</th><th>IP</th><th>Time</th></tr></thead>
        <tbody>{logs.map(l => <tr key={l.id}><td>{l.action}</td><td>{l.detail}</td><td>{l.ip_address}</td><td>{l.created_at}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
