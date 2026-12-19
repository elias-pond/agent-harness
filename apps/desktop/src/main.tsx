import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { Activity as Pulse, Bell, Bot, CircleStop, GitBranch, Kanban, LayoutGrid, Monitor, Plus, ShieldAlert, X } from 'lucide-react'
import { api, apiBase, dollars, groupBy, label, type Agent, type Connection, type JobDetail, type Notice, type Preview, type RunDetail, type Snapshot, type Task } from './api'
import { AgentForm, SkillForm, SubmitForm, SwarmForm, TaskBudgetForm, TaskForm } from './forms'
import { Activity, PreviewPane, Status, SwarmGraph, UsagePanel } from './panels'
import './style.css'

type Page = 'Command center' | 'Task board' | 'Swarms' | 'Bots & skills' | 'Notifications'
type Modal =
  | { kind: 'agent'; agent?: Agent }
  | { kind: 'task'; task?: Task }
  | { kind: 'budget'; task: Task }
  | { kind: 'run' | 'approval'; id: string }
  | { kind: 'job'; id: string }
  | { kind: 'skill' | 'swarm' | 'autonomy' | 'panic' }

const pages = [
  { name: 'Command center', icon: LayoutGrid }, { name: 'Task board', icon: Kanban },
  { name: 'Swarms', icon: GitBranch }, { name: 'Bots & skills', icon: Bot }, { name: 'Notifications', icon: Bell },
] as const
const initial: Snapshot = { agents: [], tasks: [], jobs: [], runs: [], swarm_jobs: [] }

function Dialog({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return <dialog ref={ref} aria-labelledby="dialog-title" onCancel={event => { event.preventDefault(); close() }}>
    <header className="row"><h2 id="dialog-title">{title}</h2><button aria-label="Close dialog" onClick={close}><X size={17} /></button></header>
    <div className="dialog-body">{children}</div>
  </dialog>
}

function useDetail<T>(url: string, version: Snapshot) {
  const [record, setRecord] = useState<T | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    api<T>(url).then(value => { if (active) { setRecord(value); setError('') } })
      .catch(error => { if (active) setError(error.message) })
    return () => { active = false }
  }, [url, version])
  return { record, error }
}

function RunPanel({ id, approval, version, execute, decide, job }: {
  id: string; approval: boolean; version: Snapshot; execute: (id: string) => void;
  decide: (id: string, approve: boolean) => Promise<void>; job: (id: string) => void
}) {
  const { record: run, error } = useDetail<RunDetail>(`/swarms/${id}`, version)
  if (error || !run) return <p className={error ? 'error' : 'muted'}>{error || 'Loading run…'}</p>
  const { spec, project, skills } = run.action
  const resumable = run.state === 'ready' || (run.state === 'paused' && run.jobs.every(item => item.state === 'completed'))
  return <div className="form">
    <div className="row"><h3>{spec.goal}</h3><Status state={run.state} /></div>
    {run.result.blocker && <p className="muted">{run.result.blocker}</p>}
    {run.result.branch && <code>{run.result.branch}</code>}
    {approval && <section className="inset form">
      <p>Approve the model calls, scoped edits, Git operations, and sandbox commands in this snapshot.</p>
      <small>{project}</small>
      <ul>{spec.packets.map(packet => <li key={packet.paths[0]}>
        <strong>{packet.goal}</strong> · {packet.tokens.toLocaleString()} tokens
        <p className="muted">{packet.paths.join(', ')}</p><p>{packet.criteria.join(' · ')}</p>
      </li>)}</ul>
      <p>Task cap {dollars(spec.usd_micros)} · Tests {spec.test.length ? JSON.stringify(spec.test) : 'Diff check only'}</p>
      <ul>{(['headmaster', 'worker', 'mid', 'reviewer'] as const).map(role => {
        const config = spec[role] ?? spec.headmaster
        return <li key={role}><strong>{role}</strong> · {config.connection} · {config.thinking}
          <p>{config.instructions}</p>
          {config.skill && <details><summary>{config.skill}</summary><pre>{skills[config.skill]}</pre></details>}
        </li>
      })}</ul>
      {run.approval === 'pending' && <SubmitForm name="Apply decision" save={data => decide(id, data.get('decision') === 'approve')}>
        <label>Decision<select name="decision" required defaultValue="">
          <option value="">Choose a decision</option><option value="approve">Approve</option><option value="deny">Deny</option>
        </select></label>
      </SubmitForm>}
    </section>}
    <SwarmGraph run={run} job={job} />
    {run.result.cards?.map((card, index) => <details key={index} className="inset">
      <summary>Worker handoff {index + 1} · {card.test_result}</summary>
      <p>{card.files_changed.join(', ')}</p>
      <pre>{[card.diff_summary, ...card.blockers].filter(Boolean).join('\n')}</pre>
      <small>{card.tiers.join(' → ')}</small>
      {card.commit && <p><code>{card.commit}</code></p>}
    </details>)}
    {resumable && <button className="primary" onClick={() => execute(id)}>{run.state === 'paused' ? 'Resume swarm' : 'Run approved swarm'}</button>}
  </div>
}

