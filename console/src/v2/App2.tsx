// Console v2: the same backends, catalog and gateway calls as v1, presented after graph-screen's integrations home:
// Neo4j in the middle of a dark field, and everything round it laid out by which way its data goes. v1 stays available (the "Classic console" entry in the section menu).

import { useCallback, useEffect, useMemo, useRef, useState, type ComponentType } from 'react'
import { LiveBackend, listRecordings, loadRecording, type Backend, type Catalog, type J, type RecordingInfo } from '../api'
import { SourceDrawer } from '../components'
import { when } from '../format'
import { AppContext, useApp, type Ctx, type Drawer } from '../state'
import { Home } from './Home'
import { Integrations } from './Integrations'
import { ARCH, SCENE_HUE } from './kinds'
import { rng } from './layout'
import { StoryA, StoryB, StoryC, StoryD, StoryE, StoryF, StoryG } from './stories'
import { useUi } from './ui'
import './v2.css'

const STORIES: Record<string, ComponentType> = { A: StoryA, B: StoryB, C: StoryC, D: StoryD, E: StoryE, F: StoryF, G: StoryG }

function route(): string {
  return window.location.hash.replace(/^#\/?/, '')
}

/** A fixed field of faint stars: atmosphere only, never data. */
function useStars(): string {
  return useMemo(() => {
    const r = rng(42)
    const dots = Array.from({ length: 320 }, () => {
      const o = (0.08 + r() * 0.4).toFixed(2)
      return `<circle cx="${(r() * 1600).toFixed(0)}" cy="${(r() * 1000).toFixed(0)}" r="${(0.3 + r() * 0.8).toFixed(2)}" fill="#9fb0d6" opacity="${o}"/>`
    }).join('')
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="1000">${dots}</svg>`
    return `url("data:image/svg+xml,${encodeURIComponent(svg)}")`
  }, [])
}

const SECTIONS: [string, string][] = [
  ['', 'Architectures'],
  ['walkthrough', 'Walkthrough'],
  ['integrations', 'Integrations'],
]

function SectionMenu({ screen, catalog }: { screen: string; catalog: Catalog }) {
  const [open, setOpen] = useState(false)
  const { setUi } = useUi()
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const close = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false)
    window.addEventListener('mousedown', close)
    return () => window.removeEventListener('mousedown', close)
  }, [])
  const current = screen.startsWith('scene/') || screen === '' ? '' : screen === 'runbook' ? 'walkthrough' : screen
  const label = SECTIONS.find(([id]) => id === current)?.[1] ?? 'Architectures'
  const id = screen.startsWith('scene/') ? screen.slice(6) : null
  const sub = id
    ? `${id} · ${ARCH[id]?.stack ?? ''}`
    : current === 'integrations' ? 'Every system the architectures connect to, and what each has proved'
    : 'Neo4j at the centre of Northstar Bank’s systems'
  return (
    <div className="section" ref={ref}>
      <button className="section-btn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        {label} <span className="chev">⌄</span>
      </button>
      <span className="section-sub">{sub}</span>
      {open && (
        <div className="menu glass" role="menu">
          {SECTIONS.map(([id, l]) => (
            <a key={id} role="menuitem" href={`#/${id}`} className={id === current ? 'on' : ''} onClick={() => setOpen(false)}>{l}</a>
          ))}
          <div className="menu-sep" />
          {catalog.scenes.map((s) => (
            <a key={s.id} role="menuitem" href={`#/scene/${s.id}`} className={screen === `scene/${s.id}` ? 'on' : ''} onClick={() => setOpen(false)}>
              <i style={{ background: SCENE_HUE[s.id] }} />{s.id} · {s.title}
            </a>
          ))}
          <div className="menu-sep" />
          <button role="menuitem" onClick={() => setUi(1)}>Classic console</button>
        </div>
      )}
    </div>
  )
}

