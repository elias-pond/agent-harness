import { useState, type FormEvent, type ReactNode } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { api, levels, type Agent, type Budget, type Connection, type Packet, type Profile, type Role, type Spec, type Task } from './api'

const lines = (value: string) => value.split('\n').map(line => line.trim()).filter(Boolean)
const field = (data: FormData, name: string) => String(data.get(name) ?? '').trim()
const defaultProfile = (connection: string): Profile => ({ connection, thinking: 'low', instructions: '' })

export function SubmitForm({ children, name, save }: {
  children: ReactNode; name: string; save: (data: FormData) => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try { await save(data) } catch (error) { setError(String(error instanceof Error ? error.message : error)) }
    finally { setBusy(false) }
  }
  return <form className="form" onSubmit={submit}>
    <fieldset disabled={busy}>{children}<button className="primary" type="submit">{busy ? 'Working…' : name}</button></fieldset>
    {error && <p role="alert" className="error">{error}</p>}
  </form>
}

export function ModelSelect({ connections, value, onChange }: {
  connections: Connection[]; value: string; onChange: (value: string) => void
}) {
  return <label>Model connection<select required value={value} onChange={event => onChange(event.target.value)}>
    <option value="">Select a configured model</option>
    {value && !connections.some(connection => connection.id === value) && <option value={value}>{value} (unavailable)</option>}
    {connections.map(model => <option key={model.id} value={model.id}>
      {model.id} · {model.model}{model.connected ? '' : ' (disconnected)'}
    </option>)}
  </select></label>
}

function ProfileFields({ connections, value, change, maxLength = 4096 }: {
  connections: Connection[]; value: Profile; change: (value: Profile) => void; maxLength?: number
}) {
  return <>
    <ModelSelect connections={connections} value={value.connection} onChange={connection => change({ ...value, connection })} />
    <label>Thinking <output>{value.thinking}</output>
      <input type="range" min={0} max={4} step={1} value={levels.indexOf(value.thinking)} aria-valuetext={value.thinking}
        onChange={event => change({ ...value, thinking: levels[Number(event.target.value)] })} />
      <span className="range-labels">{levels.map(level => <span key={level}>{level}</span>)}</span>
    </label>
    <label>Instructions<textarea required maxLength={maxLength} value={value.instructions}
      onChange={event => change({ ...value, instructions: event.target.value })} /></label>
  </>
}

function BudgetFields({ budget }: { budget: Budget }) {
  return <div className="form-grid">
    <label>Token cap<input name="tokens" type="number" min={0} max={1e12} defaultValue={budget.tokens ?? ''} /></label>
    <label>USD cap<input name="usd" type="number" min={0} max={1e6} step="0.000001"
      defaultValue={budget.usd_micros === null ? '' : budget.usd_micros / 1e6} /></label>
    <small className="muted">Empty caps are unlimited.</small>
  </div>
}

const budgetFrom = (data: FormData): Budget => ({
  tokens: field(data, 'tokens') ? Number(field(data, 'tokens')) : null,
  usd_micros: field(data, 'usd') ? Math.round(Number(field(data, 'usd')) * 1e6) : null,
})

export function AgentForm({ connections, agent, close }: { connections: Connection[]; agent?: Agent; close: () => void }) {
  const [profile, change] = useState(agent?.profile ?? defaultProfile(connections[0]?.id ?? ''))
  return <SubmitForm name={agent ? 'Save model settings' : 'Create bot'} save={async data => {
    if (agent) await api(`/inference/agents/${agent.id}/profile`, 'PUT', profile)
    else await api('/inference/agents', 'POST', { name: field(data, 'name'), profile, budget: budgetFrom(data) })
    close()
  }}>
    {!agent && <label>Bot name<input name="name" required maxLength={160} /></label>}
    <ProfileFields connections={connections} value={profile} change={change} />
    {!agent && <BudgetFields budget={{ tokens: 131072, usd_micros: 1000000 }} />}
  </SubmitForm>
}

export function SkillForm({ close }: { close: () => void }) {
  return <SubmitForm name="Create skill" save={async data => {
    await api('/skills', 'POST', { name: field(data, 'name'), instructions: field(data, 'instructions') })
    close()
  }}>
    <label>Skill name<input name="name" required pattern="[a-z0-9_\-]{1,64}" placeholder="release-checklist" /></label>
    <label>Instructions<textarea name="instructions" required maxLength={8192} rows={7} /></label>
  </SubmitForm>
}

