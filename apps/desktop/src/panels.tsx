import { useEffect, useState } from 'react'
import { ArrowDown, Bell, GitBranch, Monitor, Play, RefreshCw, Square } from 'lucide-react'
import { api, dollars, groupBy, label, usagePath, type Connection, type Notice, type Preview, type RunDetail, type Snapshot, type Usage } from './api'

export function Status({ state }: { state: string }) {
  return <span className={`status state-${state}`}><i />{label(state)}</span>
}

export function Activity({ notices, runs, inspect, read }: {
  notices: Notice[]; runs: Snapshot['runs']; inspect: (id: string) => void; read?: (notice: Notice) => void
}) {
  return <div className="list">
    {!notices.length && <p className="empty"><Bell size={17} /> No run activity yet.</p>}
    {notices.map(notice => <div className="list-row" key={notice.id}>
      <button className="text-button grow" onClick={() => { inspect(notice.run_id); read?.(notice) }}>
        <span className={notice.read_at ? 'muted' : ''}>{runs.find(run => run.id === notice.run_id)?.goal ?? notice.run_id}</span>
        <small className="muted">{new Date(notice.created_at.replace(' ', 'T') + 'Z').toLocaleString()}</small>
      </button>
      <Status state={notice.state} />
      {read && !notice.read_at && <button title="Mark as read" onClick={() => read(notice)}>Mark read</button>}
    </div>)}
  </div>
}

export function PreviewPane({ status, close, changed }: {
  status: Preview | null; close: () => void; changed: (status: Preview) => void
}) {
  const [revision, refresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const url = status?.url && /^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/.test(status.url) ? status.url : null
  async function control(method: 'POST' | 'DELETE') {
    setBusy(true)
    setError('')
    try { changed(await api('/console/preview', method)) }
    catch (error) { setError(error instanceof Error ? error.message : String(error)) }
    finally { setBusy(false) }
  }
  return <aside className="preview-pane">
    <div className="row panel-heading"><h2><Monitor size={17} /> Local preview</h2><button onClick={close}>Hide</button></div>
    <div className="preview-tools">
      <button disabled={busy || !!url || !status?.configured} onClick={() => void control('POST')}><Play size={14} /> Start</button>
      <button disabled={busy || !url} onClick={() => void control('DELETE')}><Square size={14} /> Stop</button>
      <button disabled={!url} onClick={() => refresh(value => value + 1)}><RefreshCw size={14} /> Refresh</button>
    </div>
    {error && <p className="error">{error}</p>}
    {url ? <><code>{url}</code><iframe key={revision} title="Local site preview" src={url}
      sandbox="allow-scripts" referrerPolicy="no-referrer" /></> :
      <p className="empty">{status?.configured ? 'Start the Docker preview to view the built site here.' :
        'Set HARNESS_PREVIEW_DIR to the folder containing the site build.'}</p>}
  </aside>
}

function Gauge({ title, source, used, limit, format = (value: number) => value.toLocaleString() }: {
  title: string; source: string; used: number; limit: number | null; format?: (value: number) => string
}) {
  return <div className="gauge">
    <div className="row"><strong>{title}</strong><span className={`status ${source === 'live' ? 'state-completed' : ''}`}>{source}</span></div>
    <progress aria-label={title} max={100} value={limit === null ? 0 : limit === 0 ? 100 : Math.min(100, used / limit * 100)} />
    <small className="muted">{format(used)} used · {limit === null ? 'Limit unconfigured' : `${format(limit)} limit`}</small>
  </div>
}

export function UsagePanel({ connections, refreshConnections }: {
  connections: Connection[]; refreshConnections: () => void
}) {
  const [selected, select] = useState('')
  const [value, setValue] = useState<Usage | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const id = selected || connections[0]?.id
  useEffect(() => {
    if (!id) return
    let active = true
    const update = () => api<Usage>(usagePath(id)).then(result => {
      if (active) setValue(previous => ({ ...result, provider_week: result.provider_week ?? previous?.provider_week ?? null }))
    }).catch(error => { if (active) setError(error.message) })
    void update()
    const timer = window.setInterval(update, 15000)
    return () => { active = false; clearInterval(timer) }
  }, [id])
  async function refresh() {
    if (!id) return
    setBusy(true)
    setError('')
    try { setValue(await api(usagePath(id), 'POST')); refreshConnections() }
    catch (error) { setError(error instanceof Error ? error.message : String(error)) }
    finally { setBusy(false) }
  }
  const current = connections.find(connection => connection.id === id)
  return <section className="panel">
    <div className="row panel-heading"><h2>Usage limits</h2><button onClick={() => void refresh()} disabled={!id || busy}><RefreshCw size={15} /> Refresh</button></div>
    {id ? <label>Model<select disabled={busy} value={id} onChange={event => { setValue(null); setError(''); select(event.target.value) }}>
      {connections.map(connection => <option value={connection.id} key={connection.id}>{connection.id}</option>)}
    </select></label> : <p className="empty">Configure a model connection to see usage.</p>}
    {current && <small className="muted">{current.connected ? 'Connected' : 'Disconnected'} · {current.provider}</small>}
    {error && <p className="error">{error}</p>}
    {value?.windows.map(window => <Gauge key={window.window} title={window.window === '5h' ? 'Rolling 5 hours' : 'Rolling 1 week'}
      source={window.source} used={window.used_tokens} limit={window.limit_tokens} format={count => `${count.toLocaleString()} tokens`} />)}
    {value?.provider_week && <Gauge title="Provider weekly reset" source={value.provider_week.source}
      used={value.provider_week.used_usd_micros} limit={value.provider_week.limit_usd_micros} format={dollars} />}
    {!!value?.provider_rate_limits.length && <details><summary>Provider rate limits</summary>
      {value.observed_at && <small className="muted">Observed {new Date(value.observed_at * 1000).toLocaleString()}</small>}
      {value.provider_rate_limits.map(limit => <Gauge key={limit.kind} title={label(limit.kind)} source={limit.source}
        used={limit.limit - limit.remaining} limit={limit.limit} />)}
    </details>}
  </section>
}

export function SwarmGraph({ run, job }: { run: RunDetail; job: (id: string) => void }) {
  const plan = run.jobs.find(step => step.step === 'plan')
  const review = run.jobs.find(step => step.step === 'review')
  const workers = groupBy(run.jobs.filter(step => step.step.startsWith('worker-')), step => step.step.split('/')[0])
  return <section className="dag" aria-label="Swarm execution graph">
    <div className="node"><GitBranch size={15} /> Plan {plan && <button onClick={() => job(plan.job_id)}><Status state={plan.state} /></button>}</div>
    <ArrowDown size={17} />
    <div className="fanout">
      {workers.size ? [...workers].map(([name, steps]) => <div key={name} className="node">
        <strong>{name}</strong>
        {steps.map(step => <button key={step.job_id} onClick={() => job(step.job_id)}>
          Attempt {Number(step.step.split('/')[1]) + 1} <Status state={step.state} />
        </button>)}
      </div>) : run.action.spec.packets.map(packet => <div className="node" key={packet.paths[0]}>{packet.goal}</div>)}
    </div>
    <ArrowDown size={17} />
    <div className="node">Review {review && <button onClick={() => job(review.job_id)}><Status state={review.state} /></button>}</div>
  </section>
}
