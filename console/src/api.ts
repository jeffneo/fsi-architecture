// Two backends behind one interface. Live: the console service (make console) mints development tokens and proxies
// /api to the gateway, which authorizes every call. Recorded: a recorded run made by `make record` or `make rehearse`,
// chosen explicitly by the operator and labelled with its date and build on every screen. Never a silent substitute.

// Response bodies are open JSON documents; each screen reads the fields it shows.
export type J = Record<string, any>

export type Mode = 'live' | 'recorded'
export type State = 'original' | 'corrected' | 'paused' | 'filing-removed'

export interface ViewDef {
  id: string
  label: string
  persona: string
  method: 'GET' | 'POST'
  path: string
  body: J | null
  asOf: string | null
  retrieval?: string
  definition?: string | null
  /** True for a call that changes state (the A replay); false or absent for a read. */
  mutates?: boolean
}

export interface SceneDef {
  id: string
  title: string
  team: string
  decision: string
  personas: string[]
  views: ViewDef[]
}

export interface RunbookStep {
  at: string
  scene: string
  state: State
  view: string
  action: string
  sees: string
  ask: string
  expect: [string, unknown][]
  needs?: string
  also?: { view: string; expect: [string, unknown][] }[]
}

export interface Catalog {
  run: string
  scenes: SceneDef[]
  runbook: RunbookStep[]
  states: State[]
}

export interface Result {
  status: number
  body: J
  ms: number | null
  backend: Mode
}

export interface RecordingInfo {
  id: string
  recordedAt: string
  build: { commit: string; dirty: boolean; ontologyVersion: string }
  run: string
  states: State[]
}

export interface Backend {
  mode: Mode
  catalog(): Promise<Catalog>
  status(): Promise<J>
  view(v: ViewDef): Promise<Result>
  baseline(scene: string, asOf?: string | null): Promise<Result>
  integrations(): Promise<J>
  control(op: ControlOp): Promise<J>
  recording?: RecordingInfo
}

export type ControlOp =
  | 'reset'
  | 'correct'
  | 'faults/pause-ingestion'
  | 'faults/resume-ingestion'
  | 'faults/remove-filing'
  | `state/${State}`

/** JSON with sorted keys and no spaces: Python's json.dumps(sort_keys=True, separators=(',', ':')) for ASCII. */
export function stableStringify(v: unknown): string {
  if (v === null || typeof v !== 'object') return JSON.stringify(v)
  if (Array.isArray(v)) return `[${v.map(stableStringify).join(',')}]`
  const o = v as Record<string, unknown>
  return `{${Object.keys(o)
    .sort()
    .map((k) => `${JSON.stringify(k)}:${stableStringify(o[k])}`)
    .join(',')}}`
}

/** Recorded baseline key: B and C follow the as-of clock (services/presenter/record.py baseline_keys). */
export function baselineKey(scene: string, asOf?: string | null): string {
  return (scene === 'B' || scene === 'C') && asOf ? `${scene}@${asOf}` : scene
}

/** The recording's lookup key; services/presenter/scenes.py request_key builds the same string. */
export function requestKey(state: string, v: Pick<ViewDef, 'persona' | 'method' | 'path' | 'body'>): string {
  return `${state}|${v.persona}|${v.method} ${v.path}|${v.body ? stableStringify(v.body) : ''}`
}

async function json(res: Response): Promise<J> {
  const text = await res.text()
  try {
    return text ? JSON.parse(text) : {}
  } catch {
    return { error: 'not_json', message: text.slice(0, 300) }
  }
}

const POST_HEADERS = { 'Content-Type': 'application/json', 'X-CF-Presenter': '1' }

export class LiveBackend implements Backend {
  mode = 'live' as const
  private tokens = new Map<string, { token: string; until: number }>()

  async catalog(): Promise<Catalog> {
    return (await json(await fetch('/presenter/scenes'))) as Catalog
  }

  async status(): Promise<J> {
    return json(await fetch('/presenter/status'))
  }

  private async token(persona: string): Promise<string> {
    const hit = this.tokens.get(persona)
    if (hit && hit.until > Date.now()) return hit.token
    const res = await fetch('/presenter/token', { method: 'POST', headers: POST_HEADERS, body: JSON.stringify({ persona }) })
    const body = await json(res)
    if (!res.ok) throw new Error(body.message ?? `token for ${persona}: HTTP ${res.status}`)
    this.tokens.set(persona, { token: body.token, until: Date.now() + (body.minutes - 5) * 60_000 })
    return body.token
  }

