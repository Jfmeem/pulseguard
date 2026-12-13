import { lazy, Suspense, useState } from 'react'
import {
  Activity, Archive, CheckCircle2, CircleAlert, FileText, Gauge, Pause, Pencil, Play, Server, ShieldAlert, Sparkles, Timer, WifiOff,
} from 'lucide-react'
import { useApiData } from './api.js'
import {
  AddMonitorButton, CardHeading, Empty, Notice, PageHeading, Pager, Pending, Select, Status,
  formatDate, formatEvidenceDate, formatNumber, formatTime, monitorStatus,
} from './components.jsx'
import { MonitorFormDialog, MonitorStateDialog } from './monitor-controls.jsx'

const CHECK_LIMIT = 30
const PAGE_SIZE = 20
const ResponseChart = lazy(() => import('./response-chart.jsx'))
const errorLabels = {
  timeout: 'Request timed out',
  request_failed: 'Connection failed',
  target_not_allowed: 'Endpoint outside allowlist',
}
const intervalReasons = {
  fixed_interval: 'Fixed interval',
  baseline: 'Started at the configured interval',
  settings_changed: 'Monitoring settings changed',
  resumed: 'Monitoring resumed',
  stable_history: 'Five successful scheduled checks',
  failure: 'Failure detected',
  recovery: 'Recovered',
  schedule_gap: 'Restarted at the configured interval after a scheduling gap',
  stable_sample: 'Successful scheduled check',
  at_maximum: 'Maximum interval reached',
  manual_success: 'Successful manual check',
}

const modeLabel = (monitor) => monitor.monitoring_mode === 'adaptive' ? 'Adaptive' : 'Fixed'

function MonitorSelect({ monitors, value, onChange }) {
  return <Select label="Monitor" value={value} onChange={(event) => onChange(event.target.value)}>
    {monitors.map((monitor) => <option key={monitor.id} value={monitor.id}>{monitor.name}</option>)}
  </Select>
}

function Metric({ label, value, icon: Icon, tone }) {
  return <div className="card metric">
    <span className={`metric-icon ${tone}`}><Icon size={19} /></span>
    <div><p>{label}</p><strong>{value ?? '—'}</strong></div>
  </div>
}

function MonitorTable({ monitors }) {
  return <div className="table-wrap" role="region" aria-label="Endpoint monitors" tabIndex={0}>
    <table>
      <thead><tr><th scope="col">Monitor</th><th scope="col">Status</th><th scope="col">Effective interval</th><th scope="col">Last check</th></tr></thead>
      <tbody>{monitors.map((monitor) => <tr key={monitor.id}>
        <td><div className="table-identity"><span className="table-icon"><Server size={16} /></span><div>
          <a className="row-link" href={`#/monitors/${monitor.id}`}>{monitor.name}</a>
          <span className="endpoint-url" title={monitor.url}>{monitor.url}</span>
        </div></div></td>
        <td><Status value={monitorStatus(monitor)} /></td>
        <td className="table-number">{modeLabel(monitor)} · {monitor.effective_interval_seconds}s</td>
        <td className="table-date">{formatDate(monitor.last_checked_at)}</td>
      </tr>)}</tbody>
    </table>
  </div>
}

function Latency({ checks, uptime }) {
  const points = [...(checks.data || [])].reverse()
  const measured = points.filter((point) => point.response_time_ms !== null)
  const average = measured.reduce((sum, point) => sum + point.response_time_ms, 0) / measured.length

  return <>
    <div className="chart-metrics">
      <div><span>Average latency</span><strong>{measured.length ? `${formatNumber(average)} ms` : '—'}</strong></div>
      <div><span>24-hour uptime</span><strong>{uptime.data?.uptime_percent != null ? `${formatNumber(uptime.data.uptime_percent)}%` : '—'}</strong></div>
    </div>
    <Notice error>{checks.error || uptime.error}</Notice>
    {checks.loading && !checks.data ? <Pending>Loading checks…</Pending> : measured.length > 0 ? (
      <Suspense fallback={<Pending>Loading chart…</Pending>}>
        <ResponseChart points={points} measuredCount={measured.length} />
      </Suspense>
    ) : <Empty icon={Gauge} title={points.length ? 'No latency measurements' : 'Awaiting health checks'} detail="Response times appear after the endpoint responds to a check." />}
  </>
}