function JobPanel({ id, version, update }: { id: string; version: Snapshot; update: () => void }) {
  const { record: job, error } = useDetail<JobDetail>(`/inference/jobs/${id}`, version)
  if (error || !job) return <p className={error ? 'error' : 'muted'}>{error || 'Loading agent message…'}</p>
  return <div className="form">
    <div className="row"><strong>{job.connection}</strong><Status state={job.state} /></div>
    {job.reason && <p>{label(job.reason)}</p>}
    {job.retry_at && <p className="muted">Retry eligible {new Date(job.retry_at * 1000).toLocaleString()}</p>}
    {job.completion && <pre className="inset">{job.completion.text}</pre>}
    {['ready', 'paused'].includes(job.state) && <SubmitForm name="Run selected model" save={async data => {
      await api(`/inference/jobs/${id}/run`, 'POST', {
        connection: data.get('connection'), approve_external: data.has('external'),
      })
      update()
    }}>
      <label>{job.state === 'paused' ? 'Retry or switch model' : 'Model'}<select name="connection">
        <option value={job.connection}>{job.connection}</option>
        {job.alternatives.map(connection => <option key={connection}>{connection}</option>)}
      </select></label>
      <label className="check"><input type="checkbox" name="external" /> Approve sending this job to the selected external provider</label>
    </SubmitForm>}
  </div>
}

