import { useEffect, useId, useRef, useState } from 'react'
import { X } from 'lucide-react'
import { Notice } from './components.jsx'

const DEMO_ENDPOINT = import.meta.env.VITE_PULSEGUARD_DEMO_ENDPOINT || 'http://127.0.0.1:8001/health'

function MonitorDialog({ title, busy, error, onClose, children }) {
  const dialog = useRef(null)
  const titleId = useId()
  useEffect(() => { dialog.current.showModal() }, [])

  return <dialog className="dialog" ref={dialog} aria-labelledby={titleId} onCancel={(event) => {
    event.preventDefault()
    if (!busy) onClose()
  }}>
    <div className="dialog-heading">
      <h2 id={titleId}>{title}</h2>
      <button type="button" className="icon-button" aria-label="Close" disabled={busy} onClick={onClose}><X size={20} /></button>
    </div>
    <Notice error>{error}</Notice>
    {children}
  </dialog>
}

export function MonitorFormDialog({ api, monitor, onClose, onSaved }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [mode, setMode] = useState(monitor?.monitoring_mode ?? 'fixed')
  const [interval, setInterval] = useState(monitor?.interval_seconds ?? 30)
  const title = monitor ? 'Edit monitor' : 'Add monitor'

  async function submit(event) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setBusy(true)
    setError(null)
    try {
      const saved = await api(monitor ? `/monitors/${monitor.id}` : '/monitors', {
        method: monitor ? 'PUT' : 'POST',
        json: {
          name: fields.get('name').trim(),
          url: fields.get('url').trim(),
          expected_status: Number(fields.get('status')),
          interval_seconds: Number(fields.get('interval')),
          monitoring_mode: mode,
          min_interval_seconds: mode === 'adaptive' ? Number(fields.get('minimum')) : null,
          max_interval_seconds: mode === 'adaptive' ? Number(fields.get('maximum')) : null,
        },
      })
      onSaved(saved)
    } catch (failure) {
      setError(failure.message)
      setBusy(false)
    }
  }

  return <MonitorDialog title={title} busy={busy} error={error} onClose={onClose}>
    <form className="form" onSubmit={submit}>
      <label>Monitor name<input name="name" placeholder="Demo API" defaultValue={monitor?.name} autoFocus required maxLength={100} disabled={busy} /></label>
      <label>Endpoint URL<input name="url" type="url" placeholder={DEMO_ENDPOINT} defaultValue={monitor?.url} required maxLength={2048} disabled={busy} /><small>Use an endpoint from your backend’s monitoring allowlist.</small></label>
      <div className="form-columns">
        <label>Expected HTTP status<input name="status" type="number" min="200" max="599" defaultValue={monitor?.expected_status ?? 200} required disabled={busy} /></label>
        <label>Configured interval (seconds)<input name="interval" type="number" min="5" max="86400" value={interval} onChange={(event) => setInterval(event.target.value)} required disabled={busy} /></label>
      </div>
      <label>Monitoring mode<select value={mode} onChange={(event) => setMode(event.target.value)} disabled={busy}>
        <option value="fixed">Fixed</option>
        <option value="adaptive">Adaptive</option>
      </select></label>
      {mode === 'adaptive' && <div className="form-columns">
        <label>Minimum interval (seconds)<input name="minimum" type="number" min="5" max={interval || 86400} defaultValue={monitor?.min_interval_seconds ?? 5} required disabled={busy} /></label>
        <label>Maximum interval (seconds)<input name="maximum" type="number" min={interval || 5} max="86400" defaultValue={monitor?.max_interval_seconds ?? Math.min(86400, 4 * (Number(interval) || 30))} required disabled={busy} /></label>
      </div>}
      <div className="dialog-actions">
        <button type="button" className="button secondary" disabled={busy} onClick={onClose}>Cancel</button>
        <button className="button primary" disabled={busy}>{busy ? 'Saving…' : monitor ? 'Save changes' : 'Add monitor'}</button>
      </div>
    </form>
  </MonitorDialog>
}

const stateActions = {
  paused: ['Pause monitor', 'Scheduled and manual checks will stop until you resume this monitor.'],
  active: ['Resume monitor', 'Scheduled checks will restart and you can run a check manually.'],
  archived: ['Archive monitor', 'Checks will stop permanently. Check history and incidents will stay available for review.'],
}

export function MonitorStateDialog({ api, monitorId, state, onClose, onSaved }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [title, description] = stateActions[state]

  async function submit() {
    setBusy(true)
    setError(null)
    try {
      await api(`/monitors/${monitorId}/state`, { method: 'PATCH', json: { state } })
      onSaved()
    } catch (failure) {
      setError(failure.message)
      setBusy(false)
    }
  }

  return <MonitorDialog title={`${title}?`} busy={busy} error={error} onClose={onClose}>
    <p className="dialog-description">{description}</p>
    <div className="dialog-actions">
      <button type="button" className="button secondary" disabled={busy} onClick={onClose} autoFocus>Cancel</button>
      <button type="button" className={`button ${state === 'archived' ? 'danger' : 'primary'}`} disabled={busy} onClick={submit}>
        {busy ? 'Applying…' : title}
      </button>
    </div>
  </MonitorDialog>
}
