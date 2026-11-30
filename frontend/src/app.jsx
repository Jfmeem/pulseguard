import { useCallback, useEffect, useReducer, useRef, useState, useSyncExternalStore } from 'react'
import { Activity, CircleAlert, LayoutDashboard, LogOut, RefreshCw, Server, Shield, X } from 'lucide-react'
import { request, useApiData } from './api.js'
import { Brand, Empty, Notice, Pending } from './components.jsx'
import { IncidentDetail, Incidents, MonitorDetail, Monitors, Overview, Security } from './pages.jsx'

const TOKEN_KEY = 'pulseguard-session'
const DEMO_ENDPOINT = import.meta.env.VITE_PULSEGUARD_DEMO_ENDPOINT || 'http://127.0.0.1:8001/health'
const menu = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard, href: '#/' },
  { id: 'monitors', label: 'Monitors', icon: Server, href: '#/monitors' },
  { id: 'incidents', label: 'Incidents', icon: CircleAlert, href: '#/incidents' },
  { id: 'security', label: 'Security', icon: Shield, href: '#/security' },
]

function subscribeHash(listener) {
  window.addEventListener('hashchange', listener)
  return () => window.removeEventListener('hashchange', listener)
}

function useRoute() {
  const hash = useSyncExternalStore(subscribeHash, () => window.location.hash)
  const [name, id, extra] = hash.replace(/^#\/?/, '').split('/')
  if (!name) return { name: 'overview' }
  if (extra || (id && !/^[1-9][0-9]*$/.test(id))) return { name: 'unknown' }
  return { name, id }
}

function SignIn({ onLogin, notice }) {
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState(null)

  async function submit(event) {
    event.preventDefault()
    setSubmitting(true)
    setError(null)
    try {
      const form = new URLSearchParams(new FormData(event.currentTarget))
      form.set('grant_type', 'password')
      const session = await request('/auth/token', { method: 'POST', form })
      onLogin(session.access_token)
    } catch (failure) {
      setError(failure.message)
    } finally {
      setSubmitting(false)
    }
  }

  return <main className="login-page">
    <div className="login-card">
      <Brand />
      <h1>Sign in to PulseGuard</h1>
      <p>Use the PulseGuard account you created in your terminal.</p>
      <Notice error>{error || notice}</Notice>
      <form className="form" onSubmit={submit}>
        <label>Username<input name="username" autoComplete="username" required autoFocus /></label>
        <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        <button className="button primary" disabled={submitting}>{submitting ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </div>
  </main>
}

export function App() {
  const [token, setToken] = useState(() => sessionStorage.getItem(TOKEN_KEY))
  const [notice, setNotice] = useState(null)
  const [revision, retry] = useReducer((value) => value + 1, 0)

  const signOut = useCallback((expired) => {
    sessionStorage.removeItem(TOKEN_KEY)
    setNotice(expired ? 'Your session expired. Sign in again.' : null)
    setToken(null)
  }, [])

  const api = useCallback(async (path, options) => {
    try {
      return await request(path, { ...options, token })
    } catch (error) {
      if (error.status === 401 && !options?.signal?.aborted && sessionStorage.getItem(TOKEN_KEY) === token) signOut(true)
      throw error
    }
  }, [token, signOut])

  const profile = useApiData(api, token ? '/auth/me' : null, revision)

  function signIn(newToken) {
    sessionStorage.setItem(TOKEN_KEY, newToken)
    setNotice(null)
    setToken(newToken)
  }

  if (!token) return <SignIn onLogin={signIn} notice={notice} />
  if (profile.error) return <main className="login-page"><div className="login-card">
    <Brand />
    <Notice error>{profile.error}</Notice>
    <div className="page-actions">
      <button className="button primary" onClick={retry}>Try again</button>
      <button className="button secondary" onClick={() => signOut(false)}>Sign out</button>
    </div>
  </div></main>
  if (!profile.data) return <main className="login-page"><Pending>Opening PulseGuard…</Pending></main>
  return <Dashboard key={profile.data.id} api={api} user={profile.data} onLogout={() => signOut(false)} />
}

function Dashboard({ api, user, onLogout }) {
  const route = useRoute()
  const [revision, refresh] = useReducer((value) => value + 1, 0)
  const [adding, setAdding] = useState(false)

  const loadMonitors = useCallback(async (path, options) => {
    const results = []
    const limit = 100
    for (let offset = 0; ; offset += limit) {
      const page = await api(`${path}?limit=${limit}&offset=${offset}`, options)
      results.push(...page)
      if (page.length < limit) return results
    }
  }, [api])
  const monitorList = useApiData(loadMonitors, '/monitors', revision)
  const monitors = monitorList.data || []

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') refresh()
    }, 20000)
    return () => window.clearInterval(timer)
  }, [])

  const addMonitor = () => setAdding(true)
  const shared = { api, revision, monitors, monitorList, refresh, addMonitor }
  const selected = menu.find((item) => item.id === route.name)
  let page
  switch (route.name) {
    case 'overview': page = <Overview {...shared} />; break
    case 'monitors': page = route.id
      ? <MonitorDetail key={route.id} id={route.id} {...shared} />
      : <Monitors {...shared} />; break
    case 'incidents': page = route.id
      ? <IncidentDetail key={route.id} id={route.id} {...shared} />
      : <Incidents {...shared} />; break
    case 'security': page = <Security {...shared} />; break
    default: page = <div className="card"><Empty title="Page not found"><a className="button secondary" href="#/">Overview</a></Empty></div>
  }

  return <div className="dashboard-shell">
    <a href="#dashboard-content" className="skip-link" onClick={(event) => {
      event.preventDefault()
      document.getElementById('dashboard-content').focus()
    }}>Skip to content</a>
    <aside className="sidebar">
      <a className="sidebar-brand" href="#/" aria-label="PulseGuard overview"><Brand /></a>
      <nav aria-label="Dashboard navigation" className="navigation">
        {menu.map(({ id, label, icon: Icon, href }) => <a
          key={id} href={href} aria-current={id === route.name ? 'page' : undefined}
          className={id === route.name ? 'navigation-active' : undefined}
        ><Icon size={19} />{label}</a>)}
      </nav>
      <div className="sidebar-user">
        <span className="avatar" aria-hidden="true">{user.username.slice(0, 2).toUpperCase()}</span>
        <span className="account-name" title={user.username}>{user.username}</span>
        <button className="sign-out" type="button" aria-label="Sign out" title="Sign out" onClick={onLogout}><LogOut size={18} /></button>
      </div>
    </aside>
    <div className="workspace">
      <div className="topbar">
        <span><Activity size={17} />{selected?.label || 'PulseGuard'}{route.id && <span className="topbar-id">#{route.id}</span>}</span>
        <button className="button secondary small" type="button" onClick={refresh}>
          <RefreshCw size={15} />Refresh
        </button>
      </div>
      <main id="dashboard-content" className="workspace-content" tabIndex={-1}>{page}</main>
    </div>
    {adding && <AddMonitorDialog api={api} onClose={() => setAdding(false)} onCreated={(monitor) => {
      setAdding(false)
      refresh()
      window.location.hash = `#/monitors/${monitor.id}`
    }} />}
  </div>
}

