import { Activity, ChevronDown, CircleAlert, Plus, Radio, Server } from 'lucide-react'

const timeFormat = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit', second: '2-digit' })
const dateFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
const evidenceDateFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', second: '2-digit' })
const numberFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 })

export const formatTime = (iso) => (iso ? timeFormat.format(new Date(iso)) : '—')
export const formatDate = (iso) => (iso ? dateFormat.format(new Date(iso)) : '—')
export const formatEvidenceDate = (iso) => evidenceDateFormat.format(new Date(iso))
export const formatNumber = (number) => numberFormat.format(number)
export function monitorStatus(monitor) {
  if (monitor.state === 'archived') return 'Archived'
  if (monitor.state === 'paused') return 'Paused'
  return monitor.last_is_healthy === null ? 'Pending' : monitor.last_is_healthy ? 'Healthy' : 'Failing'
}

export function Brand() {
  return <span className="brand"><span className="brand-mark"><Activity size={22} /></span>PulseGuard</span>
}

export function AddMonitorButton({ onClick }) {
  return <button type="button" className="button primary" onClick={onClick}><Plus size={17} />Add monitor</button>
}

export function Status({ value }) {
  const label = value.charAt(0).toUpperCase() + value.slice(1)
  return <span className={`status status-${value.toLowerCase()}`}><span />{label}</span>
}

export function Notice({ children, error = false }) {
  if (!children) return null
  return <div className={`notice ${error ? 'notice-error' : ''}`} role={error ? 'alert' : 'status'}>
    {error ? <CircleAlert size={17} /> : <Radio size={17} />}
    <span>{children}</span>
  </div>
}

export function Empty({ icon: Icon = Server, title, detail, children }) {
  return <div className="empty">
    <div className="empty-icon"><Icon size={22} /></div>
    <strong>{title}</strong>
    {detail && <p>{detail}</p>}
    {children}
  </div>
}

export function Pending({ children = 'Loading…' }) {
  return <div className="pending" role="status"><span className="spinner" />{children}</div>
}

export function Select({ label, ...props }) {
  return <label className="select-control">
    <span className="sr-only">{label}</span>
    <select {...props} />
    <ChevronDown size={16} aria-hidden="true" />
  </label>
}

export function PageHeading({ eyebrow, title, children }) {
  return <header className="page-heading">
    <div>{eyebrow && <div className="breadcrumb">{eyebrow}</div>}<h1>{title}</h1></div>
    {children && <div className="page-actions">{children}</div>}
  </header>
}

export function CardHeading({ title, subtitle, children }) {
  return <div className="card-heading">
    <div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
    {children}
  </div>
}

export function Pager({ offset, limit, count, setOffset }) {
  if (!offset && count < limit) return null
  return <div className="pager">
    <span>{count > 0 ? `${offset + 1}–${offset + count}` : 'No results on this page'}</span>
    <button type="button" className="button secondary small" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button>
    <button type="button" className="button secondary small" disabled={count < limit} onClick={() => setOffset(offset + limit)}>Next</button>
  </div>
}