function ResponsePanel({ api, revision, monitorId, selector }) {
  const prefix = monitorId ? `/monitors/${monitorId}` : null
  const checks = useApiData(api, prefix ? `${prefix}/checks?limit=${CHECK_LIMIT}` : null, revision)
  const uptime = useApiData(api, prefix ? `${prefix}/uptime?hours=24` : null, revision)
  return <section className="card response-panel">
    <CardHeading title="Response time" subtitle={`Latest ${CHECK_LIMIT} checks`}>{selector}</CardHeading>
    {monitorId ? <Latency checks={checks} uptime={uptime} /> : <Empty icon={Gauge} title="No monitor selected" detail="Add a monitor to see its latency and uptime." />}
  </section>
}

function IncidentRows({ records, monitors }) {
  return <ul className="record-list">{records.map((incident) => {
    const monitor = monitors.find((item) => item.id === incident.monitor_id)
    return <li key={incident.id}>
      <span className={`record-icon ${incident.status === 'open' ? 'red' : 'green'}`}>
        {incident.status === 'open' ? <CircleAlert size={17} /> : <CheckCircle2 size={17} />}
      </span>
      <div className="record-main">
        <a className="row-link" href={`#/incidents/${incident.id}`}>
          {monitor?.name || `Monitor ${incident.monitor_id}`} <span>#{incident.id}</span>
        </a>
        <span>{formatDate(incident.opened_at)}</span>
      </div>
      <Status value={incident.status} />
    </li>
  })}</ul>
}

export function Overview({ api, revision, monitors, monitorList, addMonitor }) {
  const summary = useApiData(api, '/dashboard/summary', revision)
  const recent = useApiData(api, '/incidents?limit=5', revision)
  const [selected, setSelected] = useState('')
  const currentMonitors = monitors.filter((monitor) => monitor.state !== 'archived')
  const monitorId = currentMonitors.find((item) => String(item.id) === selected)?.id || currentMonitors[0]?.id
  const counts = summary.data || {}
  return <>
    <PageHeading title="Overview"><AddMonitorButton onClick={addMonitor} /></PageHeading>
    <Notice error>{summary.error || monitorList.error}</Notice>
    <div className="metrics-grid">
      <Metric label="Monitors" value={counts.total_monitors} icon={Server} tone="blue" />
      <Metric label="Healthy" value={counts.healthy_monitors} icon={CheckCircle2} tone="green" />
      <Metric label="Failing" value={counts.unhealthy_monitors} icon={WifiOff} tone="amber" />
      <Metric label="Open incidents" value={counts.open_incidents} icon={CircleAlert} tone="red" />
    </div>
    <div className="overview-grid">
      <ResponsePanel api={api} revision={revision} monitorId={monitorId} selector={monitorId && <MonitorSelect monitors={currentMonitors} value={monitorId} onChange={setSelected} />} />
      <section className="card incidents-panel">
        <CardHeading title="Recent incidents"><a className="card-link" href="#/incidents">View all</a></CardHeading>
        <Notice error>{recent.error}</Notice>
        {recent.loading && !recent.data ? <Pending>Loading incidents…</Pending> : recent.data?.length
          ? <IncidentRows records={recent.data} monitors={monitors} />
          : <Empty icon={CheckCircle2} title="No incidents recorded" detail="New incidents appear here when a monitor repeatedly fails." />}
      </section>
    </div>
    <section className="card endpoint-panel">
      <CardHeading title="Endpoints"><a className="card-link" href="#/monitors">All monitors</a></CardHeading>
      {monitorList.loading && !monitorList.data ? <Pending>Loading monitors…</Pending> : currentMonitors.length
        ? <MonitorTable monitors={currentMonitors.slice(0, 6)} />
        : <Empty title="No monitors yet" detail="Add an endpoint to start recording health checks." />}
    </section>
  </>
}

