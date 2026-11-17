import { useEffect, useState } from 'react'
import { NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { api, auth } from './api.js'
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
import Skills from './pages/Skills.jsx'
import Playground from './pages/Playground.jsx'
import Builder from './pages/Builder.jsx'
import Builds from './pages/Builds.jsx'
import Telegram from './pages/Telegram.jsx'
import WhatsApp from './pages/WhatsApp.jsx'
import SecurityLogs from './pages/SecurityLogs.jsx'
import Backup from './pages/Backup.jsx'
import Settings from './pages/Settings.jsx'

// Grouped navigation: the admin panel is wide, so the sidebar is organised by
// job-to-be-done instead of one long list of pages.
const NAV = [
  {
    group: 'Overview',
    items: [['/', 'Dashboard']],
  },
  {
    group: 'AI',
    items: [
      ['/models', 'Local models'],
      ['/providers', 'Providers'],
      ['/builds', 'AI builder'],
      ['/playground', 'Playground'],
      ['/builder', 'Builder & sandbox'],
      ['/skills', 'Skills'],
    ],
  },
  {
    group: 'Knowledge',
    items: [
      ['/knowledge', 'Knowledge base'],
      ['/memory', 'Memory'],
      ['/learning', 'Web learning'],
      ['/finetune', 'Fine-tuning'],
    ],
  },
  {
    group: 'Access',
    items: [
      ['/users', 'Users'],
      ['/api-keys', 'API keys'],
      ['/usage', 'Usage & cost'],
      ['/logs', 'Security log'],
    ],
  },
  {
    group: 'Integrations',
    items: [
      ['/telegram', 'Telegram bot'],
      ['/whatsapp', 'WhatsApp'],
    ],
  },
  {
    group: 'System',
    items: [
      ['/backup', 'Backup & restore'],
      ['/settings', 'Settings'],
    ],
  },
]

const TITLES = Object.fromEntries(NAV.flatMap(g => g.items))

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
        <div className="inline" style={{ marginBottom: 14 }}>
          <div className="brand-mark">K</div>
          <div>
            <div className="brand-name">Katsu <span>AI</span></div>
            <div className="brand-sub">Admin console</div>
          </div>
        </div>
        <h1>Sign in</h1>
        <p className="label">Self-hosted AI infrastructure</p>
        <form onSubmit={submit}>
          <input
            placeholder="Admin email" value={email} onChange={e => setEmail(e.target.value)}
            autoComplete="username" required
          />
          <input
            type="password" placeholder="Password" value={password}
            onChange={e => setPassword(e.target.value)} autoComplete="current-password" required
          />
          {error && <div className="error">{error}</div>}
          <button className="btn" type="submit" disabled={busy} style={{ width: '100%' }}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
        <div className="login-foot">
          <small className="hint">Credentials are set during installation (see <code>.env</code>)</small>
        </div>
      </div>
    </div>
  )
}

export default function App() {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)
  const [version, setVersion] = useState('')
  const [menuOpen, setMenuOpen] = useState(false)
  const navigate = useNavigate()
  const location = useLocation()

  useEffect(() => {
    const t = localStorage.getItem('katsu_token')
    if (!t) { setLoading(false); return }
    auth.me().then(setUser).catch(() => localStorage.removeItem('katsu_token')).finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    if (!user) return
    api('/health').then(h => setVersion(h.version || '')).catch(() => {})
  }, [user])

  if (loading) {
    return (
      <div className="login-wrap">
        <div style={{ width: 240 }}>
          <div className="skeleton" style={{ marginBottom: 10 }} />
          <div className="skeleton" style={{ width: '70%' }} />
        </div>
      </div>
    )
  }

  if (!user) return <Routes><Route path="*" element={<Login onLogin={setUser} />} /></Routes>

  function logout() {
    localStorage.removeItem('katsu_token')
    setUser(null)
    navigate('/')
  }

  return (
    <div className="layout">
      {menuOpen && <div className="scrim" onClick={() => setMenuOpen(false)} />}

      <aside className={`sidebar${menuOpen ? ' open' : ''}`}>
        <div className="brand">
          <div className="brand-mark">K</div>
          <div>
            <div className="brand-name">Katsu <span>AI</span></div>
            <div className="brand-sub">Autopilot console</div>
          </div>
        </div>

        <nav className="nav">
          {NAV.map(group => (
            <div className="nav-group" key={group.group}>
              <div className="nav-group-title">{group.group}</div>
              {group.items.map(([to, label]) => (
                <NavLink
                  key={to} to={to} end={to === '/'}
                  className={({ isActive }) => (isActive ? 'active' : undefined)}
                  onClick={() => setMenuOpen(false)}
                >
                  <span>{label}</span>
                  <span className="nav-dot" />
                </NavLink>
              ))}
            </div>
          ))}
        </nav>

        <div className="sidebar-foot">
          <span>{version ? `v${version}` : 'Katsu AI'}</span>
          <button className="btn ghost sm" onClick={logout}>Sign out</button>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <button className="icon-btn" onClick={() => setMenuOpen(o => !o)} aria-label="Menu">☰</button>
          <div className="crumb">
            <b>Katsu AI</b> / {TITLES[location.pathname] || 'Dashboard'}
          </div>
          <div className="topbar-right">
            <div className="who">
              <div className="who-name">{user.email}</div>
              <div className="who-role">{user.role || 'admin'}</div>
            </div>
            <button className="btn secondary sm" onClick={logout}>Sign out</button>
          </div>
        </header>

        <main className="content">
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/users" element={<Users />} />
            <Route path="/api-keys" element={<ApiKeys />} />
            <Route path="/models" element={<Models />} />
            <Route path="/providers" element={<Providers />} />
            <Route path="/playground" element={<Playground />} />
            <Route path="/builder" element={<Builder />} />
            <Route path="/builds" element={<Builds />} />
            <Route path="/skills" element={<Skills />} />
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
            <Route path="*" element={<Overview />} />
          </Routes>
        </main>
      </div>
    </div>
  )
}