function App() {
  const [page, setPage] = useState<Page>('Command center')
  const [snapshot, setSnapshot] = useState(initial)
  const [notices, setNotices] = useState<Notice[]>([])
  const [connections, setConnections] = useState<Connection[]>([])
  const [skills, setSkills] = useState<string[]>([])
  const [live, setLive] = useState(false)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [showPreview, setShowPreview] = useState(false)
  const [autonomy, setAutonomy] = useState(false)
  const [modal, setModal] = useState<Modal | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const prompted = useRef(new Set<string>())
  const queued = useRef(new Set<string>())
  const [authorization, setAuthorization] = useState('')
  const close = () => setModal(null)
  const fail = (error: unknown) => setError(error instanceof Error ? error.message : String(error))
  const refreshSnapshot = useCallback(() => { void api<Snapshot>('/console/snapshot').then(setSnapshot).catch(fail) }, [])
  const refreshConnections = useCallback(() => { void api<Connection[]>('/providers').then(setConnections).catch(fail) }, [])
  const refreshSkills = useCallback(() => { void api<string[]>('/skills').then(setSkills).catch(fail) }, [])
  useEffect(() => {
    const source = new EventSource(apiBase + '/console/events')
    source.onopen = () => { setLive(true); refreshConnections(); refreshSkills() }
    source.onerror = () => setLive(false)
    source.addEventListener('snapshot', event => setSnapshot(JSON.parse(event.data)))
    source.addEventListener('notification', event => {
      const notice: Notice = JSON.parse(event.data)
      setNotices(current => [notice, ...current.filter(item => item.id !== notice.id)])
    })
    return () => source.close()
  }, [refreshConnections, refreshSkills])
  useEffect(() => {
    if (!modal) {
      const pause = snapshot.jobs.find(job => job.state === 'paused' &&
        ['provider_quota', 'provider_rate_limit'].includes(job.reason ?? '') && !prompted.current.has(job.id))
      if (pause) { prompted.current.add(pause.id); setModal({ kind: 'job', id: pause.id }) }
    }
  }, [snapshot, modal])
  useEffect(() => {
    if (showPreview) void api<Preview>('/console/preview').then(setPreview).catch(fail)
  }, [showPreview, live])
  const urgent = snapshot.runs.filter(run => run.state === 'pending')
  const active = snapshot.runs.filter(run => ['ready', 'running', 'paused'].includes(run.state))
  const inspect = (id: string) => setModal({ kind: urgent.some(run => run.id === id) ? 'approval' : 'run', id })
  const job = (id: string) => setModal({ kind: 'job', id })
  function read(notice: Notice) {
    if (notice.read_at) return
    void api(`/notifications/${notice.id}/read`, 'POST').then(() =>
      setNotices(current => current.map(item => item.id === notice.id ? { ...item, read_at: new Date().toISOString() } : item))).catch(fail)
  }
  async function queue(task: Task, agent: Agent) {
    if (!agent.profile || queued.current.has(task.id)) return
    queued.current.add(task.id)
    try {
      const created = await api<JobDetail>('/inference/jobs', 'POST', {
        task_id: task.id, connection: agent.profile.connection, request: {
          thinking: agent.profile.thinking,
          messages: [{ role: 'user', content: agent.profile.instructions }, { role: 'user', content: task.goal }],
        },
      })
      job(created.id)
      refreshSnapshot()
    } catch (error) { fail(error) }
    finally { queued.current.delete(task.id) }
  }
  function execute(id: string) {
    close()
    void api(`/swarms/${id}/run`, 'POST').then(refreshSnapshot).catch(fail)
  }
  const unread = notices.filter(notice => !notice.read_at).length
  const jobsByTask = groupBy(snapshot.jobs, item => item.task_id)
  const swarmJobs = new Set(snapshot.swarm_jobs)
  const tasks = snapshot.tasks.filter(task => !jobsByTask.get(task.id)?.some(job => swarmJobs.has(job.id)))
  const columns = [
    { name: 'Queued', states: ['ready'] }, { name: 'In progress', states: ['running'] },
    { name: 'Needs attention', states: ['paused', 'uncertain', 'cancelled'] }, { name: 'Complete', states: ['completed'] },
  ]
  const titles = { agent: 'Bot configuration', task: 'New task', budget: 'Task budget', skill: 'New skill', swarm: 'New swarm',
    run: 'Swarm execution', approval: 'Swarm approval', job: 'Agent job', autonomy: 'Enable Full Autonomy?',
    panic: 'Kill all agents?' }
  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-icon"><GitBranch size={19} /></div><strong>Agent Harness</strong></div>
      <nav aria-label="Workspace">{pages.map(({ name, icon: Icon }) => <button
        className={page === name ? 'selected' : ''} key={name} aria-current={page === name ? 'page' : undefined}
        onClick={() => setPage(name)}><Icon size={17} />{name}{name === 'Notifications' && unread > 0 && <span className="count">{unread}</span>}</button>)}</nav>
      <div className="connection"><i className={live ? 'online' : ''} />{live ? 'Live · loopback' : 'Connecting to orchestrator'}</div>
    </aside>
    <div className="work-area">
      <header className="topbar">
        <span className="breadcrumb">{page}</span>
        <div className="actions">
          <button aria-pressed={autonomy} onClick={() => autonomy ? setAutonomy(false) : setModal({ kind: 'autonomy' })}>
            <ShieldAlert size={15} /> Full Autonomy {autonomy ? 'on' : 'off'}
          </button>
          <button aria-pressed={showPreview} onClick={() => setShowPreview(!showPreview)}><Monitor size={15} /> Preview</button>
          <button className="danger" onClick={() => setModal({ kind: 'panic' })}><CircleStop size={16} /> Kill All Agents</button>
        </div>
      </header>
      <div className="workspace">
        <main className="content">
          {error && <div role="alert" className="banner error row">{error}<button aria-label="Dismiss error" onClick={() => setError('')}><X size={15} /></button></div>}
          {message && <div role="status" className="banner row">{message}<button aria-label="Dismiss status" onClick={() => setMessage('')}><X size={15} /></button></div>}
          <div className="row page-heading"><h1>{page}</h1><div className="actions">
            {['Command center', 'Swarms'].includes(page) && <button className="primary" onClick={() => setModal({ kind: 'swarm' })}><Plus size={16} /> New swarm</button>}
            {page === 'Task board' && <button className="primary" onClick={() => setModal({ kind: 'task' })}><Plus size={16} /> New task</button>}
            {page === 'Bots & skills' && <><button onClick={() => setModal({ kind: 'skill' })}><Plus size={16} /> New skill</button>
              <button className="primary" onClick={() => setModal({ kind: 'agent' })}><Plus size={16} /> New bot</button></>}
          </div></div>
          {page === 'Command center' && <>
            <div className="metrics">
              {[
                { caption: 'Bots / agents', value: snapshot.agents.length, icon: Bot, target: 'Bots & skills' },
                { caption: 'Active swarms', value: active.length, icon: GitBranch, target: 'Swarms' },
                { caption: 'Handoffs', value: snapshot.runs.reduce((sum, run) => sum + (run.handoffs ?? 0), 0), icon: Kanban, target: 'Swarms' },
                { caption: 'Urgent approvals', value: urgent.length, icon: ShieldAlert, target: 'Swarms' },
              ].map(({ caption, value, icon: Icon, target }) => <button className="metric" key={caption} onClick={() => setPage(target as Page)}>
                <span><Icon size={16} />{caption}</span><strong>{value}</strong>
              </button>)}
            </div>
            <div className="overview-grid">
              <div className="stack">
                <section className="panel"><div className="row panel-heading"><h2>Swarm queue</h2></div>
                  {!urgent.length && !active.length && <p className="empty">No swarms awaiting action.</p>}
                  {[...urgent, ...active].map(run => <div className="list-row" key={run.id}>
                    <button className="text-button grow" onClick={() => inspect(run.id)}>{run.goal}</button><Status state={run.state} />
                  </div>)}
                </section>
                <section className="panel"><div className="row panel-heading"><h2><Pulse size={16} /> Live activity</h2><button onClick={() => setPage('Notifications')}>View inbox</button></div>
                  {snapshot.jobs.slice(0, 5).map(item => <div className="list-row" key={item.id}>
                    <button className="text-button grow" onClick={() => job(item.id)}>
                      {snapshot.tasks.find(task => task.id === item.task_id)?.goal ?? item.id}
                      <small className="muted">{item.connection}</small>
                    </button>
                    <Status state={item.state} />
                  </div>)}
                  <Activity notices={notices.slice(0, 8)} runs={snapshot.runs} inspect={inspect} />
                </section>
              </div>
              <UsagePanel connections={connections} refreshConnections={refreshConnections} />
            </div>
          </>}
          {page === 'Swarms' && <section className="panel">
            {!snapshot.runs.length && <p className="empty">Create a swarm to start planning scoped work.</p>}
            {[...urgent, ...snapshot.runs.filter(run => run.state !== 'pending')].map(run => <div className="list-row" key={run.id}>
              <button className="text-button grow" onClick={() => inspect(run.id)}>{run.goal}
                {run.blocker && <small className="muted">{run.blocker}</small>}
              </button>
              {!!run.handoffs && <small className="muted">{run.handoffs} handoffs</small>}<Status state={run.state} />
            </div>)}
          </section>}
          {page === 'Task board' && <div className="board">{columns.map(column => {
            const cards = tasks.filter(task => column.states.includes(jobsByTask.get(task.id)?.[0]?.state ?? 'ready'))
            return <section key={column.name} className="board-column"><h2>{column.name} <span className="count">{cards.length}</span></h2>
              {cards.map(task => {
                const agent = snapshot.agents.find(agent => agent.id === task.agent_id)
                const history = jobsByTask.get(task.id) ?? []
                return <article className="task-card" key={task.id}>
                  <strong>{task.goal}</strong><small className="muted">{agent?.name ?? 'Unassigned'}</small>
                  <small className="muted">{task.budget.tokens?.toLocaleString() ?? 'Unlimited'} tokens · {task.budget.usd_micros === null ? 'Unlimited USD' : dollars(task.budget.usd_micros)}</small>
                  <button onClick={() => setModal({ kind: 'budget', task })}>Edit caps</button>
                  {history.map(item => <button key={item.id} onClick={() => job(item.id)}><Status state={item.state} />{item.connection}</button>)}
                  {!history.length && agent?.profile && <button onClick={() => void queue(task, agent)}>Prepare job</button>}
                  {!history.length && agent && !agent.profile && <button onClick={() => setModal({ kind: 'agent', agent })}>Configure assigned bot</button>}
                  {history[0]?.state === 'cancelled' && <button onClick={() => setModal({ kind: 'task', task })}>Create replacement task</button>}
                </article>
              })}
            </section>
          })}</div>}
          {page === 'Bots & skills' && <div className="overview-grid">
            <section className="panel"><div className="row panel-heading"><h2>Bots and swarm agents</h2></div>
              {!snapshot.agents.length && <p className="empty">Create a bot to assign a task.</p>}
              {snapshot.agents.map(agent => <div className="list-row" key={agent.id}>
                <div className="grow"><strong>{agent.name}</strong><small className="muted block">{agent.profile ? `${agent.profile.connection} · ${agent.profile.thinking}` : 'No desktop profile'}</small></div>
                <button onClick={() => setModal({ kind: 'agent', agent })}>Model settings</button>
              </div>)}
            </section>
            <div className="stack">
              <section className="panel"><div className="row panel-heading"><h2>Skills</h2></div>
                {skills.length ? skills.map(skill => <div className="list-row" key={skill}><code>{skill}</code></div>) : <p className="empty">No skills available.</p>}
              </section>
              {connections.some(model => model.provider === 'chatgpt' && !model.connected) && <section className="panel stack">
                <button onClick={() => void api<{ authorization_url: string }>('/auth/chatgpt/start', 'POST')
                  .then(result => setAuthorization(result.authorization_url)).catch(fail)}>Connect ChatGPT</button>
                {authorization && <><a href={authorization} target="_blank" rel="noreferrer">Open provider sign-in</a>
                  <button onClick={refreshConnections}>Check connection</button></>}
              </section>}
            </div>
          </div>}
          {page === 'Notifications' && <section className="panel"><Activity notices={notices} runs={snapshot.runs} inspect={inspect} read={read} /></section>}
        </main>
        {showPreview && <PreviewPane status={preview} changed={setPreview} close={() => setShowPreview(false)} />}
      </div>
    </div>
    {modal && <Dialog key={'id' in modal ? modal.kind + modal.id : modal.kind} title={titles[modal.kind]} close={close}>
      {modal.kind === 'agent' && <AgentForm agent={modal.agent} connections={connections} close={() => { refreshSnapshot(); close() }} />}
      {modal.kind === 'task' && <TaskForm task={modal.task} agents={snapshot.agents} close={() => { refreshSnapshot(); close() }} />}
      {modal.kind === 'budget' && <TaskBudgetForm task={modal.task} close={() => { refreshSnapshot(); close() }} />}
      {modal.kind === 'skill' && <SkillForm close={() => { refreshSkills(); close() }} />}
      {modal.kind === 'swarm' && <SwarmForm autonomy={autonomy} connections={connections} skills={skills} close={() => { refreshSnapshot(); close(); setPage('Swarms') }} />}
      {(modal.kind === 'run' || modal.kind === 'approval') && <RunPanel id={modal.id} approval={modal.kind === 'approval'}
        version={snapshot} execute={execute} job={job} decide={async (id, approve) => {
          await api(`/swarms/${id}/decision`, 'POST', { approve }); refreshSnapshot(); setModal({ kind: 'run', id })
        }} />}
      {modal.kind === 'job' && <JobPanel id={modal.id} version={snapshot} update={refreshSnapshot} />}
      {modal.kind === 'autonomy' && <SubmitForm name="Enable Full Autonomy" save={async () => { setAutonomy(true); close() }}>
        <p>New swarm submissions will bypass their approval prompt. They can send project content to configured providers, edit files in isolated worktrees, run sandbox commands, and create Git branches.</p>
        <label className="check"><input required type="checkbox" /> I accept these risks for new swarms in this window.</label>
      </SubmitForm>}
      {modal.kind === 'panic' && <SubmitForm name="Kill All Agents" save={async () => {
        const result = await api<{ runs: number; jobs: number; teardown_failures: number }>('/console/panic', 'POST')
        setAutonomy(false); setMessage(`Cancelled ${result.runs} swarms and ${result.jobs} jobs.`)
        if (result.teardown_failures) setError(`Docker reported ${result.teardown_failures} teardown failures. Retry Kill All Agents.`)
        await api<Preview>('/console/preview').then(setPreview).catch(fail)
        refreshSnapshot(); close()
      }}>
        <p>Cancel queued and active work, disable scheduled dispatch, and tear down managed Docker containers. Provider requests already in flight may still incur usage.</p>
      </SubmitForm>}
    </Dialog>}
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