export function Monitors({ monitors, monitorList, addMonitor }) {
  const [filter, setFilter] = useState('All statuses')
  const shown = monitors.filter((monitor) => filter === 'All statuses' || filter === monitorStatus(monitor))
  return <>
    <PageHeading title="Monitors"><AddMonitorButton onClick={addMonitor} /></PageHeading>
    <section className="card">
      <CardHeading title="Endpoints"><Select label="Filter monitor status" value={filter} onChange={(event) => setFilter(event.target.value)}>
        {['All statuses', 'Healthy', 'Failing', 'Pending', 'Paused', 'Archived'].map((item) => <option key={item}>{item}</option>)}
      </Select></CardHeading>
      <Notice error>{monitorList.error}</Notice>
      {monitorList.loading && !monitorList.data ? <Pending>Loading monitors…</Pending> : shown.length
        ? <MonitorTable monitors={shown} />
        : <Empty title={monitors.length ? 'No monitors match this status' : 'No monitors yet'} detail={monitors.length ? null : 'Add an endpoint to start recording health checks.'} />}
    </section>
  </>
}

function resultLabel(check) {
  return check.status_code != null ? `HTTP ${check.status_code}` : errorLabels[check.error] || 'Request failed'
}

function CheckRows({ records }) {
  return <ul className="record-list">{records.map((check) => <li key={check.id}>
    <span className={`record-icon ${check.is_healthy ? 'green' : 'red'}`}><Activity size={17} /></span>
    <div className="record-main">
      <strong>{resultLabel(check)}</strong><span>{formatDate(check.checked_at)}</span>
      {check.interval_reason && <span>
        {check.effective_interval_seconds}s → {check.next_interval_seconds}s · {intervalReasons[check.interval_reason]}
      </span>}
    </div>
    <span className="record-aside">{check.response_time_ms === null ? '—' : `${formatNumber(check.response_time_ms)} ms`}</span>
  </li>)}</ul>
}

function SentryRows({ records }) {
  return <ul className="record-list">{records.map((event) => <li key={event.event_id}>
    <span className="record-icon violet"><CircleAlert size={17} /></span>
    <div className="record-main">
      <strong>{event.title}</strong>
      <span>{event.service && event.environment ? `${event.service} / ${event.environment}` : 'Service or environment unverified'} · {formatEvidenceDate(event.occurred_at)}</span>
    </div>
  </li>)}</ul>
}

