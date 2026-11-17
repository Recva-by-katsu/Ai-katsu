import { useEffect, useState } from 'react'
import { Link, NavLink, Route, Routes, useNavigate } from 'react-router-dom'
import { auth } from './api.js'
import Overview from './pages/Overview.jsx'
import Users from './pages/Users.jsx'
import ApiKeys from './pages/ApiKeys.jsx'
import Models from './pages/Models.jsx'
import Providers from './pages/Providers.jsx'
import Usage from './pages/Usage.jsx'
import Knowledge from './pages/Knowledge.jsx'
import Learning from './pages/Learning.jsx'
import Memory from './pages/Memory.jsx'
import Finetune from './pages/Finetune.jsx'
import Telegram from './pages/Telegram.jsx'
import WhatsApp from './pages/WhatsApp.jsx'
import SecurityLogs from './pages/SecurityLogs.jsx'
import Backup from './pages/Backup.jsx'
import Settings from './pages/Settings.jsx'

const NAV = [
  ['/', 'Overview'], ['/users', 'Users'], ['/api-keys', 'API Keys'], ['/models', 'Models'],
  ['/providers', 'Providers'], ['/usage', 'Usage Analytics'], ['/knowledge', 'Knowledge Base'],
  ['/learning', 'Web Learning'], ['/memory', 'Memory'], ['/finetune', 'Fine-tuning'],
  ['/telegram', 'Telegram'], ['/whatsapp', 'WhatsApp'], ['/logs', 'Security Logs'],
  ['/backup', 'Backup'], ['/settings', 'System Settings'],
]

function Login({ onLogin }) {
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const data = await auth.login(email, password)
      localStorage.setItem('katsu_token', data.access_token)
      // Tell App who we are: the token alone does not re-render the layout, so
      // without this the login form stayed on screen after a successful login.
      try {
        onLogin(await auth.me())
      } catch {
        onLogin({ email })
      }
      navigate('/')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="login-wrap">
      <div className="card login-card">
        <h1>KATSU <span style={{ color: 'var(--accent)' }}>AI</span> Autopilot</h1>
        <p className="label">Admin Dashboard</p>
        <form onSubmit={submit}>
          <input placeholder="Admin email" value={email} onChange={e => setEmail(e.target.value)} required />
          <input type="password" placeholder="Password" value={password} onChange={e => setPassword(e.target.value)} required />
          {error && <div className="error">{error}</div>}
          <button className="btn" type="submit" disabled={busy} style={{ width: '100%' }}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
      </div>
    </div>
  )
}

export default function App() {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)
  const navigate = useNavigate()

  useEffect(() => {
    const t = localStorage.getItem('katsu_token')
    if (!t) { setLoading(false); return }
    auth.me().then(setUser).catch(() => localStorage.removeItem('katsu_token')).finally(() => setLoading(false))
  }, [])

  if (loading) return <div style={{ padding: 40 }}>Loading…</div>
  if (!user) return <Routes><Route path="*" element={<Login onLogin={setUser} />} /></Routes>

  function logout() {
    localStorage.removeItem('katsu_token')
    setUser(null)
    navigate('/')
  }

  return (
    <div className="layout">
      <aside className="sidebar">
        <h1>KATSU <span>AI</span></h1>
        <div className="sub">Autopilot · {user.email}</div>
        <nav className="nav">
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === '/'} className={({ isActive }) => isActive ? 'active' : ''}>{label}</NavLink>
          ))}
        </nav>
        <button className="btn secondary" onClick={logout} style={{ marginTop: 16, width: '100%' }}>Logout</button>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/users" element={<Users />} />
          <Route path="/api-keys" element={<ApiKeys />} />
          <Route path="/models" element={<Models />} />
          <Route path="/providers" element={<Providers />} />
          <Route path="/usage" element={<Usage />} />
          <Route path="/knowledge" element={<Knowledge />} />
          <Route path="/learning" element={<Learning />} />
          <Route path="/memory" element={<Memory />} />
          <Route path="/finetune" element={<Finetune />} />
          <Route path="/telegram" element={<Telegram />} />
          <Route path="/whatsapp" element={<WhatsApp />} />
          <Route path="/logs" element={<SecurityLogs />} />
          <Route path="/backup" element={<Backup />} />
          <Route path="/settings" element={<Settings />} />
        </Routes>
      </main>
    </div>
  )
}