function AddMonitorDialog({ api, onClose, onCreated }) {
  const dialog = useRef(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  useEffect(() => { dialog.current.showModal() }, [])

  async function submit(event) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setBusy(true)
    setError(null)
    try {
      const created = await api('/monitors', { method: 'POST', json: {
        name: fields.get('name').trim(),
        url: fields.get('url').trim(),
        expected_status: Number(fields.get('status')),
        interval_seconds: Number(fields.get('interval')),
      } })
      onCreated(created)
    } catch (failure) {
      setError(failure.message)
      setBusy(false)
    }
  }

  return <dialog className="dialog" ref={dialog} aria-labelledby="monitor-dialog-title" onCancel={(event) => {
    event.preventDefault()
    if (!busy) onClose()
  }}>
    <div className="dialog-heading"><h2 id="monitor-dialog-title">Add monitor</h2><button type="button" className="icon-button" aria-label="Close" disabled={busy} onClick={onClose}><X size={20} /></button></div>
    <Notice error>{error}</Notice>
    <form className="form" onSubmit={submit}>
      <label>Monitor name<input name="name" placeholder="Demo API" autoFocus required maxLength={100} /></label>
      <label>Endpoint URL<input name="url" type="url" placeholder={DEMO_ENDPOINT} required maxLength={2048} /><small>Use an endpoint from your backend’s monitoring allowlist.</small></label>
      <div className="form-columns">
        <label>Expected HTTP status<input name="status" type="number" min="200" max="599" defaultValue="200" required /></label>
        <label>Check interval (seconds)<input name="interval" type="number" min="5" max="86400" defaultValue="30" required /></label>
      </div>
      <div className="dialog-actions">
        <button type="button" className="button secondary" disabled={busy} onClick={onClose}>Cancel</button>
        <button className="button primary" disabled={busy}>{busy ? 'Adding…' : 'Add monitor'}</button>
      </div>
    </form>
  </dialog>
}