export function MonitorDetail({ id, api, revision, refresh }) {
  const prefix = `/monitors/${id}`
  const monitor = useApiData(api, prefix, revision)
  const checks = useApiData(api, `${prefix}/checks?limit=12`, revision)
  const errors = useApiData(api, `${prefix}/sentry/events?limit=12`, revision)
  const [busy, setBusy] = useState(null)
  const [notice, setNotice] = useState(null)
  const [dialog, setDialog] = useState(null)
  const state = monitor.data?.state
  const checking = state === 'active'
  const archived = state === 'archived'

  function saved(message) {
    setNotice({ message })
    setDialog(null)
    refresh()
  }

  async function run(action) {
    setBusy(action)
    setNotice(null)
    try {
      const response = await api(`${prefix}/${action}`, { method: 'POST' })
      setNotice(action === 'checks'
        ? { message: `Health check recorded · ${resultLabel(response)}`, error: !response.is_healthy }
        : { message: `Sentry sync · ${response.imported} added, ${response.verified_existing} verified from history, ${response.already_saved} already saved, ${response.skipped_unmatched} unmatched, ${response.skipped_invalid} invalid.${response.has_more ? ' More events exist in Sentry.' : ''}` })
      refresh()
    } catch (error) {
      setNotice({ message: error.message, error: true })
    } finally {
      setBusy(null)
    }
  }

  return <>
    <PageHeading eyebrow={<a href="#/monitors">Monitors</a>} title={monitor.data?.name || 'Monitor'}>
      {monitor.data && !archived && <>
        <button type="button" className="button secondary" disabled={busy !== null || monitor.loading} onClick={() => setDialog('edit')}><Pencil size={16} />Edit</button>
        <button type="button" className="button secondary" disabled={busy !== null || monitor.loading} onClick={() => setDialog(checking ? 'paused' : 'active')}>
          {checking ? <><Pause size={16} />Pause</> : <><Play size={16} />Resume</>}
        </button>
        <button type="button" className="button secondary" disabled={busy !== null || monitor.loading} onClick={() => setDialog('archived')}><Archive size={16} />Archive</button>
        {checking && <button type="button" className="button primary" disabled={busy !== null || monitor.loading} onClick={() => run('checks')}><Activity size={17} />{busy === 'checks' ? 'Checking…' : 'Run check'}</button>}
      </>}
    </PageHeading>
    <Notice error>{monitor.error}</Notice>
    <Notice error={notice?.error}>{notice?.message}</Notice>
    {monitor.loading && !monitor.data && <Pending>Loading monitor…</Pending>}
    {monitor.data && <>
      <section className="card monitor-profile">
        <Status value={monitorStatus(monitor.data)} />
        <span className="endpoint-url" title={monitor.data.url}>{monitor.data.url}</span>
        <dl><dt>Expected status</dt><dd>HTTP {monitor.data.expected_status}</dd></dl>
        <dl><dt>Mode</dt><dd>{modeLabel(monitor.data)}</dd></dl>
        <dl><dt>Configured interval</dt><dd>{monitor.data.interval_seconds}s</dd></dl>
        <dl><dt>Effective interval</dt><dd>{monitor.data.effective_interval_seconds}s</dd></dl>
        <dl><dt>Next check</dt><dd>{checking ? formatTime(monitor.data.next_check_at) : 'Unscheduled'}</dd></dl>
        <dl><dt>Schedule reason</dt><dd>{intervalReasons[monitor.data.interval_reason]}</dd></dl>
      </section>
      {archived && <Notice>This monitor is archived. Its history is read-only.</Notice>}
      {state === 'paused' && <Notice>Scheduled and manual checks resume when you reactivate this monitor.</Notice>}
      <ResponsePanel api={api} revision={revision} monitorId={id} />
      <div className="detail-grid">
        <section className="card">
          <CardHeading title="Recent checks" /><Notice error>{checks.error}</Notice>
          {checks.loading && !checks.data ? <Pending /> : checks.data?.length ? <CheckRows records={checks.data} /> : <Empty title="No checks recorded yet" />}
        </section>
        <section className="card">
          <CardHeading title="Sentry errors">{!archived && <button type="button" className="button secondary small" disabled={busy !== null || monitor.loading} onClick={() => run('sentry/sync')}>{busy === 'sentry/sync' ? 'Syncing…' : 'Sync Sentry'}</button>}</CardHeading>
          <Notice error>{errors.error}</Notice>
          {errors.loading && !errors.data ? <Pending /> : errors.data?.length ? <SentryRows records={errors.data} /> : <Empty icon={CircleAlert} title="No Sentry errors imported" />}
        </section>
      </div>
    </>}
    {dialog === 'edit' && <MonitorFormDialog api={api} monitor={monitor.data} onClose={() => setDialog(null)} onSaved={() => saved('Monitor settings saved.')} />}
    {dialog && dialog !== 'edit' && <MonitorStateDialog api={api} monitorId={id} state={dialog} onClose={() => setDialog(null)} onSaved={() => saved(`Monitor ${dialog === 'active' ? 'resumed' : dialog}.`)} />}
  </>
}

export function Incidents({ api, revision, monitors }) {
  const [filter, setFilter] = useState('all')
  const [offset, setOffset] = useState(0)
  const incidents = useApiData(api, `/incidents?limit=${PAGE_SIZE}&offset=${offset}${filter === 'all' ? '' : `&status=${filter}`}`, revision)
  return <>
    <PageHeading title="Incidents" />
    <section className="card">
      <CardHeading title="Incident history"><Select label="Filter incidents" value={filter} onChange={(event) => { setFilter(event.target.value); setOffset(0) }}>
        <option value="all">All incidents</option><option value="open">Open</option><option value="resolved">Resolved</option>
      </Select></CardHeading>
      <Notice error>{incidents.error}</Notice>
      {incidents.loading && !incidents.data ? <Pending /> : incidents.data?.length
        ? <IncidentRows records={incidents.data} monitors={monitors} />
        : <Empty icon={CircleAlert} title="No incidents in this view" />}
      {incidents.data && <Pager offset={offset} limit={PAGE_SIZE} count={incidents.data.length} setOffset={setOffset} />}
    </section>
  </>
}

const requestRuleLabels = {
  invalid_identifier: 'Item ID outside the allowlist',
  invalid_shape: 'Unexpected request fields or format',
  input_too_long: 'Input limit exceeded',
}

