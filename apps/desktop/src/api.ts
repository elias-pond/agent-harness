export const apiBase = import.meta.env.DEV ? '/api' : ''
export const levels = ['minimal', 'low', 'medium', 'high', 'xhigh'] as const
export type Thinking = (typeof levels)[number]
export type Budget = { tokens: number | null; usd_micros: number | null }
export type Profile = { connection: string; thinking: Thinking; instructions: string }
export type Agent = { id: string; name: string; profile: Profile | null }
export type Task = { id: string; agent_id: string; goal: string; budget: Budget }
export type Connection = {
  id: string; provider: string; model: string; connected: boolean; hard_caps_supported: boolean
}
export type Job = {
  id: string; task_id: string; connection: string; state: string; reason: string | null; retry_at: number | null
}
export type JobDetail = Job & { alternatives: string[]; completion: { text: string } | null }
export type Run = { id: string; state: string; goal: string; blocker: string | null; handoffs: number | null }
export type Role = Profile & { skill: string | null }
export type Packet = { goal: string; paths: string[]; criteria: string[]; tokens: number }
export type Spec = {
  goal: string; packets: Packet[]; headmaster: Role; worker: Role; mid: Role; reviewer: Role;
  test: string[]; usd_micros: number; full_autonomy: boolean; warning_acknowledged: boolean
}
export type Card = {
  files_changed: string[]; diff_summary: string; test_result: string; blockers: string[]; tiers: string[];
  commit: string | null
}
export type RunDetail = {
  id: string; state: string; approval: string;
  action: { spec: Spec; warning: string; project: string; skills: Record<string, string> };
  result: { cards?: Card[]; branch?: string; blocker?: string };
  jobs: { step: string; job_id: string; state: string; reason: string | null }[]
}
export type Snapshot = { agents: Agent[]; tasks: Task[]; jobs: Job[]; runs: Run[]; swarm_jobs: string[] }
export type Notice = { id: number; run_id: string; state: string; created_at: string; read_at: string | null }
export type Preview = { configured: boolean; url: string | null }
export type Usage = {
  windows: { source: 'local estimate'; window: '5h' | '7d'; used_tokens: number; limit_tokens: number | null }[];
  provider_week: { source: 'live'; used_usd_micros: number; limit_usd_micros: number } | null;
  observed_at: number | null;
  provider_rate_limits: { source: 'live'; kind: string; limit: number; remaining: number; reset_at: number | null }[]
}

export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(apiBase + path, {
    method, cache: 'no-store',
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    const detail = typeof error.detail === 'string' ? error.detail :
      Array.isArray(error.detail) ? error.detail.map((item: { loc: string[]; msg: string }) =>
        `${item.loc.slice(1).join('.')} — ${item.msg}`).join('\n') : `HTTP ${response.status}`
    throw new Error(detail)
  }
  return response.status === 204 ? undefined as T : response.json()
}

export const usagePath = (id: string) => '/usage/' + id.split('/').map(encodeURIComponent).join('/')
export const label = (state: string) => state.replaceAll('_', ' ')
export function groupBy<T>(items: T[], key: (item: T) => string): Map<string, T[]> {
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const name = key(item)
    const group = groups.get(name)
    if (group) group.push(item)
    else groups.set(name, [item])
  }
  return groups
}
export const dollars = (micros: number) => (micros / 1_000_000).toLocaleString(undefined, {
  style: 'currency', currency: 'USD', maximumFractionDigits: 6,
})