export function TaskForm({ agents, task, close }: { agents: Agent[]; task?: Task; close: () => void }) {
  return <SubmitForm name="Create task" save={async data => {
    await api('/inference/tasks', 'POST', { agent_id: field(data, 'agent'), goal: field(data, 'goal'), budget: budgetFrom(data) })
    close()
  }}>
    <label>Assigned bot<select name="agent" required defaultValue={task?.agent_id ?? ''}>
      <option value="">Select a bot</option>{agents.map(agent => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
    </select></label>
    <label>Goal<textarea name="goal" required maxLength={4096} defaultValue={task?.goal} /></label>
    <BudgetFields budget={task?.budget ?? { tokens: 16384, usd_micros: 100000 }} />
  </SubmitForm>
}

export function TaskBudgetForm({ task, close }: { task: Task; close: () => void }) {
  return <SubmitForm name="Save task caps" save={async data => {
    await api(`/inference/tasks/${task.id}/budget`, 'PUT', budgetFrom(data))
    close()
  }}>
    <p>New caps apply to future dispatches. Existing usage and in-flight reservations still count.</p>
    <BudgetFields budget={task.budget} />
  </SubmitForm>
}

export function SwarmForm({ connections, skills, autonomy, close }: {
  connections: Connection[]; skills: string[]; autonomy: boolean; close: () => void
}) {
  const roleNames = ['headmaster', 'worker', 'mid', 'reviewer'] as const
  const roleLabels = ['Headmaster', 'Worker', 'Escalation model', 'Reviewer']
  const [roles, setRoles] = useState<Role[]>(() => roleNames.map(() => ({
    ...defaultProfile(connections[0]?.id ?? ''), instructions: 'Meet the acceptance criteria.', skill: null,
  })))
  const [packets, setPackets] = useState([0])
  function changeRole(index: number, values: Partial<Role>) {
    setRoles(current => current.map((role, i) => index === i ? { ...role, ...values } : role))
  }
  return <SubmitForm name={autonomy ? 'Queue autonomous swarm' : 'Request approval'} save={async data => {
    const test: unknown = JSON.parse(field(data, 'test') || '[]')
    if (!Array.isArray(test) || test.some(arg => typeof arg !== 'string')) throw new Error('Test command must be a JSON array of arguments.')
    const spec: Spec = {
      goal: field(data, 'goal'),
      packets: packets.map((id): Packet => ({
        goal: field(data, `goal-${id}`), paths: lines(field(data, `paths-${id}`)),
        criteria: lines(field(data, `criteria-${id}`)), tokens: Number(field(data, `tokens-${id}`)),
      })),
      headmaster: roles[0], worker: roles[1], mid: roles[2], reviewer: roles[3], test,
      usd_micros: Math.round(Number(field(data, 'usd')) * 1e6),
      full_autonomy: autonomy, warning_acknowledged: autonomy,
    }
    await api('/swarms', 'POST', spec)
    close()
  }}>
    <label>Swarm goal<textarea name="goal" required maxLength={500} /></label>
    {packets.map((id, index) => <section className="inset form" key={id}>
      <div className="row"><strong>Work packet {index + 1}</strong>{packets.length > 1 &&
        <button type="button" aria-label={`Remove packet ${index + 1}`} onClick={() => setPackets(packets.filter(packet => packet !== id))}><Trash2 size={15} /></button>}</div>
      <label>Goal<input name={`goal-${id}`} required maxLength={500} /></label>
      <div className="form-grid">
        <label>2–5 repository paths, one per line<textarea name={`paths-${id}`} required /></label>
        <label>1–4 acceptance criteria, one per line<textarea name={`criteria-${id}`} required /></label>
      </div>
      <label>Token cap<input name={`tokens-${id}`} type="number" min={1} max={500000} defaultValue={65536} required /></label>
    </section>)}
    {packets.length < 8 && <button type="button" onClick={() => setPackets([...packets, Math.max(...packets) + 1])}><Plus size={15} /> Work packet</button>}
    <div className="form-grid">{roles.map((role, index) => <section className="inset form" key={roleNames[index]}>
      <strong>{roleLabels[index]}</strong>
      <ProfileFields value={role} connections={connections} maxLength={500} change={values => changeRole(index, values)} />
      <label>Skill<select value={role.skill ?? ''} onChange={event => changeRole(index, { skill: event.target.value || null })}>
        <option value="">None</option>{skills.map(skill => <option key={skill}>{skill}</option>)}
      </select></label>
    </section>)}</div>
    <label>Sandbox test arguments (JSON array)<input name="test" placeholder='["python", "-m", "unittest"]' /></label>
    <label>USD cap per role task<input name="usd" type="number" min={0} max={1000} step="0.000001" defaultValue={0.1} required /></label>
  </SubmitForm>
}