  async view(v: ViewDef): Promise<Result> {
    const t0 = performance.now()
    const res = await fetch(`/api${v.path}`, {
      method: v.method,
      headers: { ...POST_HEADERS, Authorization: `Bearer ${await this.token(v.persona)}` },
      body: v.body ? JSON.stringify(v.body) : undefined,
    })
    return { status: res.status, body: await json(res), ms: Math.round(performance.now() - t0), backend: 'live' }
  }

  async baseline(scene: string, asOf?: string | null): Promise<Result> {
    const t0 = performance.now()
    const q = (scene === 'B' || scene === 'C') && asOf ? `?asOf=${encodeURIComponent(asOf)}` : ''
    const res = await fetch(`/presenter/baseline/${scene}${q}`)
    return { status: res.status, body: await json(res), ms: Math.round(performance.now() - t0), backend: 'live' }
  }

  async integrations(): Promise<J> {
    return json(await fetch('/presenter/integrations'))
  }

  async control(op: ControlOp): Promise<J> {
    const res = await fetch(`/presenter/${op}`, { method: 'POST', headers: POST_HEADERS })
    const body = await json(res)
    if (!res.ok) throw new Error(body.message ?? `${op}: HTTP ${res.status}`)
    return body
  }
}

export interface Recording {
  recordedAt: string
  build: RecordingInfo['build']
  run: string
  gateway: string
  catalog: Catalog
  integrations: J
  states: Record<State, { status: J; responses: Record<string, { status: number; body: J }>; baselines: Record<string, J> }>
}

/** Answers from a recording. Controls switch between the recorded states instead of changing any system. */
export class RecordedBackend implements Backend {
  mode = 'recorded' as const
  state: State = 'original'
  recording: RecordingInfo

  constructor(
    private rec: Recording,
    id: string,
  ) {
    this.recording = { id, recordedAt: rec.recordedAt, build: rec.build, run: rec.run, states: Object.keys(rec.states) as State[] }
  }

  async catalog(): Promise<Catalog> {
    return this.rec.catalog
  }

  async status(): Promise<J> {
    return { ...this.rec.states[this.state].status, mode: 'recorded', build: this.rec.build }
  }

  async view(v: ViewDef): Promise<Result> {
    const hit = this.rec.states[this.state].responses[requestKey(this.state, v)]
    if (!hit) return { status: 404, body: { error: 'not_recorded', message: `${v.method} ${v.path} was not recorded in state ${this.state}` }, ms: null, backend: 'recorded' }
    return { status: hit.status, body: hit.body, ms: null, backend: 'recorded' }
  }

  async baseline(scene: string, asOf?: string | null): Promise<Result> {
    const b = this.rec.states[this.state].baselines[baselineKey(scene, asOf)]
    return { status: b ? 200 : 404, body: b ?? { error: 'not_recorded' }, ms: null, backend: 'recorded' }
  }

  async integrations(): Promise<J> {
    return this.rec.integrations
  }

  async control(op: ControlOp): Promise<J> {
    const target: Partial<Record<ControlOp, State>> = {
      reset: 'original',
      correct: this.state === 'paused' ? 'paused' : 'corrected',
      'faults/pause-ingestion': 'paused',
      'faults/resume-ingestion': 'corrected',
      'faults/remove-filing': 'filing-removed',
    }
    const next = op.startsWith('state/') ? (op.slice(6) as State) : target[op]
    if (!next || !this.rec.states[next]) throw new Error(`no recorded state for ${op}`)
    this.state = next
    return { operation: op, recordedState: next }
  }
}

export async function listRecordings(): Promise<RecordingInfo[]> {
  const res = await fetch('/presenter/recordings')
  return res.ok ? ((await json(res)).recordings as RecordingInfo[]) : []
}

export async function loadRecording(id: string): Promise<RecordedBackend> {
  const res = await fetch(`/presenter/recordings/${id}`)
  if (!res.ok) throw new Error(`recording ${id}: HTTP ${res.status}`)
  return new RecordedBackend((await res.json()) as Recording, id)
}