function requestAlertLabel(record) {
  return `${record.request_method} rejected · ${requestRuleLabels[record.request_rule] || 'Input policy violation'}`
}

function securityAlertLabel(alert) {
  return alert.alert_type === 'suspicious_request'
    ? requestAlertLabel(alert)
    : `${alert.failure_count} failed logins from one source`
}

function Timeline({ entries }) {
  return <ol className="timeline">{entries.map((entry) => {
    const check = entry.check
    const event = entry.event
    const alert = entry.alert
    const Icon = check ? Activity : event ? CircleAlert : ShieldAlert
    const tone = check ? check.is_healthy ? 'green' : 'red' : event ? 'violet' : 'amber'
    const label = check ? 'Health check' : event ? 'Sentry error' : 'Security alert'
    const detail = check ? resultLabel(check) : event ? event.title : securityAlertLabel(alert)
    const key = `${entry.source}-${check?.id ?? event?.event_id ?? alert.id}`
    return <li key={key}>
      <span className={`record-icon ${tone}`}><Icon size={17} /></span>
      <div className="record-main"><span>{label}</span><strong>{detail}</strong>{event && <span>{event.service} / {event.environment}</span>}</div>
      <time dateTime={entry.occurred_at}>{formatEvidenceDate(entry.occurred_at)}</time>
    </li>
  })}</ol>
}

export function IncidentDetail({ id, api, revision, monitors }) {
  const [offset, setOffset] = useState(0)
  const incident = useApiData(api, `/incidents/${id}?limit=1`, revision)
  const timeline = useApiData(api, `/incidents/${id}/timeline?limit=${PAGE_SIZE}&offset=${offset}`, revision)
  const record = incident.data?.incident
  const monitor = monitors.find((item) => item.id === record?.monitor_id)

  return <>
    <PageHeading eyebrow={<a href="#/incidents">Incidents</a>} title={`Incident #${id}`}>
      {record && <Status value={record.status} />}
    </PageHeading>
    <Notice error>{incident.error}</Notice>
    {incident.loading && !incident.data && <Pending>Loading incident…</Pending>}
    {record && <>
      {record.status === 'open' && monitor?.state === 'archived' && <Notice>The monitor was archived while this incident was open. Its last recorded status is preserved.</Notice>}
      <section className="card incident-profile">
        <dl><dt>Monitor</dt><dd><a className="row-link" href={`#/monitors/${record.monitor_id}`}>{monitor?.name || `Monitor ${record.monitor_id}`}</a></dd></dl>
        <dl><dt>First failure</dt><dd>{formatDate(record.started_at)}</dd></dl>
        <dl><dt>Opened</dt><dd>{formatDate(record.opened_at)}</dd></dl>
        <dl><dt>Resolved</dt><dd>{formatDate(record.resolved_at)}</dd></dl>
      </section>
      <div className="detail-grid incident-grid">
        <section className="card">
          <CardHeading title="Evidence timeline" subtitle="Events are grouped by monitor and time. Investigate them as separate leads." /><Notice error>{timeline.error}</Notice>
          {timeline.loading && !timeline.data ? <Pending /> : timeline.data?.length
            ? <Timeline entries={timeline.data} /> : <Empty icon={Timer} title="No evidence on this page" />}
          {timeline.data && <Pager offset={offset} limit={PAGE_SIZE} count={timeline.data.length} setOffset={setOffset} />}
        </section>
        <AnalysisPanel api={api} id={id} />
      </div>
    </>}
  </>
}