function RunMenu({ status, statusError, backend, recordings, pick }: {
  status: J | null
  statusError: string | null
  backend: Backend
  recordings: RecordingInfo[]
  pick: (id: string) => void
}) {
  const { refresh } = useApp()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const close = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false)
    window.addEventListener('mousedown', close)
    return () => window.removeEventListener('mousedown', close)
  }, [])
  async function op(o: Parameters<Backend['control']>[0]) {
    setBusy(o)
    setErr(null)
    try {
      await backend.control(o)
      refresh()
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  const recorded = backend.mode === 'recorded'
  const up = recorded || (status?.gateway?.up && !statusError)
  const label = recorded ? 'Recorded run' : up ? 'Live' : 'Gateway down'
  const issues = [status?.paused && 'ingestion paused', status?.filingRemoved && 'filing F2 removed'].filter(Boolean)
  const control = (o: Parameters<Backend['control']>[0], text: string, danger = false) => (
    <button className={danger ? 'danger' : ''} disabled={busy !== null} onClick={() => op(o)}>{busy === o ? `${text}…` : text}</button>
  )
  return (
    <div className="run" ref={ref}>
      <button className={`run-btn ${recorded ? 'recorded' : up ? 'live' : 'down'}`} onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="dot" /> {label}
        <span className="run-state">{status?.state ?? 'not seeded'}{issues.length ? ` · ${issues.join(', ')}` : ''}</span>
      </button>
      {open && (
        <div className="menu run-menu glass">
          <div className="run-row"><span>Answers from</span>
            <select value={recorded ? backend.recording!.id : 'live'} onChange={(e) => pick(e.target.value)}>
              <option value="live">Live systems</option>
              {recordings.map((r) => (
                <option key={r.id} value={r.id}>Recorded run {when(r.recordedAt)} · {r.build.commit.slice(0, 7)}{r.build.dirty ? '+' : ''}</option>
              ))}
            </select>
          </div>
          {statusError && <p className="bad">{statusError}</p>}
          {status?.gateway && !recorded && <p className="muted">Gateway {status.gateway.mode} mode · contract {status.gateway.ontologyVersion}</p>}
          {recorded && <p className="muted">Recorded {when(backend.recording!.recordedAt)}, build {backend.recording!.build.commit.slice(0, 7)}. The controls switch between recorded states; nothing reaches the running systems.</p>}
          <div className="menu-sep" />
          <div className="run-ops">
            {control('reset', 'Reset to snapshot')}
            {!status?.correctionWritten && control('correct', 'Apply the B correction')}
            {status?.paused ? control('faults/resume-ingestion', 'Resume ingestion') : control('faults/pause-ingestion', 'Pause ingestion', true)}
            {!status?.filingRemoved && control('faults/remove-filing', 'Remove filing F2', true)}
          </div>
          {err && <p className="bad">{err}</p>}
        </div>
      )}
    </div>
  )
}

export function App2() {
  const live = useMemo(() => new LiveBackend(), [])
  const [backend, setBackend] = useState<Backend>(live)
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [status, setStatus] = useState<J | null>(null)
  const [statusError, setStatusError] = useState<string | null>(null)
  const [tick, setTick] = useState(0)
  const [drawer, setDrawer] = useState<Drawer | null>(null)
  const [recordings, setRecordings] = useState<RecordingInfo[]>([])
  const [screen, setScreen] = useState(route())
  const stars = useStars()

  useEffect(() => {
    const on = () => {
      setScreen(route())
      setDrawer(null)
    }
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  useEffect(() => {
    listRecordings().then(setRecordings).catch(() => setRecordings([]))
  }, [])
  useEffect(() => {
    backend.catalog().then(setCatalog).catch((e: Error) => setStatusError(e.message))
  }, [backend])
  useEffect(() => {
    let alive = true
    const load = () =>
      backend
        .status()
        .then((s) => alive && (setStatus(s), setStatusError(s.gateway && !s.gateway.up ? `gateway unreachable: ${s.gateway.error}` : null)))
        .catch((e: Error) => alive && setStatusError(`console service unreachable: ${e.message}`))
    load()
    const t = backend.mode === 'live' ? window.setInterval(load, 10_000) : undefined
    return () => {
      alive = false
      window.clearInterval(t)
    }
  }, [backend, tick])

  const refresh = useCallback(() => setTick((t) => t + 1), [])
  const useRecorded = useCallback(async () => {
    if (recordings.length) setBackend(await loadRecording(recordings[0].id))
  }, [recordings])
  const useLive = useCallback(() => setBackend(live), [live])
  async function pick(id: string) {
    setDrawer(null)
    setBackend(id === 'live' ? live : await loadRecording(id))
  }

  const sceneId = screen.startsWith('scene/') ? screen.slice(6) : null
  const hue = sceneId ? SCENE_HUE[sceneId] : '#7aa2ff'

  if (!catalog) {
    return (
      <div className="v2" style={{ backgroundImage: stars }}>
        <div className="boot">
          <h1>Connected Finance</h1>
          <p>{statusError ? `Cannot reach the console service: ${statusError}. Run make console.` : 'Loading…'}</p>
        </div>
      </div>
    )
  }

  // v2 always fetches the incumbent's answer: comparing the two is a chapter of every story, not a toggle.
  const ctx: Ctx = { backend, catalog, status, statusError, tick, refresh, showBaseline: true, setShowBaseline: () => undefined, drawer, setDrawer, useRecorded, useLive }
  const Story = sceneId ? STORIES[sceneId] : null

  return (
    <AppContext.Provider value={ctx}>
      <div className={`v2 ${backend.mode}`} style={{ ['--hue' as string]: hue, backgroundImage: stars }}>
        <header className="v2-top">
          <SectionMenu screen={screen} catalog={catalog} />
        </header>
        <div className="run-dock">
          <RunMenu status={status} statusError={statusError} backend={backend} recordings={recordings} pick={pick} />
        </div>
        {backend.mode === 'live' && statusError && recordings.length > 0 && (
          <div className="v2-banner glass">
            {statusError}. <button className="link" onClick={useRecorded}>Switch to the recorded run from {when(recordings[0].recordedAt)}</button>
          </div>
        )}
        {backend.mode === 'recorded' && (
          <div className="v2-banner recorded glass">
            Recorded run · {when(backend.recording!.recordedAt)} · build {backend.recording!.build.commit.slice(0, 7)}{backend.recording!.build.dirty ? ' (+uncommitted)' : ''} · nothing on screen comes from the running systems
          </div>
        )}
        <main className="v2-main">
          {Story ? <Story key={`${sceneId}-${backend.mode}`} />
            : screen === 'integrations' ? <Integrations />
            : <Home tourAtStart={screen === 'walkthrough' || screen === 'runbook'} />}
        </main>
        <SourceDrawer />
      </div>
    </AppContext.Provider>
  )
}