function AnalysisPanel({ api, id }) {
  const [analysis, setAnalysis] = useState(null)
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState(null)

  async function run(useAi) {
    setBusy(useAi ? 'ai' : 'local')
    setError(null)
    try {
      setAnalysis(await api(`/incidents/${id}/analysis`, { method: 'POST', json: { use_ai: useAi } }))
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy(null)
    }
  }

  return <section className="card analysis-card">
    <CardHeading title="Incident briefing" />
    <Notice error>{error}</Notice>
    <div className="analysis-actions">
      <button className="button secondary small" onClick={() => run(false)} disabled={busy !== null}><FileText size={16} />{busy === 'local' ? 'Generating…' : 'Generate briefing'}</button>
      <button className="button secondary small" onClick={() => run(true)} disabled={busy !== null}><Sparkles size={16} />{busy === 'ai' ? 'Generating…' : 'AI explanation'}</button>
    </div>
    {!analysis && <p className="analysis-placeholder">Summarize the recorded evidence and get investigation steps.</p>}
    {analysis && <div className="analysis-body" aria-live="polite">
      <p>{analysis.summary}</p>
      <dl className="analysis-counts">
        <div><dt>Failed checks</dt><dd>{analysis.facts.failed_checks}</dd></div>
        <div><dt>Sentry errors</dt><dd>{analysis.facts.sentry_errors}</dd></div>
        <div><dt>Security alerts</dt><dd>{analysis.facts.security_alerts}</dd></div>
      </dl>
      <h3>Investigation steps</h3><ol>{analysis.next_steps.map((step, index) => <li key={index}>{step}</li>)}</ol>
      {analysis.ai_status === 'not_configured' && <Notice>Set the OpenAI API key in PulseGuard to enable AI explanations.</Notice>}
      {analysis.ai_status === 'unavailable' && <Notice>The AI explanation is temporarily unavailable. The local briefing is shown above.</Notice>}
      {analysis.ai && <div className="ai-interpretation"><h3>AI interpretation</h3><p>{analysis.ai.interpretation}</p>
        <ol>{analysis.ai.next_steps.map((step, index) => <li key={index}>{step}</li>)}</ol></div>}
    </div>}
  </section>
}

export function Security({ api, revision, monitors, monitorList }) {
  const [selected, setSelected] = useState('')
  const monitorId = monitors.find((item) => String(item.id) === selected)?.id || monitors[0]?.id
  return <>
    <PageHeading title="Security">
      {monitorId && <MonitorSelect monitors={monitors} value={monitorId} onChange={setSelected} />}
    </PageHeading>
    <Notice error>{monitorList.error}</Notice>
    {monitorId ? <SecurityLists key={monitorId} api={api} revision={revision} id={monitorId} /> : (
      <section className="card">{monitorList.loading ? <Pending /> : <Empty icon={ShieldAlert} title="No monitors yet" detail="Security alerts are grouped by monitor." />}</section>
    )}
  </>
}

function SecurityLists({ api, revision, id }) {
  const [alertOffset, setAlertOffset] = useState(0)
  const [eventOffset, setEventOffset] = useState(0)
  const alerts = useApiData(api, `/monitors/${id}/security/alerts?limit=${PAGE_SIZE}&offset=${alertOffset}`, revision)
  const events = useApiData(api, `/monitors/${id}/security/events?limit=${PAGE_SIZE}&offset=${eventOffset}`, revision)
  return <div className="detail-grid">
    <section className="card">
      <CardHeading title="Alerts" /><Notice error>{alerts.error}</Notice>
      {alerts.loading && !alerts.data ? <Pending /> : alerts.data?.length ? <ul className="record-list">
        {alerts.data.map((alert) => <li key={alert.id}>
          <span className="record-icon amber"><ShieldAlert size={17} /></span>
          <div className="record-main"><strong>{securityAlertLabel(alert)}</strong><span>{formatDate(alert.triggered_at)}</span></div>
        </li>)}
      </ul> : <Empty icon={ShieldAlert} title="No security alerts on this page" />}
      {alerts.data && <Pager offset={alertOffset} limit={PAGE_SIZE} count={alerts.data.length} setOffset={setAlertOffset} />}
    </section>
    <section className="card">
      <CardHeading title="Security events" /><Notice error>{events.error}</Notice>
      {events.loading && !events.data ? <Pending /> : events.data?.length ? <ul className="record-list">
        {events.data.map((event) => <li key={event.event_id}>
          <span className="record-icon amber"><ShieldAlert size={17} /></span>
          <div className="record-main"><strong>{event.event_type === 'suspicious_request' ? requestAlertLabel(event) : 'Failed login'}</strong><span>{formatDate(event.received_at)}</span></div>
          <code className="record-aside" title="Source fingerprint">{event.source_fingerprint.slice(0, 8)}…</code>
        </li>)}
      </ul> : <Empty icon={ShieldAlert} title="No security events on this page" />}
      {events.data && <Pager offset={eventOffset} limit={PAGE_SIZE} count={events.data.length} setOffset={setEventOffset} />}
    </section>
  </div>
}
